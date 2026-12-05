"""Summarize a paused capture's local image evidence without using QQ or OCR."""

from __future__ import annotations

import argparse
from itertools import groupby
import json
from math import ceil, floor
from pathlib import Path

from PIL import Image, ImageChops

from .pending_scroll_recovery import _fixed_header_end


def _right_edge_marks(image: Image.Image, top: int) -> list[list[int]]:
    """Report candidate scrollbar spans in the native right-edge strip."""
    if image.width < 12:
        return []
    edge = image.crop((image.width - 12, top, image.width, image.height)).convert("L")
    rows = (12 <= edge.getpixel((0, y)) - edge.getpixel((6, y)) <= 90 for y in range(edge.height))
    spans = []
    start = top
    for marked, run in groupby(rows):
        end = start + sum(1 for _ in run)
        if marked and end - start >= 10:
            spans.append([start, end])
        start = end
    return spans


def _compare(first: Image.Image, second: Image.Image, region: dict) -> dict:
    if first.size != second.size:
        return {"sizes_differ": [first.size, second.size]}
    width, height = first.size
    left = floor(region["x"] * width)
    top = floor((1 - region["y"] - region["height"]) * height)
    right = ceil((region["x"] + region["width"]) * width)
    bottom = floor((1 - region["y"]) * height)
    pane = (left, top, right, bottom)
    date_strip_end = _fixed_header_end(first, second, pane, pane)
    body_top = date_strip_end or top
    body_box = (left, body_top, right, bottom)
    difference = ImageChops.difference(first.crop(body_box).convert("RGB"), second.crop(body_box).convert("RGB"))
    bands = []
    for band in range(4):
        start = band * difference.height // 4
        end = (band + 1) * difference.height // 4
        if difference.crop((0, start, difference.width, end)).getbbox():
            bands.append(band + 1)
    return {
        "frame_size_px": [width, height],
        "same_fixed_date_strip": date_strip_end is not None,
        "changed_body_quarters_top_to_bottom": bands,
        "body_change_box_relative_to_body": difference.getbbox(),
        "right_edge_marks": [_right_edge_marks(first, top), _right_edge_marks(second, top)],
    }


def _read_image(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGBA")


def inspect(log: Path) -> dict:
    """Find the last pause and summarize the evidence from that attempt only."""
    lines = log.read_text(encoding="utf-8").splitlines()
    pause_line = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("CAPTURE_PAUSED ")), None)
    if pause_line is None:
        raise ValueError("no CAPTURE_PAUSED event in this log")
    event = json.loads(lines[pause_line].removeprefix("CAPTURE_PAUSED "))
    page_prefix = f"page-{event['page_index']:06d}-"
    wheels = []
    for line in reversed(lines[:pause_line]):
        if line.startswith(("FRAME ", "CAPTURE_PAUSED ")):
            break
        label, _, value = line.partition(" ")
        if label in {"END_CHECK_EVIDENCE", "SCROLL_FAILURE_EVIDENCE"}:
            directory = Path(value)
            if directory.name.startswith(page_prefix) and directory not in wheels:
                wheels.append(directory)
    wheels.reverse()
    if event.get("wheel_evidence"):
        directory = Path(event["wheel_evidence"])
        if directory not in wheels:
            wheels.append(directory)

    output = {key: event[key] for key in ("group_key", "date", "page_index", "reason")}
    wheel_summaries = []
    for directory in wheels:
        try:
            evidence = json.loads((directory / "comparison.json").read_text(encoding="utf-8"))
            before = _read_image(directory / "before.png")
            after = _read_image(directory / "after.png")
            wheel_summaries.append({"evidence": directory.name, **_compare(before, after, evidence["region"])})
        except (OSError, ValueError, KeyError) as exc:
            wheel_summaries.append({"evidence": directory.name, "unavailable": str(exc)})
    output["wheels"] = wheel_summaries

    saved = Path(event["last_saved"])
    try:
        previous = _read_image(saved)
        region = json.loads(saved.with_name("meta.json").read_text(encoding="utf-8"))["region"]
        if wheels:
            latest = _read_image(wheels[-1] / "after.png")
            output["last_saved_to_last_wheel"] = _compare(previous, latest, region)
        else:
            latest = previous
        output["observations_from_latest_view"] = [
            {"evidence": Path(path).name, **_compare(latest, _read_image(Path(path)), region)}
            for path in event["observations"]
        ]
    except (OSError, ValueError, KeyError) as exc:
        output["remaining_evidence_unavailable"] = str(exc)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="log for the paused single-day capture")
    args = parser.parse_args()
    try:
        report = inspect(args.log)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
