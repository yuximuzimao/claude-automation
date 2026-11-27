#!/usr/bin/env python3
"""Run the QQ in-farm round after the user has confirmed the mini-program is open."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
from time import sleep
from zoneinfo import ZoneInfo

from farm_harvest_once import validate_planted_plan
from farm_plant_once import read_plan
from farm_process import ActionCancelled, ActionCleanupError, run_action
from farm_radish_xp import DEFAULT_ROUNDS, PROGRESS_PATH, load_progress, radish_plan


ROOT = Path(__file__).resolve().parents[1]
POST_INITIAL_FERTILIZER_WAIT_SECONDS = 2.2


def command(script, *args):
    return ["python3.13", str(ROOT / "scripts" / script), *args]


def workflow(radish_rounds, harvest_plan, *, field_state="tail", tasks=True, friends=True, reward=True):
    if field_state not in ("tail", "mature", "empty") or not 0 <= radish_rounds <= 5:
        raise ValueError("INVALID_FIELD_STATE_OR_RADISH_ROUNDS")
    steps = []
    if field_state == "tail":
        steps += [command("farm_fertilize_once.py", "--platform", "qq", "--execute"),
                  ("sleep", POST_INITIAL_FERTILIZER_WAIT_SECONDS)]
    if field_state != "empty":
        steps.append(command("farm_harvest_once.py", "--platform", "qq", "--planted-plan", str(harvest_plan), "--mature-confirmed", "--execute"))
    if radish_rounds:
        steps.append(command("farm_radish_xp.py", "--rounds", str(radish_rounds), "--execute"))
    steps.append(command("farm_plant_once.py", "--platform", "qq", "--execute"))
    if tasks:
        steps.append(command("farm_daily_task_once.py", "--platform", "qq", "--execute"))
    if friends:
        steps.append(command("farm_friend_sweep.py", "--platform", "qq", "--execute"))
    if reward:
        steps.append(command("farm_daily_fertilizer_reward.py", "--platform", "qq", "--execute"))
    return steps


def daily_radish_remaining():
    date = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    remaining = DEFAULT_ROUNDS - load_progress(PROGRESS_PATH, date)["completed_rounds"]
    if remaining:
        radish_plan(rounds=remaining)
    return remaining


def dismissal_count(reply):
    count = reply.get("level_up_dismissals", 0)
    if type(count) is not int or count < 0:
        raise ValueError("INVALID_LEVEL_UP_DISMISSALS")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    radish_mode = parser.add_mutually_exclusive_group()
    radish_mode.add_argument("--radish-rounds", type=int, choices=range(6), default=0)
    radish_mode.add_argument("--daily-radish", action="store_true",
                             help="After a full-field harvest, complete today's remaining radish rounds.")
    parser.add_argument("--field-state", choices=("tail", "mature", "empty"), required=True)
    parser.add_argument("--tasks", action="store_true")
    parser.add_argument("--friends", action="store_true")
    parser.add_argument("--reward", action="store_true")
    parser.add_argument("--harvest-plan", type=Path, help="Explicit completed planting record; required for nonempty field.")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    try:
        layout = json.loads((ROOT / "data/ui-layout.json").read_text())
        anchors = json.loads((ROOT / "data/ui-anchors.json").read_text())
        if args.field_state != "empty":
            validate_planted_plan(args.harvest_plan, "qq", layout, anchors, full_field=True)
        read_plan(ROOT / "data/operation-plan.json", "qq", layout["plot_policy"], require_seed_names=True)
        if args.daily_radish:
            if args.field_state == "empty":
                raise ValueError("DAILY_RADISH_REQUIRES_FULL_FIELD_HARVEST")
            # The radish subprocess resolves the Shanghai date after harvest.
            # Pass the daily cap so midnight before its startup cannot truncate it.
            args.radish_rounds = DEFAULT_ROUNDS if args.execute else daily_radish_remaining()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "rejected_rewrite_required", "failed_stage": "preflight",
                          "completed_stages": [], "reason": str(exc)}, ensure_ascii=False))
        return 2

    steps = workflow(args.radish_rounds, args.harvest_plan, field_state=args.field_state,
                     tasks=args.tasks, friends=args.friends, reward=args.reward)
    if not args.execute:
        printable = [
            {"sleep_seconds": step[1]} if isinstance(step, tuple) else {"command": step[2:]}
            for step in steps
        ]
        print(json.dumps({
            "status": "plan_ok_no_click",
            "scope": "farm_already_open_to_actions_complete",
            "steps": printable,
            "post_actions": ["close mini-program outside this script", "inventory bookkeeping", "create harvest reminder"],
        }, ensure_ascii=False))
        return 0

    completed = []
    planting = []
    radish = None
    harvest_level_up_dismissals = None
    sweet_potato_reward_dismissed = False
    level_up_dismissals = 0
    level_up_steps = ("farm_fertilize_once.py", "farm_harvest_once.py", "farm_radish_xp.py")

    def stop(name, **failure):
        print(json.dumps({"status": "stopped", "failed_stage": name, "completed_stages": completed,
                          "radish": radish, "harvest_level_up_dismissals": harvest_level_up_dismissals,
                          "level_up_dismissals": level_up_dismissals,
                          "sweet_potato_reward_dismissed": sweet_potato_reward_dismissed,
                          **failure}, ensure_ascii=False))
        return 2

    # The opening check can pass before a delayed game update covers the field.
    # Reuse the recognized-dismissal guard without reactivation or startup wait.
    guard = "farm_home_check.py"
    try:
        result = run_action(command(guard, "--live", "--pre-action"), timeout=70)
    except (subprocess.TimeoutExpired, ActionCancelled, ActionCleanupError, OSError) as exc:
        return stop(guard, reason=str(exc), process_group_stopped=True)
    try:
        home = json.loads(result.stdout)
        if (result.returncode or not isinstance(home, dict) or home.get("mode") != "live"
                or home.get("state") != "home" or home.get("ready_for_input") is not True
                or home.get("visual_ready") is not True):
            raise ValueError("HOME_NOT_READY_BEFORE_FIRST_ACTION")
    except (ValueError, TypeError) as exc:
        return stop(guard, reason=str(exc), detail=result.stdout.strip() or result.stderr.strip())

    for step in steps:
        if isinstance(step, tuple):
            sleep(step[1])
            continue
        name = Path(step[1]).name
        try:
            result = run_action(step, timeout=420)
        except (subprocess.TimeoutExpired, ActionCancelled, ActionCleanupError, OSError) as exc:
            return stop(name, reason=str(exc), process_group_stopped=True)
        if result.returncode:
            if name in level_up_steps:
                try:
                    reply = json.loads(result.stdout)
                    if isinstance(reply, dict):
                        level_up_dismissals += dismissal_count(reply)
                        if name == "farm_radish_xp.py":
                            radish = reply
                except ValueError:
                    pass  # Preserve the original subprocess failure and its raw output.
            return stop(name, detail=result.stdout.strip() or result.stderr.strip())
        if name in (*level_up_steps, "farm_plant_once.py"):
            try:
                reply = json.loads(result.stdout)
                if not isinstance(reply, dict):
                    raise ValueError("UNEXPECTED_FARM_ACTION_RESULT")
                dismissals = dismissal_count(reply) if name in level_up_steps else 0
                if name == "farm_fertilize_once.py":
                    if reply["status"] != "fertilizer_click_sent":
                        raise ValueError("UNEXPECTED_FERTILIZER_STATUS")
                elif name == "farm_harvest_once.py":
                    harvest_level_up_dismissals = dismissals
                    sweet_potato_reward_dismissed = reply.get("sweet_potato_reward_dismissed") is True
                elif name == "farm_radish_xp.py":
                    if reply["status"] != "radish_rounds_sent":
                        raise ValueError("UNEXPECTED_RADISH_STATUS")
                    radish = reply
                elif reply["status"] == "planting_clicks_sent_unverified":
                    planting = reply["seed_selections"]
                elif reply["status"] != "skipped_no_planting":
                    raise ValueError("UNEXPECTED_PLANTING_STATUS")
                level_up_dismissals += dismissals
            except (ValueError, KeyError, TypeError) as exc:
                return stop(name, reason=str(exc), detail=result.stdout.strip())
        completed.append(name)

    print(json.dumps({"status": "qq_round_actions_sent", "completed_stages": completed,
                      "seed_selections": planting,
                      "radish": radish,
                      "level_up_dismissals": level_up_dismissals,
                      "sweet_potato_reward_dismissed": sweet_potato_reward_dismissed,
                      "harvest_level_up_dismissals": harvest_level_up_dismissals}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
