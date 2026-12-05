#!/usr/bin/env python3
"""Plant the selected platform's local plan from the standard farm home."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from time import sleep

import numpy as np
from PIL import Image

from anchor_locator import load_gray, normalized_cross_correlation
from farm_capture import capture_window
from farm_fertilize_once import FertilizerStop, click_batch, farm_canvas
from farm_geometry import WindowFrame


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PLAN = ROOT / "data/operation-plan.json"
TEMPLATES = ROOT / "assets/ui/planting"
DAILY_ACTIONS = ("tasks", "fertilizer_reward", "share")
MATCH_THRESHOLD = 0.90
PICKER_DELAY_MS = 650
PAGE_DELAY_MS = 650
PREVIEW_DELAY_MS = 1200
CONFIRM_DELAY_MS = 1400
ORDINARY_SETTLE_SECONDS = 2.8


def match(image, template, rect):
    """Return the best template's top-left point and score in logical pixels."""
    x0, y0, x1, y1 = rect
    scores = normalized_cross_correlation(image[y0:y1, x0:x1], template)
    if scores is None:
        raise ValueError("INVALID_MATCH_REGION")
    row, col = np.unravel_index(scores.argmax(), scores.shape)
    return (x0 + int(col), y0 + int(row)), float(scores[row, col])


def picker_anchor(image, template, picker):
    point, score = match(image, template, picker["search_rect_xyxy_exclusive"])
    if score < MATCH_THRESHOLD:
        raise ValueError("FIRST_PICKER_PAGE_NOT_FOUND")
    # QQ centers the page label, so a wider denominator shifts its prefix without moving the controls.
    x, y = point
    return picker.get("control_anchor_x", x), y


def shifted(point, offset):
    return tuple(a + b for a, b in zip(point, offset))


def checkbox_state(image, point, templates, platform=None):
    x, y = point
    box = (x - 20, y - 21, x + 20, y + 21)
    on_template = templates["on"]
    on_box = box
    if platform == "qq":
        # Keep the checkmark and button face when a bubble changes the surrounding pixels.
        left, top, right, bottom = 4, 5, 4, 6
        on_template = on_template[top:-bottom, left:-right]
        on_box = (box[0] + left, box[1] + top, box[2] - right, box[3] - bottom)
    states = [
        state for state, template, search_box in (
            ("on", on_template, on_box),
            ("off", templates["off"], box),
        )
        if match(image, template, search_box)[1] >= MATCH_THRESHOLD
    ]
    if len(states) != 1:
        raise ValueError("ONE_KEY_STATE_UNKNOWN")
    return states[0]


def seed_slot_offset(picker, slot, page_items=5):
    if type(page_items) is not int or not 1 <= page_items <= 5 or not 1 <= slot <= page_items:
        raise ValueError("INVALID_SEED_PAGE_ITEMS_OR_SLOT")
    # Slot is the ordinal within the page, not the fixed five-icon coordinate.
    position = slot - 1 + (5 - page_items) / 2
    left = int(position)
    right = min(left + 1, 4)
    fraction = position - left
    offsets = picker["seed_slot_offsets"]
    return tuple(a + (b - a) * fraction for a, b in zip(offsets[left], offsets[right]))


def plan_page_sizes(path, platform):
    planting = json.loads(path.read_text())[platform]["planting"]
    return [entry.get("page_items", 5) for entry in plan_seed_entries(planting)]


def plan_seed_entries(planting):
    ordinary = [planting["ordinary"]] if planting["ordinary"] is not None else []
    return planting["special"] + ordinary + planting.get("ordinary_after_exhaustion", [])


def read_qq_warehouse_order(folder):
    from farm_inventory import capture_inventory
    from farm_seed_details import read_order

    captured = capture_inventory(folder, prepare=False, dismiss_crop_atlas_upgrade=True)
    manifest = Path(captured["manifest"])
    return read_order(manifest, captured["order"])


