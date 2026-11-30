"""Offline contracts for the date-limited QQ planting choice."""
from datetime import datetime
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import farm_sweet_potato_event as event
import farm_plant_once as plant
import farm_seed_details as details


def warehouse(amount):
    names = (['红薯种子'] if amount else []) + ['森野可可豆种子', '款冬花种子', '其他作物']
    cards = [dict(name=n, page=1, slot=i, page_items=len(names), plots=1)
             for i, n in enumerate(names, 1)]
    stock = {n: dict(quantity_latest_known=q, mature_time='12小时', harvests='1季', exp_per_harvest='3555/季')
             for n, q in zip(['红薯种子','森野可可豆种子','款冬花种子','其他作物'], [amount,30,14,99])}
    stock['其他作物']['harvests'] = '2季'
    return cards, stock


def baseline():
    return {'qq': {'planting': {'special': [], 'ordinary': {
        'seed_name': '森野可可豆种子', 'quantity': 24, 'page': 3, 'slot': 3}},
        'daily': dict(tasks=False, fertilizer_reward=False, share=False)},
        'wechat': {'planting': {'special': [], 'ordinary': None},
                   'daily': dict(tasks=False, fertilizer_reward=False, share=False)}}


@pytest.mark.parametrize('amount,expected', [
    (0, [('森野可可豆种子',24)]),
    (8, [('红薯种子',8),('森野可可豆种子',16)]),
    (24, [('红薯种子',24)]),
    (32, [('红薯种子',24)]),
])
def test_live_allocation_leaves_normal_plan_intact(amount, expected):
    cards, stock = warehouse(amount)
    original = baseline()
    result = event.choose_planting(original, cards, stock)
    entries = plant.plan_seed_entries(result['qq']['planting'])
    assert [(e['seed_name'], e['quantity']) for e in entries] == expected
    if amount == 8:
        assert entries[1]['slot'] == 1 and entries[1]['page_items'] == len(cards)-1
    assert original == baseline()


def test_cutoff_uses_shanghai_at_execution():
    before = datetime.fromisoformat('2026-12-09T15:59:59+00:00')
    after = datetime.fromisoformat('2026-12-09T16:00:00+00:00')
    assert event.active(before)
    assert not event.active(after)


@pytest.mark.parametrize('enabled,visible,planned,blocked', [
    (True, False, False, False), (True, True, False, True), (True, True, True, True),
    (True, False, True, True), (False, True, False, False),
])
def test_first_formal_scan_handles_presence_changes(enabled, visible, planned, blocked, monkeypatch):
    monkeypatch.setattr(event,'active',lambda: enabled)
    order = {'status':'warehouse_order_confirmed','entries':warehouse(8 if visible else 0)[0]}
    entries = [{'seed_name':event.SEED if planned else '森野可可豆种子'}]
    if blocked:
        with pytest.raises(ValueError,match='INVENTORY_REQUIRED'):
            event.check_formal_stock(order,entries)
    else:
        event.check_formal_stock(order,entries)


def test_resume_uses_applied_snapshot_and_checks_again_before_any_click(tmp_path, monkeypatch):
    data = tmp_path/'data'
    data.mkdir()
    original = baseline()
    normal_plan = data/'operation-plan.json'
    normal_plan.write_text(json.dumps(original))
    (data/'ui-layout.json').write_text((ROOT/'data/ui-layout.json').read_text())
    cards, stock = warehouse(8)
    stamp = datetime.now(event.SHANGHAI).isoformat()
    seeds = []
    for c in cards:
        q = stock[c['name']]
        q['quantity_latest_known_at'] = stamp
        seeds.append({'name':c['name'], 'observations':{'qq':q}})
    cat = data/'seed-catalog.json'
    cat.write_text(json.dumps({'seeds':seeds}))
    mf = tmp_path/'manifest.json'
    mf.write_text(json.dumps({'captured_at':stamp, 'applied_catalog_sha256':event.digest(cat)}))
    order = dict(status='warehouse_order_confirmed', entries=cards,manifest=str(mf))
    monkeypatch.setattr(event, 'ROOT', tmp_path)
    monkeypatch.setattr(event,'active',lambda: True)
    monkeypatch.setattr(plant, 'DEFAULT_PLAN', normal_plan)
    monkeypatch.setattr(details, 'read_order', lambda path: order)
    monkeypatch.setattr(event,'quantity_marks', lambda o,c: np.array([o.get('count_changed',False)]))
    def simulate(argv, first_order_check, before_first_seed):
        plan = json.loads(Path(argv[argv.index('--plan')+1]).read_text())
        entries = plant.plan_seed_entries(plan['qq']['planting'])
        assert [e['quantity'] for e in entries] == [8,16]
        first_order_check(order,entries)
        before_first_seed()
        with pytest.raises(ValueError,match='CHANGED_BEFORE_PLANT'):
            first_order_check({**order, 'count_changed':True},entries)
        return 0
    monkeypatch.setattr(plant,'main',simulate)
    assert event.resume(mf,execute=True) == 0
    assert json.loads(normal_plan.read_text()) == original
    with pytest.raises(FileExistsError):
        event.resume(mf,execute=True)
    cat.write_text('{}')
    with pytest.raises(ValueError,match='FRESH_APPLIED'):
        event.resume(mf)

def test_unknown_experience_can_fill_when_no_ranked_seed_fits():
    cards,stock = warehouse(8)
    stock['款冬花种子'].update(exp_per_harvest=None, quantity_latest_known=20)
    stock['森野可可豆种子']['mature_time'] = '8小时'
    result = event.choose_planting(baseline(), cards, stock)
    assert result['qq']['planting']['ordinary_after_exhaustion'][0]['seed_name'] == '款冬花种子'


def test_event_cutoff_in_picker_prevents_first_seed_click(monkeypatch):
    clicks = []
    monkeypatch.setattr(plant, 'picker_anchor', lambda *_: (0,0))
    monkeypatch.setattr(plant, 'checkbox_state', lambda *_: 'on')
    monkeypatch.setattr(plant, 'match', lambda *_: ((0,0),0))
    monkeypatch.setattr(event, 'active', lambda: False)
    with pytest.raises(ValueError, match='ENDED_USE_NORMAL_PLAN'):
        plant.plant(lambda pos,delay: clicks.append(pos), lambda: None, [(1,1,1,None)], {1:(50,50)},
                    {'checkbox_offset':(10,10)}, {'prompt_search_rect':(0,0,1,1)}, {},
                    {'enable-prompt':0,'page-prefix':0}, before_first_seed=event.require_active)
    assert clicks == [(50,50)]
