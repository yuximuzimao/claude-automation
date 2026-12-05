from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from farm_qq_round import workflow
from farm_radish_restock import DEFAULT_PURCHASES
from farm_radish_xp import DEFAULT_ROUNDS, RADISH_BATCH, radish_plan


import json
import pytest


@pytest.fixture
def sample_catalog(tmp_path):
    seeds=[]
    for i in range(33):
        name = "森野白桃种子" if i == 27 else "白萝卜种子" if i == 32 else f"seed-{i}"
        seeds.append({"name": name, "observations": {"qq": {
            "quantity_latest_known": 120,
            "latest_warehouse_position": {"page": i//5+1, "slot": i%5+1},
        }}})
    path=tmp_path/'catalog.json'
    path.write_text(json.dumps({"seeds":seeds}))
    return path


@pytest.fixture
def sample_plan(tmp_path):
    empty={"planting":{"special":[],"ordinary":None},"daily":{"tasks":False,"fertilizer_reward":False,"share":False}}
    plan={"qq":{"planting":{
        "special":[{"plot":1,"page":1,"slot":4,"seed_name":"泡泡棉花糖种子"}],
        "ordinary":{"page":6,"slot":3,"seed_name":"孔雀草种子","quantity":12},
        "ordinary_after_exhaustion":[{"page":6,"slot":3,"page_items":5,"seed_name":"欧石楠种子","quantity":8}],
    },"daily":empty["daily"]},"wechat":empty}
    path=tmp_path/'plan.json';path.write_text(json.dumps(plan));return path


def test_radish_default_is_five_full_fields():
    assert DEFAULT_ROUNDS == 5
    assert DEFAULT_ROUNDS * RADISH_BATCH == 120


@pytest.mark.parametrize("page_prefix_x", [297, 292])
def test_qq_picker_controls_stay_aligned_when_page_count_widens(page_prefix_x):
    import numpy as np
    from farm_plant_once import TEMPLATES, load_gray, picker_anchor, seed_slot_offset, shifted

    anchors = json.loads((ROOT / "data/ui-anchors.json").read_text())
    picker = anchors["fixed_points"]["scenes"]["planting-switch"]["platforms"]["qq"]
    width, height = picker["canvas_size"]
    image = np.zeros((height, width), dtype=np.float32)
    prefix = load_gray(TEMPLATES / "qq-page-prefix.png")
    prefix_height, prefix_width = prefix.shape
    page_prefix_y = 747
    image[page_prefix_y:page_prefix_y + prefix_height, page_prefix_x:page_prefix_x + prefix_width] = prefix

    anchor = picker_anchor(image, prefix, picker)

    assert shifted(anchor, picker["previous_page_offset"]) == (33, 686)
    assert shifted(anchor, picker["next_page_offset"]) == (570, 686)
    assert shifted(anchor, seed_slot_offset(picker, 1, 1)) == (302, 686)
    assert [shifted(anchor, seed_slot_offset(picker, slot)) for slot in range(1, 6)] == [
        (109, 686), (206, 686), (302, 686), (400, 686), (498, 686)
    ]


def test_monthly_restock_is_thirty_seven_max_purchases():
    assert DEFAULT_PURCHASES == 37
    assert DEFAULT_PURCHASES * 99 == 3663
    assert DEFAULT_PURCHASES * 99 >= 30 * DEFAULT_ROUNDS * RADISH_BATCH


def test_radish_plan_is_qq_ordinary_page7_slot3_only(sample_catalog):
    plan = radish_plan(sample_catalog)
    assert plan["qq"]["planting"] == {
        "special": [],
        "ordinary": {"page": 7, "slot": 3, "page_items": 3,
                     "seed_name": "白萝卜种子", "quantity": 24},
    }
    assert plan["wechat"]["planting"] == {"special": [], "ordinary": None}


def test_qq_round_uses_original_daily_task_then_friend_sweep():
    steps = workflow(5, ROOT / "data/operation-plan.json")
    scripts = [Path(step[1]).name for step in steps if not isinstance(step, tuple)]
    assert scripts == [
        "farm_fertilize_once.py",
        "farm_harvest_once.py",
        "farm_radish_xp.py",
        "farm_plant_once.py",
        "farm_daily_task_once.py",
        "farm_friend_sweep.py",
        "farm_daily_fertilizer_reward.py",
    ]


import json
from types import SimpleNamespace
import numpy as np
import pytest
import farm_radish_restock as restock
import farm_fertilize_once as fertilizer


@pytest.mark.parametrize('hit_at', [1, 4, 10, None])
def test_restock_purchase_requires_local_match(monkeypatch, capsys, hit_at):
    events = []
    scans = []
    monkeypatch.setattr(sys, 'argv', ['restock', '--execute', '--purchases', '1'])
    monkeypatch.setattr(restock, 'farm_target', lambda *a: (None, {
        'window_id': 1, 'pid': 2, 'owner': 'QQ小程序', 'title': 'QQ经典农场', 'frame': {},
    }))
    monkeypatch.setattr(restock, 'click_batch', lambda *a: events.append(('click', len(a[3]))))
    def drag(*a, **kw):
        events.append(('drag',))
        return SimpleNamespace(returncode=0, stdout='{"status":"drag_sent_unverified"}')
    monkeypatch.setattr(restock.subprocess, 'run', drag)
    monkeypatch.setattr(restock, 'capture_region', lambda frame, roi: scans.append(roi))
    monkeypatch.setattr(restock, 'template_center', lambda *a: (100, 360) if len(scans) == hit_at else None)
    original_seek = restock.seek_radish
    monkeypatch.setattr(restock, 'seek_radish', lambda scroll, match: original_seek(scroll, match, lambda seconds: events.append(('wait', seconds))))
    assert restock.main() == (0 if hit_at else 2)
    assert scans == [restock.RADISH_ROI] * (hit_at or 10)
    assert events.count(('wait', 1.5)) == (hit_at or 10)
    assert events.count(('click', 3)) == (1 if hit_at else 0)
    if hit_at:
        assert events.index(('click', 3)) > max(i for i,e in enumerate(events) if e == ('drag',))
    else:
        assert events.count(('click', 1)) == 1  # Only opening shop, never buying.
        assert 'AGENT_REQUIRED' in capsys.readouterr().out


def test_seek_does_not_retry_input_or_capture_error():
    for failing_stage in ['scroll', 'capture']:
        calls = []
        def scroll():
            calls.append('scroll')
            if failing_stage == 'scroll':
                raise RuntimeError('input failed')
        def match():
            raise RuntimeError('capture failed')
        with pytest.raises(RuntimeError):
            restock.seek_radish(scroll, match, lambda _: None)
        assert calls == ['scroll']


def test_real_radish_template_matches_only_when_inside_roi():
    from anchor_locator import load_gray
    template = load_gray(restock.RADISH_TEMPLATE)
    frame = np.full((1111, 603), 220, dtype=np.float32)
    height, width = template.shape
    frame[327:327+height, 200:200+width] = template  # Neighbouring card must not unlock.
    x0,y0,x1,y1 = restock.RADISH_ROI
    assert restock.template_center(frame[y0:y1,x0:x1], template, (x0,y0), .90) is None
    frame[327:327+height, 68:68+width] = template
    assert restock.template_center(frame[y0:y1,x0:x1], template, (x0,y0), .90) is not None


@pytest.mark.parametrize('requested,reported,returncode,ok', [(1,1,0,True),(3,3,0,True),(3,1,0,False),(3,1,2,False)])
def test_click_batch_counts_and_partial_failure(monkeypatch, requested, reported, returncode, ok):
    monkeypatch.setattr(fertilizer.subprocess, 'run', lambda *a,**k: SimpleNamespace(
        returncode=returncode, stdout=json.dumps({'status':'clicks_sent_unverified','click_count':reported,'code':'PARTIAL'})))
    call = lambda: fertilizer.click_batch('helper','--execute',{'owner':'QQ小程序'},[{}]*requested)
    if ok:
        call()
    else:
        with pytest.raises(fertilizer.FertilizerStop):
            call()


@pytest.mark.parametrize('count,positions', [(1,[3]),(2,[2.5,3.5]),(3,[2,3,4]),(4,[1.5,2.5,3.5,4.5]),(5,[1,2,3,4,5])])
def test_centered_picker_positions(count, positions):
    from farm_plant_once import seed_slot_offset
    picker={'seed_slot_offsets':[[100*i,50] for i in range(1,6)]}
    assert [seed_slot_offset(picker,i,count) for i in range(1,count+1)] == [(100*p,50) for p in positions]


def radish_planting_reply():
    return json.dumps({
        "status": "planting_clicks_sent_unverified",
        "seed_selections": [{"seed_name": "白萝卜种子", "actions_sent": True,
                             "page": 2, "slot": 4, "page_items": 5}],
    })


def test_radish_uses_both_fertilizers_before_harvest(monkeypatch, sample_catalog, capsys):
    import farm_radish_xp as xp
    calls=[]
    original_plan=xp.radish_plan
    monkeypatch.setattr(xp,'radish_plan',lambda **kw:original_plan(sample_catalog, **kw))
    monkeypatch.setattr(sys,'argv',['xp','--rounds','1','--execute'])
    def step(*args):
        calls.append(args)
        if args[0]=='farm_plant_once.py':
            return radish_planting_reply()
        if args[0]=='farm_fertilize_once.py':
            return json.dumps({'status':'fertilizer_click_sent','kind':args[4],
                               'level_up_dismissals':1})
        if args[0]=='farm_harvest_once.py':
            return json.dumps({'status':'harvest_click_sent_unverified','level_up_dismissals':0})
    monkeypatch.setattr(xp,'run_script',step)
    monkeypatch.setattr(xp,'sleep',lambda _:None)
    assert xp.main()==0
    assert json.loads(capsys.readouterr().out)['level_up_dismissals'] == 2
    assert [c[0] for c in calls]==['farm_plant_once.py','farm_fertilize_once.py','farm_fertilize_once.py','farm_harvest_once.py']
    assert calls[2][3:5]==('--kind','organic')
    assert '--radish' in calls[-1]


def test_same_day_mature_skips_fertilizer_and_daily():
    steps=workflow(0,ROOT/'data/operation-plan.json',field_state='mature',tasks=False,friends=False,reward=False)
    assert [Path(s[1]).name for s in steps]==['farm_harvest_once.py','farm_plant_once.py']


def test_empty_field_daily_round_does_not_harvest_or_fertilize_initially():
    steps=workflow(5,ROOT/'data/operation-plan.json',field_state='empty')
    assert Path(steps[0][1]).name=='farm_radish_xp.py'


def test_radish_position_compacts_after_peach_exhaustion(tmp_path, sample_catalog):
    import farm_radish_xp as xp
    data=json.loads(sample_catalog.read_text())
    for seed in data['seeds']:
        if seed['name']=='森野白桃种子':seed['observations']['qq']['quantity_latest_known']=0
    path=tmp_path/'catalog.json';path.write_text(json.dumps(data))
    assert xp.radish_plan(path)['qq']['planting']['ordinary']=={
        'page':7,'slot':2,'page_items':2,'seed_name':'白萝卜种子','quantity':24}


def test_exhaustion_plan_contains_complete_sequence(sample_plan):
    from farm_plant_once import read_plan, plan_page_sizes
    policy=json.loads((ROOT/'data/ui-layout.json').read_text())['plot_policy']
    steps,_=read_plan(sample_plan,'qq',policy)
    assert [s[:3] for s in steps]==[(1,1,4),(24,6,3),(23,6,3)]
    assert plan_page_sizes(sample_plan,'qq')==[5,5,5]


def test_check_plan_needs_no_window_or_agent_entry(monkeypatch,capsys,sample_plan):
    import farm_plant_once as planting
    monkeypatch.setattr(sys,'argv',['plant','--platform','qq','--plan',str(sample_plan),'--check-plan'])
    monkeypatch.setattr(planting.subprocess,'run',lambda *a,**k: pytest.fail('must not open or inspect windows'))
    assert planting.main()==0
    result=json.loads(capsys.readouterr().out)
    assert result['steps']==[[1,1,4],[24,6,3],[23,6,3]]


def test_three_ordinary_selections_descend_without_counting_special():
    from farm_plant_once import planting_steps
    policy=json.loads((ROOT/'data/ui-layout.json').read_text())['plot_policy']
    assert [s[0] for s in planting_steps([(1,1,4)],(6,3),policy,[(6,3),(6,3)])]==[1,24,23,22]
    assert [s[0] for s in planting_steps([], (6,3),policy,[(6,3),(6,3)])]==[24,23,22]
    assert [s[0] for s in planting_steps([], (7,2),policy)]==[1]


def test_descending_entry_rejects_forbidden_or_covered_plot():
    from farm_plant_once import planting_steps
    policy=json.loads((ROOT/'data/ui-layout.json').read_text())['plot_policy']
    with pytest.raises(ValueError,match='INVALID_ORDINARY_ENTRY_21'):
        planting_steps([(1,1,4)],(6,3),policy,[(6,3)]*3)
    with pytest.raises(ValueError,match='INVALID_ORDINARY_ENTRY_24'):
        planting_steps([(23,1,4)],(6,3),policy)


@pytest.mark.parametrize('quantities',[(20,8),(12,7),(None,8)])
def test_exhaustion_rejects_invalid_capacity(sample_plan,quantities):
    from farm_plant_once import read_plan
    data=json.loads(sample_plan.read_text());p=data['qq']['planting']
    p['ordinary']['quantity'],p['ordinary_after_exhaustion'][0]['quantity']=quantities
    sample_plan.write_text(json.dumps(data))
    policy=json.loads((ROOT/'data/ui-layout.json').read_text())['plot_policy']
    with pytest.raises(ValueError): read_plan(sample_plan,'qq',policy)


def test_ordinary_sequence_waits_and_stops_without_retry(monkeypatch):
    import farm_plant_once as p
    clicks=[];waits=[]
    monkeypatch.setattr(p,'picker_anchor',lambda *a:(0,0))
    monkeypatch.setattr(p,'checkbox_state',lambda *a:'on')
    monkeypatch.setattr(p,'match',lambda *a:((0,0),0))
    monkeypatch.setattr(p,'sleep',lambda seconds:waits.append(seconds))
    picker={'checkbox_offset':(0,0),'next_page_offset':(8,8),'seed_slot_offsets':[(i,100) for i in range(5)]}
    args=([(24,1,1,None),(23,1,1,None),(22,1,1,None)],{i:(i,0) for i in (24,23,22)},picker,
          {'prompt_search_rect':[]},{},{'page-prefix':None,'enable-prompt':None})
    p.plant(lambda point,delay:clicks.append(point),lambda:None,*args)
    assert clicks==[(24,0),(0,100),(23,0),(0,100),(22,0),(0,100)]
    assert waits==[2.8]*3
    clicks.clear()
    def fail_on_second(point,delay):
        clicks.append(point)
        if point==(23,0): raise ValueError('input failed')
    with pytest.raises(ValueError,match='input failed'):
        p.plant(fail_on_second,lambda:None,*args)
    assert clicks==[(24,0),(0,100),(23,0)]


@pytest.mark.parametrize('scenario', [
    'shifted', 'not_exhausted', 'unknown_first', 'gold_planned_as_ordinary',
    'applied_single', 'applied_mixed',
])
def test_qq_planting_uses_fresh_warehouse_before_each_seed(tmp_path, monkeypatch, capsys, scenario):
    import farm_plant_once as planting
    import farm_home_check

    plan = tmp_path/'plan.json'
    first, second = '孔雀草种子', '欧石楠种子'
    empty = {'planting': {'special': [], 'ordinary': None},
             'daily': {'tasks': False, 'fertilizer_reward': False, 'share': False}}
    ordinary = {'page': 1, 'slot': 1, 'seed_name': first, 'quantity': 2}
    followups = [{'page': 1, 'slot': 1, 'seed_name': second, 'quantity': 22}]
    if scenario == 'applied_single':
        ordinary['quantity'] = 24
        followups.clear()
    plan.write_text(json.dumps({'qq': {**empty, 'planting': {'special': [],
        'ordinary': ordinary, 'ordinary_after_exhaustion': followups,
    }}, 'wechat': empty}))
    argv = ['plant', '--platform', 'qq', '--plan', str(plan), '--execute']
    manifest = tmp_path / 'manifest.json'
    if scenario.startswith('applied_'):
        argv.extend(['--applied-inventory', str(manifest)])
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.setattr(planting.tempfile, 'mkdtemp', lambda **kwargs: str(tmp_path))
    window = {'owner': 'QQ小程序', 'title': 'QQ经典农场', 'window_id': 2, 'pid': 3,
              'x': 40, 'y': 50, 'width': 603, 'height': 1111}
    monkeypatch.setattr(planting.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        stdout=json.dumps({'platform': 'qq', 'windows': [window]})))
    monkeypatch.setattr(planting, 'capture_window', lambda *a: SimpleNamespace(
        gray=np.zeros((1111, 603), dtype=np.uint8)))
    monkeypatch.setattr(planting, 'picker_anchor', lambda *a: (0, 0))
    monkeypatch.setattr(planting, 'checkbox_state', lambda *a: 'on')
    monkeypatch.setattr(planting, 'match', lambda *a: ((0, 0), 0))
    events = []
    monkeypatch.setattr(planting, 'click_batch', lambda *a: events.append('click'))
    monkeypatch.setattr(planting, 'sleep', lambda *a: events.append('settled'))
    monkeypatch.setattr(planting, 'seed_slot_offset',
                        lambda picker, slot, size: events.append(('select', slot, size)) or (1, 1))
    initial = [{'name': first, 'page': 2, 'slot': 1, 'page_items': 2},
               {'name': second, 'page': 2, 'slot': 2, 'page_items': 2}]
    if scenario == 'gold_planned_as_ordinary':
        initial[0].update(plots=4, card_grade='gold')
    after = [{'name': second, 'page': 2, 'slot': 1, 'page_items': 1}]

    def scan(folder):
        events.append(folder.name)
        if scenario == 'unknown_first':
            return {'status': 'warehouse_order_needs_review', 'entries': [
                {'name': None, 'page': 2, 'slot': 1}, initial[1],
            ]}
        return {'status': 'warehouse_order_confirmed',
                'entries': initial if folder.name == 'stage-01' or scenario == 'not_exhausted' else after}

    def reuse(path, _target, _entries):
        assert path == manifest
        events.append('applied')
        return {'status': 'warehouse_order_confirmed', 'entries': initial}

    monkeypatch.setattr(farm_home_check, 'live_check', lambda *a: {'ready_for_input': True})
    monkeypatch.setattr(planting, 'read_applied_order', reuse)
    monkeypatch.setattr(planting, 'read_qq_warehouse_order', scan)
    assert planting.main() == (0 if scenario in ('shifted', 'applied_single', 'applied_mixed') else 2)
    report = json.loads(capsys.readouterr().out)
    if scenario == 'gold_planned_as_ordinary':
        assert report['reason'] == f'QQ_SEED_FOOTPRINT_MISMATCH: {first}'
        assert events == ['stage-01']
        return
    if scenario == 'unknown_first':
        assert report['reason'] == 'QQ_WAREHOUSE_ORDER_NEEDS_REVIEW: 2:1'
        assert events == ['stage-01']
        return
    first_source = 'applied' if scenario.startswith('applied_') else 'stage-01'
    assert events[:6] == [first_source, 'click', 'click', ('select', 1, 2), 'click', 'settled']
    if scenario == 'applied_single':
        assert len(events) == 6
        assert report['seed_selections'][0]['warehouse_manifest'] == str(manifest.resolve())
        return
    assert events[6] == 'stage-02'
    assert report['seed_selections'][0]['actions_sent'] is True
    if scenario == 'not_exhausted':
        assert 'QQ_PREVIOUS_SEED_NOT_EXHAUSTED' in report['reason']
        assert len(events) == 7
        assert report['seed_selections'][1]['actions_sent'] is False
    else:
        assert events[7:] == ['click', 'click', ('select', 1, 1), 'click', 'settled']
        assert report['steps'] == [[24, 2, 1], [23, 2, 1]]
        assert report['seed_selections'][1]['page_items'] == 1


