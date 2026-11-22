#!/usr/bin/env python3
"""Visit consecutive friends, click one recognized interaction button per friend, and return home."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess

from anchor_locator import load_gray
from farm_daily_clicks import farm_target, find_point, return_home_point
from farm_fertilize_once import FertilizerStop, capture_region, click_batch, template_center
from farm_level_up import dismiss_level_up


ROOT = Path(__file__).resolve().parents[1]
MAX_VISITS = 100


def interaction_target(image, templates, origin):
    """Return the first recognized interaction-button center, preferring steal then work."""
    for template in templates:
        point = template_center(image, template, origin, 0.88)
        if point is not None:
            return point
    return None


def read_interaction_target(target, platform, navigation):
    strip = navigation["action_strip_xyxy"][platform]
    templates = [load_gray(ROOT / "assets/ui/friends" / f"{platform}-{name}.png")
                 for name in ("steal", "work")]
    return interaction_target(capture_region(target["frame"], strip), templates, strip[:2])


def sweep(click, read_action, go_home, entry, first_visit, next_points, limit=MAX_VISITS, after_interaction=lambda: None):
    click(entry, 650)
    click(first_visit, 850)
    interactions = 0
    for index in range(limit):
        action = read_action()
        if action is None:
            go_home()
            return "no_action", interactions
        click(action, 650)
        interactions += 1
        after_interaction()
        if index + 1 < limit:
            click(next_points[min(index, 2)], 850)
    go_home()
    return "visit_limit", interactions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("qq", "wechat"), required=True)
    parser.add_argument("--execute", action="store_true", help="Post clicks. Default is a no-click preflight.")
    parser.add_argument("--registry", type=Path, default=ROOT / "_sandbox/farm_window_registry")
    parser.add_argument("--click-helper", type=Path, default=ROOT / "_sandbox/farm_click_batch")
    args = parser.parse_args()
    clicks = 0
    level_up_dismissals = 0

    try:
        platform = args.platform
        layout = json.loads((ROOT / "data/ui-layout.json").read_text())
        fixed = json.loads((ROOT / "data/ui-anchors.json").read_text())["fixed_points"]
        scenes = fixed["scenes"]
        navigation = scenes["friend-farm-navigation"]
        visits = navigation["views"]
        first = visits["first"]["points"]
        later = visits["next"]["points"]
        entry = find_point(fixed["home"]["points"], platform, "friends")
        first_visit = find_point(scenes["friend-list"]["views"]["first-visit"]["points"], platform, "first-visit")
        next_points = [find_point(first, platform, name) for name in ("second-friend", "third-friend")]
        next_points.append(find_point(later, platform, "fourth-onward"))
        frame, target = farm_target(args.registry, platform, layout)

        def click(point, delay):
            nonlocal clicks
            x, y = point
            click_batch(args.click_helper, "--execute", target, [{"x": x, "y": y, "delay_ms": delay}])
            clicks += 1

        def read_action():
            return read_interaction_target(target, platform, navigation)

        def go_home():
            click(return_home_point(frame, platform, layout), 800)

        if not args.execute:
            click_batch(args.click_helper, "--preflight", target, [
                {"x": x, "y": y, "delay_ms": 0} for x, y in (entry, first_visit, *next_points)
            ])
            print(json.dumps({"status": "preflight_ok_no_click", "clicks_sent": 0}))
            return 0

        def after_interaction():
            nonlocal level_up_dismissals
            if platform == 'qq':
                level_up_dismissals += dismiss_level_up(lambda rect: capture_region(target['frame'], rect), click)

        reason, interactions = sweep(click, read_action, go_home, entry, first_visit, next_points,
                                     after_interaction=after_interaction)
        status = "return_home_click_sent" if reason == "no_action" else "stopped_return_home_click_sent"
        print(json.dumps({"status": status, "reason": reason, "interaction_clicks": interactions,
                          "clicks_sent": clicks, "level_up_dismissals": level_up_dismissals}))
        return 0 if reason == "no_action" else 2
    except (FertilizerStop, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc), "clicks_sent": clicks,
                          "level_up_dismissals": level_up_dismissals}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
