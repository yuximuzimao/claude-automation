"""Offline contracts: reject before fertilizer, and fixed clicks need no star image."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import farm_harvest_once as harvest
import farm_qq_round as round_script
import farm_radish_xp as radish
import farm_sweet_potato_reward as reward


@pytest.fixture
def record(tmp_path):
    # A completed batch, independent of the next planting plan/picker changes.
    j = {platform: {'planting': {'special': [], 'ordinary': None},
                    'daily': {'tasks': False, 'fertilizer_reward': False, 'share': False}}
         for platform in ('qq', 'wechat')}
    j['qq']['planting'] = {
        'special': [{'plot': 1, 'page': 1, 'slot': 4, 'seed_name': '四格测试种子', 'quantity': 1}],
        'ordinary': {'page': 6, 'slot': 3, 'page_items': 5, 'seed_name': '普通测试种子', 'quantity': 20}}
    path = tmp_path / 'planted.json'
    path.write_text(json.dumps(j))
    return path


def validate(path, **kwargs):
    return harvest.validate_planted_plan(path, 'qq',
        json.loads((ROOT/'data/ui-layout.json').read_text()),
        json.loads((ROOT/'data/ui-anchors.json').read_text()), **kwargs)


@pytest.mark.parametrize('change', [
    lambda j: j.pop('wechat'),
    lambda j: j['qq']['planting']['special'][0].pop('plot'),
    lambda j: j['qq']['planting']['special'][0].pop('seed_name'),
    lambda j: j['qq']['planting']['special'][0].update(seed_name=' '),
    lambda j: j['qq']['planting']['special'][0].update(quantity=2),
    lambda j: j['qq']['planting']['ordinary'].update(quantity=True),
    lambda j: j['qq']['planting']['ordinary'].update(quantity=19),
    lambda j: j['qq']['planting']['special'].append(copy.deepcopy(j['qq']['planting']['special'][0])),
    lambda j: j['qq']['planting']['special'][0].update(plot=13),
    lambda j: j['qq']['daily'].update(tasks=1),
    lambda j: j.update(unexpected=True),
])
def test_bad_record_stops_round_before_any_subprocess(record, change, monkeypatch, capsys):
    j=json.loads(record.read_text());change(j);record.write_text(json.dumps(j))
    monkeypatch.setattr(sys, 'argv', ['round', '--field-state', 'tail', '--harvest-plan', str(record), '--execute'])
    def forbidden(*a, **kw):
        pytest.fail('invalid record reached a window/side-effect process')
    monkeypatch.setattr(round_script, 'run_action', forbidden)
    assert round_script.main() == 2
    result=json.loads(capsys.readouterr().out)
    assert result['status']=='rejected_rewrite_required'
    assert result['completed_stages']==[]


@pytest.mark.parametrize('path', [None, ROOT/'data/operation-plan.json'])
def test_missing_or_next_plan_rejected(path):
    with pytest.raises(ValueError): validate(path)


def test_malformed_json_rejected(record):
    record.write_text('{')
    with pytest.raises(ValueError): validate(record)


def test_valid_record_offline_without_window(record, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['harvest', '--platform', 'qq', '--planted-plan', str(record), '--check-plan'])
    monkeypatch.setattr(harvest, 'farm_target', lambda *a: pytest.fail('offline check opened window'))
    assert harvest.main()==0
    assert json.loads(capsys.readouterr().out)['special_points']==[[338,535]]


def test_fixed_star_click_only_after_maturity_then_hand(record, monkeypatch, capsys):
    argv=['harvest','--platform','qq','--planted-plan',str(record),'--execute']
    monkeypatch.setattr(sys,'argv',argv)
    monkeypatch.setattr(harvest,'farm_target',lambda *a: pytest.fail('missing maturity accessed window'))
    assert harvest.main()==2
    argv.append('--mature-confirmed')
    monkeypatch.setattr(harvest,'farm_target',lambda *a:(None,{'frame':{}}))
    monkeypatch.setattr(harvest,'capture_region',lambda *a: pytest.fail('star image captured'))
    level_checks = []
    def dismiss(*args):
        level_checks.append(len(clicks))
        return len(clicks) == 2
    monkeypatch.setattr(harvest, 'dismiss_level_up', dismiss)
    monkeypatch.setattr(harvest,'hand_point',lambda *a:((297,825),.95))
    clicks=[]
    monkeypatch.setattr(harvest,'click_batch',lambda helper,mode,target,actions:clicks.extend(actions))
    monkeypatch.setattr(harvest,'sleep',lambda _:None)
    monkeypatch.setattr(harvest, "wait_for_level_up", lambda check: check())
    assert harvest.main()==0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["level_up_dismissals"] == 1
    assert level_checks == [1, 2]
    assert [(a['x'],a['y']) for a in clicks]==[(338,535),(297,825)]


@pytest.mark.parametrize("mode", ["harvest", "mixed", "reward_then_upgrade", "recovery", "recovery_then_upgrade", "recovery_occluded"])
def test_sweet_potato_reward_uses_planted_record_and_clicks_once(record, mode, monkeypatch, capsys):
    plan = json.loads(record.read_text())
    planting = plan["qq"]["planting"]
    import farm_sweet_potato_event as event
    monkeypatch.setattr(event, "active", lambda: True)
    if mode == "mixed":
        primary = planting["ordinary"]
        primary.update(quantity=12)
        planting["ordinary_after_exhaustion"] = [
            dict(primary, page=5, slot=2, seed_name="红薯种子", quantity=8),
        ]
    else:
        planting["special"] = []
        planting["ordinary"].update(seed_name="红薯种子", quantity=24)
    record.write_text(json.dumps(plan))
    argv = ["harvest", "--platform", "qq", "--planted-plan", str(record), "--execute"]
    recovery = mode.startswith("recovery")
    argv += ["--dismiss-sweet-potato-reward"] if recovery else ["--mature-confirmed"]
    monkeypatch.setattr(sys, "argv", argv)
    target = dict(window_id=17, pid=22, owner="QQ小程序", title="QQ经典农场", frame={})
    monkeypatch.setattr(harvest, "farm_target", lambda *_: (None, target))

    def probe(_):
        if mode == "recovery_occluded" and clicks:
            raise ValueError("window_occluded")
        return {**target, "state": "window_ready"}

    monkeypatch.setattr(reward, "probe_window", probe)

    def hand_point(*_):
        if recovery:
            pytest.fail("recovery looked for the harvest button")
        return (297, 825), .95

    frame = np.full((1111, 603), 40, dtype=np.float32)
    title = reward.load_gray(reward.ASSETS / "home/qq-reward-title.png")
    icon = reward.load_gray(reward.ASSETS / "harvest/qq-sweet-potato.png")
    frame[204:246, 170:430] = title
    frame[544:590, 268:333] = icon
    # Quantity text is outside the icon crop.
    frame[595:609, 302:340] = 255
    monkeypatch.setattr(harvest, "hand_point", hand_point)
    monkeypatch.setattr(harvest, "capture_region", lambda _, r: frame[r[1]:r[3], r[0]:r[2]])

    clicks = []

    def click_batch(helper, click_mode, target, actions):
        for action in actions:
            point = action["x"], action["y"]
            clicks.append(point)
            if point == reward.DISMISS_POINT:
                frame.fill(40)
                if mode in ("reward_then_upgrade", "recovery_then_upgrade"):
                    from farm_level_up import ASSETS
                    frame[343:398, 189:415] = reward.load_gray(ASSETS / "qq-title.png")
            if point == (300, 980):
                frame.fill(40)

    def poll(check):
        if check():
            return True
        return check()

    monkeypatch.setattr(harvest, "click_batch", click_batch)
    monkeypatch.setattr(harvest, "sleep", lambda _: None)
    monkeypatch.setattr(harvest, "wait_for_level_up", poll)
    assert harvest.main() == (2 if mode == "recovery_occluded" else 0)
    reply = json.loads(capsys.readouterr().out)
    level_clicks = [(300, 980)] if mode in ("reward_then_upgrade", "recovery_then_upgrade") else []
    expected = [(338, 535)] if mode == "mixed" else []
    if not recovery:
        expected.append((297, 825))
    assert clicks == [*expected, reward.DISMISS_POINT, *level_clicks]
    assert reply["sweet_potato_reward_click_sent"] is True
    assert reply["level_up_dismissals"] == len(level_clicks)
    if mode == "recovery_occluded":
        assert reply["status"] == "stopped" and reply["reason"] == "window_occluded"
        assert reply["sweet_potato_reward_dismissed"] is False
    else:
        assert reply["sweet_potato_reward_dismissed"] is True
        if recovery:
            assert reply["status"] == "sweet_potato_reward_dismissed"


@pytest.mark.parametrize("state, reason, count", [
    ("no_reward", None, 0),
    ("other_reward", "REWARD_NOT_RECOGNIZED", 0),
    ("occupied", "POINT_NOT_BLANK", 0),
    ("still_visible", "DISMISS_NOT_CONFIRMED", 1),
])
def test_sweet_potato_reward_guard(state, reason, count):
    frame = np.full((1111, 603), 40, dtype=np.float32)
    if state != "no_reward":
        frame[204:246, 170:430] = reward.load_gray(reward.ASSETS / "home/qq-reward-title.png")
    if state in ("occupied", "still_visible"):
        frame[544:590, 268:333] = reward.load_gray(reward.ASSETS / "harvest/qq-sweet-potato.png")
    if state == "occupied":
        frame[850, 300] = 255
    capture = lambda r: frame[r[1]:r[3], r[0]:r[2]]
    clicks = []
    click = lambda *args: clicks.append(args)
    if reason:
        with pytest.raises(ValueError, match=reason):
            reward.dismiss_sweet_potato_reward(capture, click, {})
    else:
        assert not reward.dismiss_sweet_potato_reward(capture, click, {})
    assert len(clicks) == count


@pytest.mark.parametrize("upgrade_first", [False, True])
def test_second_overlay_gets_full_wait_after_first_closes(monkeypatch, upgrade_first):
    elapsed = 0.0
    clicks = []
    receipt = {"level_up_dismissals": 0, **reward.reward_fields({})}
    first, second = ("upgrade", "reward") if upgrade_first else ("reward", "upgrade")

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    def dismiss(kind):
        which = len(clicks)
        if which == 0 and (kind != first or elapsed < 5):
            return False
        if which == 1 and (kind != second or elapsed < 10.65):
            return False
        if which >= 2:
            return False
        clicks.append((kind, elapsed))
        advance(.65)
        return True

    def check_reward(capture, click, fields):
        if not dismiss("reward"):
            return False
        fields.update(sweet_potato_reward_click_sent=True, sweet_potato_reward_dismissed=True)
        return True

    monkeypatch.setattr(harvest, "monotonic", lambda: elapsed)
    monkeypatch.setattr(harvest, "sleep", advance)
    monkeypatch.setattr(reward, "dismiss_sweet_potato_reward", check_reward)
    monkeypatch.setattr(reward, "dismiss_level_up", lambda *_: dismiss("upgrade"))
    reward.observe_harvest(None, None, None, harvest.wait_for_level_up, receipt)
    assert clicks == [(first, 5), (second, pytest.approx(10.65))]
    assert receipt["sweet_potato_reward_dismissed"] and receipt["level_up_dismissals"] == 1


@pytest.mark.parametrize("when,change,reason", [
    ("before", "other_window", "IDENTITY_CHANGED"),
    ("after", "moved", "CHANGED_DURING_CAPTURE"),
    ("after", "focus_lost", "farm_not_frontmost"),
])
def test_event_capture_rejects_foreign_or_obscured_pixels(monkeypatch, when, change, reason):
    target = dict(window_id=2, pid=3, owner="QQ小程序", title="QQ经典农场", frame={"x": 10})
    captured = []
    def probe(_):
        state = {**target, "state": "window_ready"}
        if when == "before" or captured:
            if change == "focus_lost":
                raise ValueError("farm_not_frontmost")
            if change == "other_window":
                state["window_id"] = 7
            else:
                state["frame"] = {"x": 50}
        return state
    monkeypatch.setattr(reward, "probe_window", probe)
    with pytest.raises(ValueError, match=reason):
        reward.checked_region(target, captured.append, reward.TITLE_REGION)
    assert captured == ([reward.TITLE_REGION] if when == "after" else [])


@pytest.mark.parametrize("overlay_at, expected_checks", [
    (2.0, [0, .5, 1, 1.5, 2]),
    (None, [0, .5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]),
])
def test_post_harvest_wait_handles_late_upgrade(overlay_at, expected_checks, monkeypatch):
    elapsed = 0
    checks = []

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    def check():
        checks.append(elapsed)
        return elapsed == overlay_at

    monkeypatch.setattr(harvest, "monotonic", lambda: elapsed)
    monkeypatch.setattr(harvest, "sleep", advance)
    assert harvest.wait_for_level_up(check) is (overlay_at is not None)
    assert checks == expected_checks


def home_action_result():
    return SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
        'mode': 'live', 'state': 'home', 'ready_for_input': True, 'visual_ready': True,
    }))


@pytest.mark.parametrize("field_state", ["tail", "mature", "empty"])
@pytest.mark.parametrize("guard_reply", [
    {"mode": "live", "state": "update_announcement", "ready_for_input": False},
    {"mode": "offline", "state": "home", "ready_for_input": True, "visual_ready": True},
    {"mode": "live", "state": "home", "ready_for_input": 1, "visual_ready": True},
    None,
])
def test_round_fails_closed_before_any_field_input(record, monkeypatch, capsys, field_state, guard_reply):
    monkeypatch.setattr(sys, 'argv', ['round', '--field-state', field_state,
                                    '--harvest-plan', str(record), '--execute'])
    calls = []
    def run(command, **kw):
        calls.append(command[2:])
        assert Path(command[1]).name == 'farm_home_check.py'
        return SimpleNamespace(returncode=0, stdout=json.dumps(guard_reply), stderr='')
    monkeypatch.setattr(round_script, 'run_action', run)
    assert round_script.main() == 2
    assert calls == [['--live', '--pre-action']]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['failed_stage'] == 'farm_home_check.py'
    assert receipt['completed_stages'] == []


def test_failed_fertilizer_never_reaches_fixed_harvest(record, monkeypatch):
    monkeypatch.setattr(sys,'argv',['round','--field-state','tail','--harvest-plan',str(record),'--execute'])
    calls=[]
    def fail(command, **kw):
        calls.append(command)
        if 'farm_home_check.py' in command[1]:
            return home_action_result()
        return SimpleNamespace(returncode=2,stdout='stopped',stderr='')
    monkeypatch.setattr(round_script,'run_action',fail)
    assert round_script.main()==2
    assert [Path(command[1]).name for command in calls] == ['farm_home_check.py', 'farm_fertilize_once.py']


def test_successful_tail_waits_then_harvests(record,monkeypatch,capsys):
    monkeypatch.setattr(sys,'argv',['round','--field-state','tail','--harvest-plan',str(record),'--execute'])
    events=[]
    def success(command, **kw):
        events.append(Path(command[1]).name)
        if 'farm_home_check.py' in command[1]:
            return home_action_result()
        if 'farm_harvest_once.py' in command[1]:
            assert '--mature-confirmed' in command
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                'level_up_dismissals': 1, 'sweet_potato_reward_dismissed': True,
            }), stderr='')
        if 'farm_plant_once.py' in command[1]:
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                'status': 'planting_clicks_sent_unverified',
                'seed_selections': [{'plot': 24, 'page': 3, 'slot': 2, 'actions_sent': True}],
            }), stderr='')
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            'status': 'fertilizer_click_sent', 'level_up_dismissals': 1,
        }), stderr='')
    monkeypatch.setattr(round_script,'run_action',success)
    monkeypatch.setattr(round_script,'sleep',lambda seconds:events.append(seconds))
    assert round_script.main()==0
    assert events==['farm_home_check.py','farm_fertilize_once.py',2.2,'farm_harvest_once.py','farm_plant_once.py']
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['seed_selections'][0]['slot']==2
    assert receipt['harvest_level_up_dismissals'] == 1
    assert receipt['sweet_potato_reward_dismissed'] is True
    assert receipt['level_up_dismissals'] == 2


@pytest.mark.parametrize("dismissed,upgrades", [(True, 1), (False, 0)])
def test_round_preserves_failed_harvest_receipt(record, monkeypatch, capsys, dismissed, upgrades):
    monkeypatch.setattr(sys, "argv", ["round", "--field-state", "mature", "--harvest-plan", str(record), "--execute"])
    child = {"status": "stopped", "reason": "window_occluded", "ordinary_click_sent": True,
             "sweet_potato_reward_click_sent": True, "sweet_potato_reward_dismissed": dismissed,
             "level_up_dismissals": upgrades}
    def run(command, **kwargs):
        if Path(command[1]).name == "farm_home_check.py":
            return home_action_result()
        assert Path(command[1]).name == "farm_harvest_once.py"
        return SimpleNamespace(returncode=2, stdout=json.dumps(child), stderr="")
    monkeypatch.setattr(round_script, "run_action", run)
    assert round_script.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["failed_stage"] == "farm_harvest_once.py" and result["completed_stages"] == []
    assert result["level_up_dismissals"] == result["harvest_level_up_dismissals"] == upgrades
    assert result["sweet_potato_reward_click_sent"] is True
    assert result["sweet_potato_reward_dismissed"] == dismissed
    assert json.loads(result["detail"]) == child


def test_write_time_check_rejects_incomplete_full_field(record, monkeypatch, capsys):
    j=json.loads(record.read_text())
    j['qq']['planting']['ordinary']['quantity']=19
    record.write_text(json.dumps(j))
    monkeypatch.setattr(sys,'argv',['harvest','--platform','qq','--planted-plan',str(record),'--check-plan'])
    monkeypatch.setattr(harvest,'farm_target',lambda *a:pytest.fail('write-time validation accessed window'))
    assert harvest.main()==2
    assert json.loads(capsys.readouterr().out)['status']=='rejected_rewrite_required'


@pytest.mark.parametrize("ready_after", [2, 4, None])
def test_radish_harvest_poll_starts_after_dismissal_and_is_bounded(ready_after, monkeypatch):
    elapsed = 0
    checks = []

    def advance(seconds):
        nonlocal elapsed
        assert seconds == 2
        elapsed += seconds

    def locate():
        assert checks[-1] == elapsed
        if ready_after is not None and elapsed >= ready_after:
            return (297, 820), .95
        raise harvest.HarvestButtonNotFound

    monkeypatch.setattr(harvest, "monotonic", lambda: elapsed)
    monkeypatch.setattr(harvest, "sleep", advance)
    args = (locate, lambda: checks.append(elapsed))
    if ready_after is None:
        with pytest.raises(ValueError, match="RADISH_NATURAL_HARVEST_TIMEOUT"):
            harvest.wait_for_radish_hand(*args)
        assert elapsed == 60
    else:
        assert harvest.wait_for_radish_hand(*args) == ((297, 820), .95)
        assert elapsed == ready_after
    assert checks == list(range(2, elapsed + 1, 2))


@pytest.mark.parametrize(("kind", "reason", "recover"), [
    ("ordinary", "ORDINARY_FERTILIZER_NOT_FOUND", False),
    ("ordinary", "radish_toolbar_dismissed", True),
    ("organic", "radish_toolbar_dismissed", True),
    ("organic", "WRONG_FRONTMOST_APP", False),
])
def test_radish_only_falls_back_for_confirmed_shifted_toolbar(kind, reason, recover, tmp_path, monkeypatch, capsys):
    progress = tmp_path / "progress.json"
    monkeypatch.setattr(sys, "argv", ["radish", "--rounds", "1", "--execute", "--progress-file", str(progress)])
    monkeypatch.setattr(radish, "sleep", lambda _: None)
    calls = []

    def run(command, **kwargs):
        script = Path(command[1]).name
        calls.append(command[1:])
        if script == "farm_plant_once.py":
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                "status": "planting_clicks_sent_unverified",
                "seed_selections": [{"seed_name": "白萝卜种子", "actions_sent": True}],
            }))
        if script == "farm_fertilize_once.py":
            active_kind = command[command.index("--kind") + 1]
            assert "--radish" in command
            if active_kind == kind:
                if not recover:
                    return SimpleNamespace(returncode=2, stdout=json.dumps({
                        "status": "stopped", "reason": reason, "level_up_dismissals": 1,
                    }), stderr="")
                return SimpleNamespace(returncode=0, stdout=json.dumps({
                    "status": reason, "kind": active_kind, "level_up_dismissals": 1,
                }), stderr="")
            return SimpleNamespace(returncode=0, stdout=json.dumps({"status": "fertilizer_click_sent", "kind": active_kind}), stderr="")
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            "status": "harvest_click_sent_unverified", "level_up_dismissals": 0,
        }), stderr="")

    monkeypatch.setattr(radish.subprocess, "run", run)
    assert radish.main() == (0 if recover else 2)
    assert json.loads(capsys.readouterr().out)["level_up_dismissals"] == 1
    if recover:
        assert calls[-1][0].endswith("farm_harvest_once.py")
        assert "--wait-for-radish" in calls[-1]
        assert json.loads(progress.read_text())["completed_rounds"] == 1
        assert len(calls) == (3 if kind == "ordinary" else 4)
    else:
        assert all(not call[0].endswith("farm_harvest_once.py") for call in calls)
        assert not progress.exists()
