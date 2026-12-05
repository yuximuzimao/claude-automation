import json
from pathlib import Path
import sys

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from anchor_locator import load_gray
from farm_geometry import WindowFrame
from farm_friend_sweep import interaction_target, sweep
import farm_harvest_once as harvest
from farm_harvest_once import special_points


def test_friend_sweep_visits_second_third_and_reuses_later_slot():
    events = []
    actions = iter(["action-1", "action-2", "action-3", "action-4", "action-5", None])
    result = sweep(
        lambda point, _: events.append(point), lambda: next(actions), lambda: events.append("home"),
        "friends", "first", ("second", "third", "later"),
    )
    assert result == ("no_action", 5)
    assert events == [
        "friends", "first", "action-1", "second", "action-2", "third",
        "action-3", "later", "action-4", "later", "action-5", "later", "home",
    ]


def test_friend_sweep_returns_home_without_clicking_when_no_action():
    events = []
    result = sweep(
        lambda point, _: events.append(point), lambda: None, lambda: events.append("home"),
        "friends", "first", ("second", "third", "later"),
    )
    assert result == ("no_action", 0)
    assert events == ["friends", "first", "home"]


def test_dual_buttons_clicks_recognized_button_center_without_fixed_shared_point():
    anchors = json.loads((ROOT / "data/ui-anchors.json").read_text())
    strip = anchors["fixed_points"]["scenes"]["friend-farm-navigation"]["action_strip_xyxy"]["wechat"]
    templates = [load_gray(ROOT / "assets/ui/friends" / f"wechat-{name}.png") for name in ("steal", "work")]
    image = np.zeros((strip[3] - strip[1], strip[2] - strip[0]), dtype=np.float32)
    expected = []
    for center_x, template in zip((258, 358), templates):
        h, w = template.shape
        x0 = center_x - strip[0] - w // 2
        y0 = 852 - strip[1] - h // 2
        image[y0:y0+h, x0:x0+w] = template
        expected.append((center_x + (w % 2) / 2, 852 + (h % 2) / 2))

    assert interaction_target(image, templates, strip[:2]) == pytest.approx(expected[0])


def test_special_harvest_uses_confirmed_point_without_images():
    anchors = json.loads((ROOT / "data/ui-anchors.json").read_text())
    config = anchors["anchors"]["onekey_harvest"]["platforms"]["qq"]
    assert special_points([1, 7], config) == [(338, 535), (422, 577)]
    assert special_points([], config) == []
    with pytest.raises(ValueError, match="SPECIAL_HARVEST_POINT_NOT_VALIDATED_13"):
        special_points([1, 13], config)


@pytest.mark.parametrize("harvest_x,show_farm,radish_args,settle_seconds", [
    (204, True, [], 2.8),
    (252, False, [], 2.8),
    (None, True, [], None),
    (252, False, ["--radish"], 1.8),
    (252, False, ["--radish", "--wait-for-radish"], 1.8),
])
def test_qq_harvest_clicks_hand_across_button_slots(
    harvest_x, show_farm, radish_args, settle_seconds, monkeypatch, capsys,
):
    screenshot = np.zeros((1111, 603), dtype=np.float32)
    if harvest_x is not None:
        template = load_gray(ROOT / "assets/ui/onekey-harvest.png")
        height, width = template.shape
        screenshot[765:765+height, harvest_x:harvest_x+width] = template
    if show_farm:
        template = load_gray(ROOT / "assets/ui/onekey-farm.png")
        height, width = template.shape
        screenshot[727:727+height, 296:296+width] = template

    frame = WindowFrame("QQ小程序", "QQ经典农场", 979, 165, 603, 1111)
    monkeypatch.setattr(sys, "argv", ["harvest", "--platform", "qq", "--ordinary-only", "--execute", *radish_args])
    monkeypatch.setattr(harvest, "farm_target", lambda *_: (frame, {"frame": {}}))

    def capture_region(_canvas, rect):
        x0, y0, x1, y1 = rect
        return screenshot[y0:y1, x0:x1]

    monkeypatch.setattr(harvest, "capture_region", capture_region)
    events = []
    monkeypatch.setattr(harvest, "sleep", lambda seconds: events.append(("wait", seconds)))
    monkeypatch.setattr(harvest, "wait_for_level_up", lambda _: events.append("check_level_up") or False)
    clicks = []

    def click_batch(_helper, mode, _target, actions):
        if mode == "--execute":
            clicks.extend(actions)
            events.append("click")

    monkeypatch.setattr(harvest, "click_batch", click_batch)

    result = harvest.main()
    reply = json.loads(capsys.readouterr().out)
    if harvest_x is None:
        assert result == 2
        assert reply["reason"] == "HARVEST_BUTTON_NOT_FOUND"
        assert clicks == []
        assert events == []
    else:
        assert result == 0
        assert len(clicks) == 1
        assert (clicks[0]["x"], clicks[0]["y"]) == pytest.approx((harvest_x + 44.5, 824))
        before_click = [("wait", 2)] if "--wait-for-radish" in radish_args else []
        assert events == [*before_click, "click", ("wait", settle_seconds), "check_level_up"]
        assert reply["settle_seconds"] == settle_seconds


def test_daily_task_resolves_same_dual_button_target(monkeypatch, capsys):
    import farm_daily_clicks as daily
    import farm_friend_sweep as friends
    from farm_daily_task_once import task_steps
    events = []
    target = {'frame': {}}
    monkeypatch.setattr(sys, 'argv', ['daily', '--platform', 'qq', '--execute'])
    monkeypatch.setattr(daily, 'farm_target', lambda *a: (None, target))
    monkeypatch.setattr(friends, 'read_interaction_target', lambda *a: [257, 820])
    monkeypatch.setattr(daily, 'return_home_point', lambda *a: [550, 840])
    monkeypatch.setattr(daily, 'click_batch', lambda *a: events.extend(a[-1]))
    level_checks = []
    monkeypatch.setattr(daily, 'dismiss_level_up', lambda *a: level_checks.append(len(events)))
    assert daily.run_daily('test', task_steps) == 0
    assert [events[2]['x'], events[2]['y']] == [257, 820]
    assert level_checks == [3]
    assert not any(e['x'] == 297 and e['y'] == 820 for e in events)
    events.clear()
    monkeypatch.setattr(friends, 'read_interaction_target', lambda *a: None)
    assert daily.run_daily('test', task_steps) == 2
    assert len(events) == 2  # No blind interaction or subsequent task claim.
