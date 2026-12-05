#!/usr/bin/env python3
"""QQ warehouse card grades and verified detail captures for unresolved seeds."""
import argparse
import fcntl
import hashlib
import re
from io import BytesIO
import json
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import cv2
import numpy as np
from PIL import Image

import farm_inventory as inv

# Middle of the bottom quality stripe in the normalized QQ warehouse.
# Sources: 2026-11-27 06:29, views 00 and 01, including the white radish.
GRADES = {
    "gold": ((200, 154, 48), 4),
    "purple": ((165, 146, 230), 1),
    "blue": ((160, 184, 239), 1),
    "white": ((203, 190, 164), 1),
}


def card_grade(image, center):
    x, y = center
    if y + 49 >= inv.GRID[3]:
        return None
    patch = np.asarray(image.crop((x-16, y+45, x+17, y+49)), dtype=np.int16)
    for grade, (rgb, _) in GRADES.items():
        if (np.abs(patch - rgb).max(axis=2) <= 8).mean() >= .80:
            return grade
    return None


def read_order(path, order=None):
    if order is None:
        order = inv.recognize_inventory(path)
    manifest = json.loads(path.read_text())
    entries = {(e["page"], e["slot"]): e for e in order["entries"]}
    count = 0
    for view in manifest["views"]:
        with Image.open(path.parent / view["path"]) as source:
            image = source.convert("RGB").resize(inv.WAREHOUSE_SIZE, Image.Resampling.LANCZOS)
        rows = inv.locate_seed_cells(image)["rows"]
        start = count - (order["overlap_rows"][view["index"]-1] if view["index"] else 0)
        for page, row in enumerate(rows, start + 1):
            for cell in row:
                entry = entries[(page, cell["column"])]
                grade = card_grade(image, cell["center"])
                if grade and entry.get("card_grade", grade) != grade:
                    raise ValueError("WAREHOUSE_GRADE_CONFLICT")
                if grade:
                    entry.update(card_grade=grade, plots=GRADES[grade][1])
        count = start + len(rows)
    seeds = json.loads((inv.ROOT / "data/seed-catalog.json").read_text())["seeds"]
    known = {s["name"]: s["observations"].get("qq", {}) for s in seeds}
    for entry in order["entries"]:
        obs = known.get(entry["name"], {})
        if entry.get("plots"):
            entry["plots_source"] = "qq_warehouse_card"
        elif obs.get("plots") in (1, 4) and obs.get("plots_source") in ("qq_warehouse_card", "player_reference"):
            entry.update(plots=obs["plots"], plots_source=obs["plots_source"])
        elif obs.get("detail_source"):
            entry["plots_source"] = "needs_review"
    return order


def selected_detail(image, cell):
    x, y = cell["center"]
    border = np.asarray(image.crop((x-56, y-19, x-44, y+19)), dtype=np.int16)
    if ((border[:,:,1] - border[:,:,0] > 65) & (border[:,:,1] - border[:,:,2] > 65)).sum() < 50:
        return False
    icon = np.asarray(image.crop((x-20, y-19, x+20, y+19)))
    detail = np.asarray(image.crop((46, 790, 137, 884)))
    template = cv2.resize(icon, None, fx=.9, fy=.9)
    score = cv2.matchTemplate(detail, template, cv2.TM_CCOEFF_NORMED)
    return cv2.minMaxLoc(score)[1] >= .85


def image_row(image, row):
    return [(c["icon_rect"], np.asarray(image.crop(c["icon_rect"]))) for c in row]


