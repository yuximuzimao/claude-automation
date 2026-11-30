"""QQ 以薯换福: select from the verified warehouse at formal planting time."""
import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta
from itertools import combinations
import json
import os
import subprocess
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image

from farm_process import ActionCancelled, ActionCleanupError, MANAGED_ENV, run_action
from farm_inventory import GRID, WAREHOUSE_SIZE, digest, locate_seed_cells, write_json

ROOT = Path(__file__).resolve().parents[1]
SHANGHAI = ZoneInfo("Asia/Shanghai")
SEED = "红薯种子"


def active(at=None):
    day = (at or datetime.now(SHANGHAI)).astimezone(SHANGHAI).date()
    return date(2026, 11, 27) <= day < date(2026, 12, 10)


def harvest_applies(platform, entries):
    return platform == "qq" and active() and any(e["seed_name"] == SEED for e in entries)


def require_active():
    if not active():
        raise ValueError("QQ_EVENT_ENDED_USE_NORMAL_PLAN")


def check_formal_stock(order, entries):
    if not active() or order["status"] != "warehouse_order_confirmed":
        return
    if any(e["name"] == SEED for e in order["entries"]) or any(e["seed_name"] == SEED for e in entries):
        # The catalogue and the overnight plan cannot establish today's quantity.
        raise ValueError("QQ_EVENT_SEED_INVENTORY_REQUIRED")


def choose_planting(baseline, cards, stock):
    """Allocate ordinary plots, exhausting all but the final seed."""
    by_name = {c["name"]: c for c in cards}
    previous = baseline["qq"]["planting"]
    preferred = [s["seed_name"] for s in [previous["ordinary"], *previous.get("ordinary_after_exhaustion", [])] if s]
    available = {name: stock[name]["quantity_latest_known"] for name in by_name}
    candidates = []
    if SEED in by_name:
        if by_name[SEED].get("plots") != 1:
            raise ValueError("QQ_EVENT_SEED_FOOTPRINT_UNCONFIRMED")
        candidates.append(SEED)
    remaining = 24 - min(24, available.get(SEED, 0))
    if remaining:
        choices = []
        for name, card in by_name.items():
            q = stock[name]
            xp = re.fullmatch(r"(\d+)/季", str(q.get("exp_per_harvest", "")))
            if (name != SEED and card.get("plots") == 1 and q.get("mature_time") == "12小时"
                    and q.get("harvests") == "1季"):
                choices.append((name not in preferred, -(int(xp[1]) if xp else -1), name))
        ranked = [name for _, _, name in sorted(choices)]
        # The established picker has three ordinary entry plots, including red sweet potato.
        for length in range(1, 4 - len(candidates)):
            fit = next((group for group in combinations(ranked, length)
                        if sum(available[n] for n in group) >= remaining), None)
            if fit:
                candidates.extend(fit)
                break
    left = 24
    segments = []
    ordered = list(by_name)
    for name in candidates:
        count = min(left, available[name])
        if count <= 0:
            continue
        page, offset = divmod(ordered.index(name), 5)
        segments.append(dict(seed_name=name, quantity=count, page=page+1, slot=offset+1,
                             page_items=min(5, len(ordered)-page*5)))
        left -= count
        if not left:
            break
        ordered.remove(name)
    if left or len(segments) > 3:
        raise ValueError("QQ_EVENT_NO_COMPATIBLE_FULL_FIELD_PLAN")
    plan = deepcopy(baseline)
    plan["qq"]["planting"] = dict(special=[], ordinary=segments[0], ordinary_after_exhaustion=segments[1:])
    return plan


def quantity_marks(order, card):
    """Compare the already read number with the fresh card, including overlapping views."""
    manifest = json.loads(Path(order["manifest"]).read_text())
    last_page = 0
    for index, view in enumerate(manifest["views"]):
        path = Path(view["path"])
        if digest(path) != view["sha256"]:
            raise ValueError("QQ_EVENT_STOCK_IMAGE_CHANGED")
        with Image.open(path) as source:
            image = source.convert("RGB").resize(WAREHOUSE_SIZE, Image.Resampling.LANCZOS)
        rows = locate_seed_cells(image)["rows"]
        start = last_page - (order["overlap_rows"][index-1] if index else 0)
        last_page = start + len(rows)
        if not start < card["page"] <= last_page:
            continue
        cell = rows[card["page"]-start-1][card["slot"]-1]
        x, y = cell["center"]
        if y+43 > GRID[3]:
            continue
        patch = np.asarray(image.crop((x-32, y+25, x+44, y+43)))
        ink = patch.max(axis=2) < 150
        ys, xs = np.where(ink)
        if len(ys) and ys.min() > 0 and ys.max() < ink.shape[0]-1 and xs.min() > 0:
            return ink[ys.min():ys.max()+1, xs.min():xs.max()+1]
    raise ValueError("QQ_EVENT_QUANTITY_NOT_FULLY_VISIBLE")