@pytest.fixture(autouse=True)
def isolated_radish_progress(tmp_path, monkeypatch):
    import farm_radish_xp as xp
    monkeypatch.setattr(xp, 'PROGRESS_PATH', tmp_path/'radish-progress.json')


def test_radish_persists_only_successful_harvests(monkeypatch, sample_catalog, capsys):
    import farm_radish_xp as xp
    original=xp.radish_plan
    monkeypatch.setattr(xp,'radish_plan',lambda **kw:original(sample_catalog, **kw))
    monkeypatch.setattr(sys,'argv',['xp','--rounds','5','--execute'])
    monkeypatch.setattr(xp,'sleep',lambda _:None)
    harvested=[]
    planting_calls=[]
    def step(script,*args):
        if script=='farm_plant_once.py':
            planting_calls.append(args)
            entry = json.loads(Path(args[3]).read_text())['qq']['planting']['ordinary']
            expected = (2, 4, 5) if len(planting_calls) > 1 else (7, 3, 3)
            assert tuple(entry[key] for key in ('page', 'slot', 'page_items')) == expected
            return radish_planting_reply()
        if script=='farm_fertilize_once.py':
            return json.dumps({'status':'fertilizer_click_sent','kind':args[3]})
        if script=='farm_harvest_once.py':
            if len(harvested)==2:raise RuntimeError('third harvest uncertain')
            harvested.append(True)
            return json.dumps({'status':'harvest_click_sent_unverified','level_up_dismissals':0})
    monkeypatch.setattr(xp,'run_script',step)
    assert xp.main()==2
    assert json.loads(xp.PROGRESS_PATH.read_text())['completed_rounds']==2
    result=json.loads(capsys.readouterr().out)
    assert result['completed_rounds']==[1,2] and result['failed_stage']=='harvest'
    assert ['--reuse-radish-position' in call for call in planting_calls] == [False, True, True]
    calls=[]
    def resume(script,*args):
        calls.append(script)
        if script=='farm_plant_once.py':
            return radish_planting_reply()
        if script=='farm_fertilize_once.py':
            return json.dumps({'status':'fertilizer_click_sent','kind':args[3]})
        if script=='farm_harvest_once.py':
            return json.dumps({'status':'harvest_click_sent_unverified','level_up_dismissals':1})
    monkeypatch.setattr(xp,'run_script',resume)
    assert xp.main()==0
    result=json.loads(capsys.readouterr().out)
    assert result['level_up_dismissals']==3
    assert calls.count('farm_harvest_once.py')==3
    assert json.loads(xp.PROGRESS_PATH.read_text())['completed_rounds']==5