def collect_details(path, manifest, order, image, target, layout):
    unknown = [e for e in order["entries"] if e["name"] is None]
    evidence = Path(tempfile.mkdtemp(prefix="details-", dir=path.parent))
    references = {}
    pending = {(e["page"], e["slot"]): e for e in unknown}
    pages = {}
    for entry in order["entries"]:
        pages.setdefault(entry["page"], []).append(entry)
    for page, entries in pages.items():
        view = manifest["views"][entries[0]["view_index"]]
        with Image.open(path.parent / view["path"]) as source:
            reference_image = source.convert("RGB").resize(inv.WAREHOUSE_SIZE, Image.Resampling.LANCZOS)
        references[page] = [(e["icon_rect"], np.asarray(reference_image.crop(e["icon_rect"]))) for e in entries]

    details = []
    def capture_same_window():
        live, current_target = inv.checked_image(layout)
        if current_target != target:
            raise ValueError("WAREHOUSE_WINDOW_CHANGED_DURING_DETAILS")
        return live

    def inspect_view(image):
        for row in inv.locate_seed_cells(image)["rows"]:
            actual = image_row(image, row)
            matches = [page for page, ref in references.items() if inv.same_icon_row(ref, actual)]
            if len(matches) != 1:
                continue
            page = matches[0]
            for cell in row:
                key = (page, cell["column"])
                if key not in pending:
                    continue
                # Preserve a full, unclipped grid icon for both dossier crops.
                x, y = cell["center"]
                if y-32 < inv.GRID[1] or y+32 >= inv.GRID[3]:
                    continue
                live = capture_same_window()
                current = [r for r in inv.locate_seed_cells(live)["rows"]
                           if r == row and inv.same_icon_row(references[page], image_row(live, r))]
                if len(current) != 1:
                    raise ValueError("WAREHOUSE_DETAIL_ROW_CHANGED")
                if not selected_detail(live, cell):
                    inv.click_point(target, (x, y))
                image = capture_same_window()
                if (not inv.same_icon_row(actual, image_row(image, row))
                        or not selected_detail(image, cell)):
                    raise ValueError(f"SEED_DETAIL_SELECTION_UNCONFIRMED: {key}")
                grade = card_grade(image, cell["center"])
                previous_grade = pending[key].get("card_grade")
                if grade and previous_grade and grade != previous_grade:
                    raise ValueError(f"WAREHOUSE_GRADE_CONFLICT: {key}")
                grade = grade or previous_grade
                shot = evidence / f"seed-{page}-{cell['column']}.png"
                image.save(shot)
                details.append(dict(page=page, slot=cell["column"], image=str(shot.resolve()),
                                    sha256=inv.digest(shot), observed_at=inv.now(),
                                    center=[x,y], icon_rect=cell["icon_rect"], card_grade=grade,
                                    plots=GRADES[grade][1] if grade else None))
                del pending[key]
                inv.write_json(evidence / "selected.json", details)
        return image

    # The first scan ended at the bottom. Walk back only as far as needed.
    for index in range(20):
        image = inspect_view(image)
        if not pending or index == 19:
            break
        inv.scroll(target, "top")
        next_image = capture_same_window()
        if inv.same_grid(image, next_image):
            break
        image = next_image
    if pending:
        raise ValueError(f"SEED_DETAIL_SLOTS_NOT_CONFIRMED: {list(pending)}; evidence={evidence}")
    return evidence, details


def write_detail_report(path, evidence, details):
    report = {"status": "seed_details_captured", "manifest": str(path.resolve()), "details": details,
              "warehouse_closed": True, "report": str((evidence / "report.json").resolve()),
              "observations": str((evidence / "observations.json").resolve())}
    save_detail_report(report)
    return report


def save_detail_report(report):
    records = [{"page": d["page"], "slot": d["slot"], "name": d.get("ocr_name", ""),
                "quantity": None, **{key: None for key in DETAIL_FIELDS}} for d in report["details"]]
    inv.write_json(Path(report["observations"]), records)
    inv.write_json(Path(report["report"]), report)


def add_detail_ocr(report):
    from farm_sell_crops import ocr
    evidence = Path(report["report"]).parent
    for detail in report["details"]:
        with Image.open(detail["image"]) as shot:
            try:
                lines = ocr(shot, evidence / f"ocr-{detail['page']}-{detail['slot']}.png",
                            rect=(20, 759, 581, 965), scale=2)
                detail["detail_text"] = [line["text"] for line in lines]
                titles = [line["text"].strip() for line in lines
                          if .18 < line["x"] < .64 and .09 < line["y"] < .28
                          and line["confidence"] >= .85 and line["text"].strip().endswith("种子")]
                if len(titles) == 1:
                    detail["ocr_name"] = titles[0]
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                detail["ocr_unavailable"] = str(exc)
    save_detail_report(report)


DETAIL_FIELDS = ("mature_time", "harvests", "exp_per_harvest", "yield_per_harvest",
                 "income_per_harvest", "seed_price_display", "fruit_value_display")