def read_applied_order(path, target, entries):
    from datetime import datetime, timedelta
    from farm_inventory import digest, now
    from farm_seed_details import read_order

    manifest = json.loads(path.read_text())
    age = datetime.fromisoformat(now()) - datetime.fromisoformat(manifest["captured_at"])
    catalog = ROOT / "data/seed-catalog.json"
    if (not timedelta(0) <= age <= timedelta(hours=1)
            or manifest.get("applied_catalog_sha256") != digest(catalog)):
        raise ValueError("APPLIED_ORDER_REQUIRES_FRESH_APPLIED_INVENTORY")
    if manifest.get("window") != {key: target[key] for key in ("pid", "window_id")}:
        raise ValueError("APPLIED_ORDER_REQUIRES_SAME_FARM_WINDOW")
    order = read_order(path)
    stock = {seed["name"]: q for seed in json.loads(catalog.read_text())["seeds"]
             if (q := seed["observations"].get("qq", {})).get("quantity_latest_known", 0) > 0}
    cards = order["entries"]
    if (order["status"] != "warehouse_order_confirmed"
            or set(stock) != {card["name"] for card in cards}
            or any(stock[card["name"]].get("quantity_latest_known_at") != manifest["captured_at"]
                   or stock[card["name"]].get("latest_warehouse_position")
                   != {"page": card["page"], "slot": card["slot"]} for card in cards)):
        raise ValueError("APPLIED_ORDER_NO_LONGER_MATCHES")
    ordinary_field_size = 24 - 4 * sum("plot" in entry for entry in entries)
    required = {}
    for entry in entries:
        name = entry["seed_name"]
        count = 1 if "plot" in entry else entry.get("quantity", ordinary_field_size)
        required[name] = required.get(name, 0) + count
    if any(stock.get(name, {}).get("quantity_latest_known", 0) < count for name, count in required.items()):
        raise ValueError("APPLIED_INVENTORY_INSUFFICIENT")
    return order


def resolve_qq_seed_position(order, remaining_seeds, exhausted_seed=None):
    if order["status"] != "warehouse_order_confirmed":
        slots = [f'{entry["page"]}:{entry["slot"]}' for entry in order["entries"] if entry["name"] is None]
        raise ValueError(f"QQ_WAREHOUSE_ORDER_NEEDS_REVIEW: {', '.join(slots)}")
    by_name = {entry["name"]: entry for entry in order["entries"]}
    if exhausted_seed is not None and exhausted_seed in by_name:
        raise ValueError(f"QQ_PREVIOUS_SEED_NOT_EXHAUSTED: {exhausted_seed}")
    missing = list(dict.fromkeys(name for name in remaining_seeds if name not in by_name))
    if missing:
        raise ValueError(f"QQ_PLANNED_SEED_NOT_IN_WAREHOUSE: {', '.join(missing)}")
    target = by_name[remaining_seeds[0]]
    return target["page"], target["slot"], target["page_items"]