def test_radish_bad_counter_stops_before_actions(monkeypatch,sample_catalog):
    import farm_radish_xp as xp
    from datetime import datetime
    from zoneinfo import ZoneInfo
    xp.PROGRESS_PATH.write_text(json.dumps({'date':datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat(),'completed_rounds':99}))
    monkeypatch.setattr(sys,'argv',['xp','--rounds','5','--execute'])
    monkeypatch.setattr(xp,'run_script',lambda *a:pytest.fail('must not click'))
    assert xp.main()==2


def test_hamster_purchase_marks_inventory_and_blocks_repeat(tmp_path, monkeypatch, capsys):
    import farm_hamster_once as hamster
    original=hamster.ROOT
    (tmp_path/'data').mkdir()
    for name in ['ui-layout.json','ui-anchors.json']:
        (tmp_path/'data'/name).write_bytes((original/'data'/name).read_bytes())
    monkeypatch.setattr(hamster,'ROOT',tmp_path)
    monkeypatch.setattr(sys,'argv',['hamster','--platform','qq','--execute'])
    monkeypatch.setattr(hamster,'farm_target',lambda *a:(None,{}))
    monkeypatch.setattr(hamster,'capture_window',lambda *a:None)
    monkeypatch.setattr(hamster,'detect_hamster',lambda *a:True)
    monkeypatch.setattr(hamster,'require_screen',lambda *a:None)
    calls=[]
    def click(*args,**kwargs):
        calls.append(1)
        if len(calls)==2:assert (tmp_path/'data/hamster-inventory-pending.json').exists()
    monkeypatch.setattr(hamster,'click_batch',click)
    assert hamster.main()==0
    result=json.loads(capsys.readouterr().out)
    assert result['inventory_refresh_required'] is True
    assert hamster.main()==2
    assert len(calls)==3
    assert 'HAMSTER_INVENTORY_REFRESH_PENDING' in capsys.readouterr().out