def png_bytes(image):
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def register_details(report_path, observations_path):
    report = json.loads(report_path.read_text())
    if report.get("status") != "seed_details_captured" or not report.get("warehouse_closed"):
        raise ValueError("COMPLETE_DETAIL_REPORT_REQUIRED")
    records = json.loads(observations_path.read_text())
    details = {(d["page"], d["slot"]): d for d in report["details"]}
    if (not details or len(records) != len(details)
            or {(r["page"], r["slot"]) for r in records} != set(details)):
        raise ValueError("EVERY_CAPTURED_SLOT_REQUIRED")
    names = [r["name"] for r in records]
    if any(not isinstance(n, str) or not n.strip() or n != n.strip() for n in names) or len(set(names)) != len(names):
        raise ValueError("UNIQUE_VERIFIED_NAMES_REQUIRED")
    root = inv.ROOT
    with (root / "data/.inventory-apply.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        catalog_path = root / "data/seed-catalog.json"
        manifest_path = Path(report["manifest"])
        manifest = json.loads(manifest_path.read_text())
        registration = {"report_sha256": inv.digest(report_path), "observations_sha256": inv.digest(observations_path)}
        pending = manifest.get("registration_pending", {})
        resumable_hash = (pending.get("catalog_sha256") if
                          all(pending.get(k) == v for k, v in registration.items()) else None)
        if (manifest.get("applied_catalog_sha256")
                or inv.digest(catalog_path) not in (manifest["catalog_sha256_before"], resumable_hash)):
            raise ValueError("CATALOG_CHANGED_SINCE_CAPTURE")
        catalog = json.loads(catalog_path.read_text())
        icons = root / "assets/ui/warehouse/seed-icons"
        sources = json.loads((icons / "sources.json").read_text())
        indexed = {s["name"]: s for s in catalog["seeds"]}
        used_paths = {s["image"] for s in catalog["seeds"] if s.get("image")}
        image_dir = root / "assets/seeds"
        next_id = max(int(p.stem.split("-")[1]) for p in image_dir.glob("seed-[0-9]*.png")) + 1
        templates = dict(inv.load_warehouse_icons())
        files = {}
        checks = []
        for r in records:
            detail = details[(r["page"], r["slot"])]
            path = Path(detail["image"])
            if inv.digest(path) != detail["sha256"] or type(r["quantity"]) is not int or r["quantity"] <= 0:
                raise ValueError("VERIFIED_DETAIL_IMAGE_AND_QUANTITY_REQUIRED")
            with Image.open(path) as raw:
                img = raw.convert("RGB")
            x, y = detail["center"]
            cell = next((c for row in inv.locate_seed_cells(img)["rows"] for c in row
                         if c["center"] == [x,y] and c["column"] == r["slot"]), None)
            if cell is None or cell["icon_rect"] != detail["icon_rect"] or not selected_detail(img, cell):
                raise ValueError("VERIFIED_SELECTED_CELL_REQUIRED")
            grade = card_grade(img, cell["center"]) or detail.get("card_grade")
            name = r["name"]
            if detail.get("ocr_name") and detail["ocr_name"] != name and not r.get("title_correction"):
                raise ValueError(f"OCR_NAME_DIFFERS_FROM_OBSERVATION: {name}")
            item = indexed.get(name)
            if item is None:
                item = {"name": name, "observations": {}}
                catalog["seeds"].append(item)
                indexed[name] = item
            if not item.get("image"):
                while f"assets/seeds/seed-{next_id:03}.png" in used_paths:
                    next_id += 1
                item["image"] = f"assets/seeds/seed-{next_id:03}.png"
                next_id += 1
                icon_rect = [x-32,y-32,x+32,y+32]
                item["image_source"] = {"file": str(path), "sha256": detail["sha256"], "rect": icon_rect}
            display_path = root / item["image"]
            if not display_path.exists():
                source = item.get("image_source", {})
                if source.get("sha256") != detail["sha256"]:
                    raise ValueError(f"DISPLAY_ICON_SOURCE_MISMATCH: {name}")
                files[display_path] = png_bytes(img.crop(source["rect"]))
            icon_file = Path(item["image"]).name
            icon = img.crop(cell["icon_rect"])
            checks.append((name, np.asarray(icon)))
            if (icons / icon_file).exists() and name not in templates:
                raise ValueError(f"ICON_FILENAME_CONFLICT: {icon_file}")
            if name not in templates:
                files[icons / icon_file] = png_bytes(icon)
                templates[name] = np.asarray(icon)
            if icon_file not in sources:
                sources[icon_file] = {"source": str(path), "source_sha256": detail["sha256"],
                                      "rect": cell["icon_rect"]}
            obs = item["observations"].setdefault("qq", {"platform":"qq","name":name})
            if (obs.get("details_observed_at") or "") > detail["observed_at"]:
                raise ValueError(f"NEWER_DETAIL_ALREADY_REGISTERED: {name}")
            if "quantity_initial_snapshot" not in obs and "quantity_first_observed" not in obs:
                obs.update(quantity_first_observed=r["quantity"], quantity_first_observed_at=detail["observed_at"])
            for key in DETAIL_FIELDS:
                value = r[key]
                if value is not None:
                    if not isinstance(value,str) or not value.strip():
                        raise ValueError(f"INVALID_DETAIL_FIELD: {key}")
                    obs[key] = value.strip()
            obs.update(details_observed_at=detail["observed_at"], detail_source=str(path))
            reference = r.get("player_reference")
            if reference is not None:
                if (not isinstance(reference, dict) or not isinstance(reference.get("url"), str)
                        or urlparse(reference["url"]).scheme not in ("https", "http")
                        or not urlparse(reference["url"]).hostname or reference.get("name") != name
                        or not isinstance(reference.get("finding"), str) or not reference["finding"].strip()):
                    raise ValueError(f"INVALID_PLAYER_REFERENCE: {name}")
                plots = reference.get("plots")
                if plots is not None and (type(plots) is not int or plots not in (1, 4)):
                    raise ValueError(f"INVALID_PLAYER_FOOTPRINT: {name}")
                obs["player_reference"] = reference
                if plots and not grade:
                    obs.update(plots=plots, plots_source="player_reference")
            if grade:
                obs.update(card_grade=grade, plots=GRADES[grade][1], plots_source="qq_warehouse_card")
        if any(inv.identify_seed(icon, templates)["name"] != name for name, icon in checks):
            raise ValueError("NEW_TEMPLATE_IDENTITY_CONFLICT")
        # Recheck all previously resolved cells with the proposed templates before publishing.
        before = inv.recognize_inventory(manifest_path)
        after = inv.recognize_inventory(manifest_path, icons=templates)
        resolved = {(r["page"],r["slot"]):r["name"] for r in records}
        for old, new in zip(before["entries"], after["entries"], strict=True):
            expected = resolved.get((old["page"],old["slot"]),old["name"])
            if expected is None or expected != new["name"] or old["name"] not in (None, expected):
                raise ValueError("WAREHOUSE_ORDER_CHANGED_OR_UNRESOLVED")
        catalog["seed_count_unique"] = len(catalog["seeds"])
        catalog["platform_entry_counts"]["qq"] = sum("qq" in i["observations"] for i in catalog["seeds"])
        doc = root / "docs/seed-catalog.md"
        markdown = re.sub(r"(档案覆盖 \*\*)\d+( 种种子\*\*)",
                          lambda m: f"{m[1]}{len(catalog['seeds'])}{m[2]}", doc.read_text(), count=1)
        # Each asset is complete before publication. Identical content is safe to replay.
        # Write images after the catalog mapping so readers never encounter an unmapped template.
        registration["catalog_sha256"] = hashlib.sha256(
            json.dumps(catalog, ensure_ascii=False, indent=2).encode()
        ).hexdigest()
        manifest["registration_pending"] = registration
        inv.write_json(manifest_path, manifest)
        inv.write_json(catalog_path, catalog)
        for path, blob in files.items():
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                temp.write(blob)
                staged = Path(temp.name)
            staged.replace(path)
            if path.read_bytes() != blob:
                raise ValueError("ICON_READBACK_FAILED")
        inv.write_json(icons / "sources.json", sources)
        doc.write_text(markdown)
        if doc.read_text() != markdown:
            raise ValueError("MARKDOWN_READBACK_FAILED")
        manifest["registered_catalog_sha256"] = inv.digest(catalog_path)
        manifest["registered_seed_names"] = [entry["name"] for entry in after["entries"]]
        del manifest["registration_pending"]
        inv.write_json(manifest_path, manifest)
        return {"status":"seed_details_registered", "names":names,
                "manifest": str(manifest_path.resolve()),
                "next":"Read quantities from the original capture and apply that manifest."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--manifest", type=Path)
    inputs.add_argument("--register", type=Path, help="Selected-card report for offline registration.")
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--execute", action="store_true", help="Write verified seed details to the local catalog.")
    args = parser.parse_args()
    try:
        if args.register:
            if not args.execute or not args.observations:
                raise ValueError("REGISTER_REQUIRES_OBSERVATIONS_AND_EXECUTE")
            result = register_details(args.register, args.observations)
        else:
            if args.execute:
                raise ValueError("DETAIL_CAPTURE_RUNS_INSIDE_FARM_INVENTORY_CAPTURE")
            result = read_order(args.manifest)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, inv.FertilizerStop) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