def plant(click, capture, steps, lands, picker, prompt, confirm, templates, page_sizes=None,
          *, platform=None, resolve_position=None, on_planted=None, before_first_seed=None):
    for index, (plot, page, slot, group) in enumerate(steps):
        page_items = page_sizes[index] if page_sizes else 5
        if resolve_position is not None:
            page, slot, page_items = resolve_position(index)
        click(lands[plot], PICKER_DELAY_MS)
        image = capture()
        anchor = picker_anchor(image, templates["page-prefix"], picker)
        if index == 0:
            checkbox = shifted(anchor, picker["checkbox_offset"])
            prompt_rect = prompt["prompt_search_rect"]
            prompt_template = templates["enable-prompt"]
            if checkbox_state(image, checkbox, templates, platform) == "off":
                click(checkbox, PICKER_DELAY_MS)
                if match(capture(), prompt_template, prompt_rect)[1] < MATCH_THRESHOLD:
                    raise ValueError("ONE_KEY_ENABLE_PROMPT_NOT_FOUND")
                click(prompt["confirm_point"], PICKER_DELAY_MS)
                image = capture()
                anchor = picker_anchor(image, templates["page-prefix"], picker)
                checkbox = shifted(anchor, picker["checkbox_offset"])
                if checkbox_state(image, checkbox, templates, platform) != "on":
                    raise ValueError("ONE_KEY_ENABLE_NOT_CONFIRMED")
            if match(image, prompt_template, prompt_rect)[1] >= MATCH_THRESHOLD:
                raise ValueError("ONE_KEY_ENABLE_PROMPT_STILL_OPEN")

        for _ in range(page - 1):
            click(shifted(anchor, picker["next_page_offset"]), PAGE_DELAY_MS)
        if index == 0 and before_first_seed is not None:
            before_first_seed()
        click(shifted(anchor, seed_slot_offset(picker, slot, page_items)), PREVIEW_DELAY_MS if group else 0)
        if not group:
            if on_planted is not None:
                on_planted(index)
            sleep(ORDINARY_SETTLE_SECONDS)
            continue

        button = templates["special-confirm"]
        half_h, half_w = (size // 2 for size in button.shape)
        dx, dy = confirm["offset"]
        x = round(sum(lands[p][0] for p in group) / 4 + dx)
        y = round(sum(lands[p][1] for p in group) / 4 + dy)
        margin_x, margin_y = confirm["margin"]
        box = (x - margin_x - half_w, y - margin_y - half_h,
               x + margin_x + half_w, y + margin_y + half_h)
        point, score = match(capture(), button, box)
        if score < MATCH_THRESHOLD:
            raise ValueError(f"SPECIAL_CONFIRM_NOT_FOUND_AT_PLOT_{plot:02}")
        click(shifted(point, (half_w, half_h)), CONFIRM_DELAY_MS)
        if on_planted is not None:
            on_planted(index)


def planting_steps(special, ordinary, policy, followups=()):
    groups = {entry["entry_plot"]: entry["plots"] for entry in policy["special_2x2"]["direct_entry_map"]}
    forbidden = set(policy["forbidden_single_click"])
    steps = []
    covered = set()
    for plot, page, slot in special:
        group = groups.get(plot)
        if group is None or plot in forbidden or covered.intersection(group):
            raise ValueError(f"INVALID_SPECIAL_ENTRY_{plot:02}")
        steps.append((plot, page, slot, group))
        covered.update(group)
    ordinary_positions = ([ordinary] if ordinary else []) + list(followups)
    for index, position in enumerate(ordinary_positions):
        # Count ordinary selections only; four-plot crops have explicit entries.
        # Preserve the verified single ordinary-only flow (including radish).
        plot = 24 - index if special or followups else 1
        if plot < 1 or plot in forbidden or plot in covered:
            raise ValueError(f"INVALID_ORDINARY_ENTRY_{plot:02}")
        steps.append((plot, *position, None))
    if any(page < 1 or not 1 <= slot <= 5 for _, page, slot, _ in steps):
        raise ValueError("PLAN_REQUIRES_PAGE_AT_LEAST_1_AND_SLOT_1_TO_5")
    return steps


def plan_object(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{name} must have exactly these fields: {', '.join(keys)}")
    return value


def seed_position(value, keys, name):
    if isinstance(value, dict):
        if "quantity" in value and (type(value["quantity"]) is not int or value["quantity"] <= 0):
            raise ValueError("INVALID_PLANNED_SEED_QUANTITY")
        if "seed_name" in value and not isinstance(value["seed_name"], str):
            raise ValueError("INVALID_PLANNED_SEED_NAME")
        value = {key: item for key, item in value.items() if key not in ("seed_name", "quantity")}
    if isinstance(value, dict) and "page_items" in value:
        count = value["page_items"]
        if type(count) is not int or not 1 <= count <= 5 or not 1 <= value.get("slot", 0) <= count:
            raise ValueError("INVALID_SEED_PAGE_ITEMS_OR_SLOT")
        value = {key: item for key, item in value.items() if key != "page_items"}
    position = plan_object(value, keys, name)
    if any(type(position[key]) is not int for key in keys):
        raise ValueError(f"{name} fields must be integers")
    return tuple(position[key] for key in keys)


def read_plan(path, platform, policy, *, require_seed_names=False):
    plan = json.loads(path.read_text(encoding="utf-8"))
    return parse_plan(plan, platform, policy, require_seed_names=require_seed_names)


def parse_plan(plan, platform, policy, *, require_seed_names=False):
    plan = plan_object(plan, ("qq", "wechat"), "plan")
    selected = plan_object(plan[platform], ("planting", "daily"), platform)
    planting = selected["planting"]
    keys = ("special", "ordinary", "ordinary_after_exhaustion") if isinstance(planting, dict) and "ordinary_after_exhaustion" in planting else ("special", "ordinary")
    planting = plan_object(planting, keys, f"{platform}.planting")
    followups = planting.get("ordinary_after_exhaustion", [])
    if not isinstance(followups, list):
        raise ValueError("EXHAUSTION_FOLLOWUPS_MUST_BE_ARRAY")
    if followups and planting["ordinary"] is None:
        raise ValueError("FOLLOWUP_REQUIRES_FIRST_ORDINARY")
    followup_positions = [seed_position(item, ("page", "slot"), f"ordinary_after_exhaustion[{index}]")
                          for index, item in enumerate(followups)]
    daily = plan_object(selected["daily"], DAILY_ACTIONS, f"{platform}.daily")
    if any(type(flag) is not bool for flag in daily.values()):
        raise ValueError(f"{platform}.daily fields must be true or false")
    if not isinstance(planting["special"], list):
        raise ValueError(f"{platform}.planting.special must be an array")
    special = [seed_position(item, ("plot", "page", "slot"), f"{platform}.planting.special[{index}]")
               for index, item in enumerate(planting["special"])]
    ordinary = planting["ordinary"]
    if ordinary is not None:
        ordinary = seed_position(ordinary, ("page", "slot"), f"{platform}.planting.ordinary")
    steps = planting_steps(special, ordinary, policy, followup_positions)
    if followups:
        entries = [planting["ordinary"], *followups]
        quantities = [item.get("quantity") for item in entries]
        capacity = 24 - sum(len(group) for _, _, _, group in steps if group)
        if any(type(q) is not int or q <= 0 for q in quantities) or sum(quantities) != capacity:
            raise ValueError("EXHAUSTION_QUANTITIES_MUST_FILL_REMAINING_FIELD")
    if require_seed_names and platform == "qq":
        names = [entry.get("seed_name") for entry in plan_seed_entries(planting)]
        if any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError("QQ_PLANNED_SEED_NAME_REQUIRED")
        if followups and len(set(names[len(special):])) != 1 + len(followups):
            raise ValueError("QQ_EXHAUSTION_FOLLOWUP_REPEATS_SEED")
    return steps, daily


def main(argv=None, *, before_first_seed=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("qq", "wechat"), required=True)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN, help="Local operation-plan JSON file.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-plan", action="store_true", help="Validate the plan without a farm window.")
    mode.add_argument("--execute", action="store_true", help="Post clicks. Default is a no-click preflight.")
    parser.add_argument("--registry", type=Path, default=ROOT / "_sandbox/farm_window_registry")
    parser.add_argument("--click-helper", type=Path, default=ROOT / "_sandbox/farm_click_batch")
    parser.add_argument("--reuse-radish-position", action="store_true",
                        help="Use the position verified earlier in this white-radish loop.")
    parser.add_argument("--applied-inventory", type=Path,
                        help="Use this window's applied capture before any seed changes.")
    args = parser.parse_args(argv)

    seed_selections = []
    try:
        platform = args.platform
        layout = json.loads((ROOT / "data/ui-layout.json").read_text())
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        steps, daily = parse_plan(plan, platform, layout["plot_policy"],
                                  require_seed_names=args.execute or args.check_plan)
        entries = plan_seed_entries(plan[platform]["planting"])
        if args.applied_inventory and (not args.execute or platform != "qq" or args.reuse_radish_position):
            raise ValueError("APPLIED_INVENTORY_REQUIRES_QQ_EXECUTE")
        if args.reuse_radish_position and (
            not args.execute or platform != "qq" or len(entries) != 1
            or entries[0]["seed_name"] != "白萝卜种子" or entries[0].get("quantity") != 24
            or len(steps) != 1 or steps[0][3]
        ):
            raise ValueError("REUSE_REQUIRES_FULL_FIELD_QQ_WHITE_RADISH")
        page_sizes = [entry.get("page_items", 5) for entry in entries]
        result = {
            "platform": platform,
            "steps": [step[:3] for step in steps],
            "daily_pending": [key for key in DAILY_ACTIONS if daily[key]],
        }
        if args.check_plan or not steps:
            status = "plan_ok_no_click" if args.check_plan else "skipped_no_planting"
            print(json.dumps({"status": status, **result}))
            return 0

        scenes = json.loads((ROOT / "data/ui-anchors.json").read_text())["fixed_points"]["scenes"]
        config = layout["platforms"][platform]
        lands = dict(enumerate((p for row in config["confirmed_land_centers"]["points"] for p in row), 1))
        picker = scenes["planting-switch"]["platforms"][platform]
        prompt = scenes["planting-enable-prompt"]["platforms"][platform]
        special_confirm = scenes["special-confirm"]
        confirm = {
            "offset": special_confirm["platforms"][platform]["coverage_center_to_button_offset_xy"],
            "margin": special_confirm["direct_button_search_margin_xy"],
        }
        templates = {name: load_gray(TEMPLATES / f"{platform}-{name}.png")
                     for name in ("page-prefix", "enable-prompt", "special-confirm")}
        templates.update({state: load_gray(TEMPLATES.parent / "picker" / f"{platform}-one-key-{state}.png")
                          for state in ("on", "off")})

        registry = subprocess.run([str(args.registry), "--platform", platform],
                                  capture_output=True, text=True, check=True, timeout=5)
        payload = json.loads(registry.stdout)
        windows = [w for w in payload["windows"] if w["title"] == "QQ经典农场"]
        if payload["platform"] != platform or len(windows) != 1:
            raise ValueError("FARM_WINDOW_NOT_UNIQUE_FOR_PLATFORM")
        window = windows[0]
        sidebar_width = config.get("embedded_canvas", {}).get("left_sidebar_width", 0)
        canvas = farm_canvas(window, picker["canvas_size"], sidebar_width)
        frame = WindowFrame(window["owner"], window["title"], **canvas)
        target = {key: window[key] for key in ("window_id", "pid", "owner", "title")}
        target.update(frame=canvas, window_frame={key: window[key] for key in canvas})

        def click(point, delay):
            click_batch(args.click_helper, "--execute", target,
                        [{"x": point[0], "y": point[1], "delay_ms": delay}])

        def capture():
            gray = capture_window(frame, platform, layout).gray
            size = (canvas["width"], canvas["height"])
            if gray.shape[::-1] != size:
                gray = np.asarray(Image.fromarray(gray).resize(size, Image.Resampling.LANCZOS))
            return gray

        if args.execute:
            if platform == "qq":
                if not args.reuse_radish_position:
                    evidence = ROOT.parent / "_sandbox"
                    evidence.mkdir(parents=True, exist_ok=True)
                    directory = Path(tempfile.mkdtemp(prefix="qq-planting-warehouse-", dir=evidence))
                names = [entry["seed_name"] for entry in entries]

                def resolve_position(index):
                    if args.reuse_radish_position:
                        page, slot, page_items = (entries[index][key] for key in ("page", "slot", "page_items"))
                        seed_selections.append({"seed_name": names[index], "plot": steps[index][0],
                                                "page": page, "slot": slot, "page_items": page_items,
                                                "actions_sent": False})
                        return page, slot, page_items
                    folder = directory / f"stage-{index + 1:02}"
                    reused_inventory = args.applied_inventory if index == 0 else None
                    manifest = reused_inventory or folder / "manifest.json"
                    record = {"seed_name": names[index], "plot": steps[index][0],
                              "warehouse_manifest": str(manifest.resolve()), "actions_sent": False}
                    seed_selections.append(record)
                    if reused_inventory:
                        from farm_home_check import HomeRecognizer, live_check
                        if not live_check(HomeRecognizer(), ROOT / "_sandbox/farm_home_window")["ready_for_input"]:
                            raise ValueError("HOME_NOT_READY_FOR_APPLIED_ORDER")
                        order = read_applied_order(manifest, target, entries)
                    else:
                        order = read_qq_warehouse_order(folder)
                    if order.get("seed_details"):
                        record["seed_details"] = order["seed_details"]
                    if index == 0 and args.plan.resolve() == DEFAULT_PLAN.resolve():
                        from farm_sweet_potato_event import check_formal_stock
                        check_formal_stock(order, entries)
                    exhausted = names[index - 1] if index and not steps[index - 1][3] else None
                    page, slot, page_items = resolve_qq_seed_position(order, names[index:], exhausted)
                    card = next(e for e in order["entries"] if e["name"] == names[index])
                    expected_plots = 4 if steps[index][3] else 1
                    if card.get("plots_source") == "needs_review":
                        raise ValueError(f"QQ_SEED_FOOTPRINT_UNCONFIRMED: {names[index]}")
                    if card.get("plots") is not None and card["plots"] != expected_plots:
                        raise ValueError(f"QQ_SEED_FOOTPRINT_MISMATCH: {names[index]}")
                    record.update(page=page, slot=slot, page_items=page_items,
                                  card_grade=card.get("card_grade"), plots=card.get("plots"))
                    return page, slot, page_items

                def on_planted(index):
                    seed_selections[index]["actions_sent"] = True

                plant(click, capture, steps, lands, picker, prompt, confirm, templates, page_sizes,
                      platform=platform, resolve_position=resolve_position, on_planted=on_planted,
                      before_first_seed=before_first_seed)
                result["seed_selections"] = seed_selections
                result["steps"] = [[entry["plot"], entry["page"], entry["slot"]]
                                   for entry in seed_selections]
            else:
                plant(click, capture, steps, lands, picker, prompt, confirm, templates, page_sizes)
            status = "planting_clicks_sent_unverified"
        else:
            click_batch(args.click_helper, "--preflight", target,
                        [{"x": lands[p][0], "y": lands[p][1], "delay_ms": 0} for p, _, _, _ in steps])
            status = "preflight_ok_no_click"
        print(json.dumps({"status": status, **result}))
        return 0
    except (FertilizerStop, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        result = {"status": "stopped", "reason": str(exc)}
        if seed_selections:
            result["seed_selections"] = seed_selections
        print(json.dumps(result, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