@pytest.mark.parametrize('already_done,remaining', [(0, 5), (3, 2), (5, 0)])
def test_daily_radish_dry_run_adds_only_remaining_rounds(monkeypatch, capsys, already_done, remaining):
    import farm_qq_round as farm

    monkeypatch.setattr(sys, 'argv', ['round', '--field-state', 'tail', '--daily-radish',
                                      '--harvest-plan', 'existing-record.json'])
    monkeypatch.setattr(farm, 'validate_planted_plan', lambda *args, **kwargs: None)
    monkeypatch.setattr(farm, 'read_plan', lambda *args, **kwargs: None)
    monkeypatch.setattr(farm, 'load_progress', lambda path, date: {'completed_rounds': already_done})
    stock_checks = []
    monkeypatch.setattr(farm, 'radish_plan', lambda *, rounds: stock_checks.append(rounds))

    assert farm.main() == 0
    commands = [step['command'] for step in json.loads(capsys.readouterr().out)['steps']
                if 'command' in step]
    assert [command for command in commands if '--rounds' in command] == (
        [['--rounds', str(remaining), '--execute']] if remaining else [])
    assert stock_checks == ([remaining] if remaining else [])


@pytest.mark.parametrize('stored_day,stored_count,expected_rounds', [
    ('2026-11-22', 5, 5),
    ('2026-11-22', 3, 5),
    ('2026-11-23', 5, 0),
    ('2026-11-23', 3, 2),
])
def test_daily_radish_selects_rounds_in_child_after_full_field_harvest(
        monkeypatch, capsys, tmp_path, sample_catalog, stored_day, stored_count, expected_rounds):
    from contextlib import redirect_stdout
    from datetime import datetime
    from io import StringIO
    import farm_qq_round as farm
    import farm_radish_xp as xp

    events = []
    progress_path = tmp_path / 'harvest-progress.json'
    progress_path.write_text(json.dumps({'date': stored_day, 'completed_rounds': stored_count}))

    def radish_action(script, *args):
        if script == 'farm_plant_once.py':
            return radish_planting_reply()
        if script == 'farm_fertilize_once.py':
            return json.dumps({'status': 'fertilizer_click_sent', 'kind': args[3]})
        assert script == 'farm_harvest_once.py'
        return json.dumps({'status': 'harvest_click_sent_unverified', 'level_up_dismissals': 1})

    def run(command, **kwargs):
        script = Path(command[1]).name
        events.append(script)
        if script == 'farm_home_check.py':
            reply = {'mode': 'live', 'state': 'home', 'ready_for_input': True, 'visual_ready': True}
        elif script == 'farm_fertilize_once.py':
            reply = {'status': 'fertilizer_click_sent', 'level_up_dismissals': 1}
        elif script == 'farm_harvest_once.py':
            reply = {'status': 'harvest_click_sent_unverified', 'level_up_dismissals': 0}
        elif script == 'farm_radish_xp.py':
            child_time = datetime.fromisoformat('2026-11-23T00:00:01+08:00')
            captured = StringIO()
            with monkeypatch.context() as child, redirect_stdout(captured):
                child.setattr(sys, 'argv', [script, *command[2:], '--progress-file', str(progress_path)])
                child.setattr(xp, 'datetime', SimpleNamespace(now=lambda tz: child_time.astimezone(tz)))
                assert xp.main() == 0
            reply = json.loads(captured.getvalue())
            assert reply['rounds'] == expected_rounds
            assert reply['daily_completed_rounds'] == 5
        else:
            reply = {'status': 'skipped_no_planting'}
        return SimpleNamespace(returncode=0, stdout=json.dumps(reply), stderr='')

    parent_time = datetime.fromisoformat('2026-11-22T23:59:59+08:00')
    monkeypatch.setattr(sys, 'argv', ['round', '--field-state', 'tail', '--daily-radish',
                                      '--harvest-plan', 'existing-record.json', '--execute'])
    monkeypatch.setattr(farm, 'datetime', SimpleNamespace(now=lambda tz: parent_time.astimezone(tz)))
    monkeypatch.setattr(farm, 'PROGRESS_PATH', progress_path)
    monkeypatch.setattr(farm, 'validate_planted_plan', lambda *args, **kwargs: None)
    monkeypatch.setattr(farm, 'read_plan', lambda *args, **kwargs: None)
    monkeypatch.setattr(farm, 'radish_plan', lambda **kwargs: None)
    monkeypatch.setattr(farm, 'sleep', lambda _: None)
    inventory_plan = xp.radish_plan
    monkeypatch.setattr(xp, 'radish_plan', lambda **kwargs: inventory_plan(sample_catalog, **kwargs))
    monkeypatch.setattr(xp, 'sleep', lambda _: None)
    monkeypatch.setattr(xp, 'run_script', radish_action)
    monkeypatch.setattr(farm, 'run_action', run)
    assert farm.main() == 0
    assert events == ['farm_home_check.py', 'farm_fertilize_once.py', 'farm_harvest_once.py',
                      'farm_radish_xp.py', 'farm_plant_once.py']
    assert json.loads(capsys.readouterr().out)['level_up_dismissals'] == expected_rounds + 1