def resume(manifest_path, *, execute=False):
    from farm_plant_once import DEFAULT_PLAN, main as plant, parse_plan, plan_seed_entries
    from farm_seed_details import read_order

    require_active()
    manifest = json.loads(manifest_path.read_text())
    age = datetime.now(SHANGHAI) - datetime.fromisoformat(manifest["captured_at"])
    catalog_path = ROOT / "data/seed-catalog.json"
    if (not timedelta(0) <= age <= timedelta(hours=1)
            or manifest.get("applied_catalog_sha256") != digest(catalog_path)):
        raise ValueError("QQ_EVENT_NEEDS_FRESH_APPLIED_INVENTORY")
    catalog = json.loads(catalog_path.read_text())
    observed = read_order(manifest_path)
    if observed["status"] != "warehouse_order_confirmed":
        raise ValueError("QQ_EVENT_STOCK_NOT_CONFIRMED")
    cards = observed["entries"]
    stock = {s["name"]: s["observations"]["qq"] for s in catalog["seeds"] if "qq" in s["observations"]}
    stock_names = {name for name, q in stock.items() if q.get("quantity_latest_known", 0) > 0}
    if (stock_names != {c["name"] for c in cards}
            or any(stock[c["name"]].get("quantity_latest_known_at") != manifest["captured_at"] for c in cards)):
        raise ValueError("QQ_EVENT_STOCK_OBSERVATIONS_MISMATCH")
    baseline = json.loads(DEFAULT_PLAN.read_text())
    plan = choose_planting(baseline, cards, stock)
    policy = json.loads((ROOT / "data/ui-layout.json").read_text())["plot_policy"]
    parse_plan(plan, "qq", policy, require_seed_names=True)
    if not execute:
        print(json.dumps({"status": "event_plan_ok_no_click", "planting": plan["qq"]["planting"]}, ensure_ascii=False))
        return 0

    selected = {e["seed_name"] for e in plan_seed_entries(plan["qq"]["planting"])}
    original = {c["name"]: c for c in cards}
    def verify(order, entries):
        if order["status"] != "warehouse_order_confirmed":
            return  # The ordinary planting guard reports unresolved cards and their evidence.
        current = {c["name"]: c for c in order["entries"]}
        require_active()
        if (SEED in current) != (SEED in original) or not selected <= current.keys():
            raise ValueError("QQ_EVENT_STOCK_CHANGED_BEFORE_PLANT")
        for name in selected:
            if not np.array_equal(quantity_marks(observed, original[name]), quantity_marks(order, current[name])):
                raise ValueError("QQ_EVENT_STOCK_CHANGED_BEFORE_PLANT")

    # Reserve the verified evidence before any planting clicks. One receipt cannot sow twice.
    attempt = manifest_path.parent / "event-plant-attempt.json"
    with attempt.open("x") as f:
        json.dump({"started_at": datetime.now(SHANGHAI).isoformat(), "planting": plan["qq"]["planting"]}, f, ensure_ascii=False)
    used = manifest_path.parent / "event-used-plan.json"
    write_json(used, plan)
    return plant(["--platform", "qq", "--plan", str(used), "--execute"],
                 first_order_check=verify, before_first_seed=require_active)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    try:
        if args.execute and os.environ.get(MANAGED_ENV) != "1":
            child = run_action([sys.executable, __file__, *sys.argv[1:]], timeout=420)
            sys.stdout.write(child.stdout)
            sys.stderr.write(child.stderr)
            sys.exit(child.returncode)
        sys.exit(resume(args.manifest, execute=args.execute))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, ActionCancelled, ActionCleanupError) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}, ensure_ascii=False))
        sys.exit(2)
