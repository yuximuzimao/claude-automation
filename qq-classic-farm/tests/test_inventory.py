from pathlib import Path
import json,sys,copy
import numpy as np
from PIL import Image
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import farm_inventory as inv

@pytest.fixture
def catalog():
    return {'seeds':[{'name':'A','observations':{'qq':{'quantity_latest_known':5},'wechat':{'quantity_latest_known':9}}},
                     {'name':'B','observations':{'qq':{'quantity_latest_known':0}}}],
            'platform_entry_counts':{'qq':2,'wechat':1},'latest_warehouse_scan':{'wechat':{'source':'unchanged'}}}

def obs(entries=None):
    return {'complete':True,'entries':entries or [{'name':'A','quantity':13}],'confirmed_absent_names':[],'reviewed_views':[0]}

def test_increase_overwrites_actual_and_preserves_wechat(catalog):
    out,changes=inv.update_catalog(catalog,obs(),'now')
    assert out['seeds'][0]['observations']['qq']['quantity_latest_known']==13
    assert out['seeds'][0]['observations']['wechat']==catalog['seeds'][0]['observations']['wechat']
    assert changes==[{'name':'A','before':5,'after':13}]
    assert catalog['seeds'][0]['observations']['qq']['quantity_latest_known']==5

def test_known_new_inventory_entry_gets_position(catalog):
    out,changes=inv.update_catalog(catalog,obs([{'name':'A','quantity':5},{'name':'B','quantity':2}]),'now')
    assert out['seeds'][1]['observations']['qq']['latest_warehouse_position']=={'page':1,'slot':2}
    assert changes==[{'name':'B','before':0,'after':2}]

@pytest.mark.parametrize('change,match',[
    (lambda x:x.update(complete=False),'COMPLETE'),
    (lambda x:x['entries'].append({'name':'A','quantity':1}),'DUPLICATE'),
    (lambda x:x['entries'][0].update(quantity=True),'QUANTITY'),
    (lambda x:x['entries'][0].update(quantity=-1),'QUANTITY'),
    (lambda x:x['entries'][0].update(name='unknown'),'UNKNOWN'),
    (lambda x:x.update(entries=[{'name':'B','quantity':1}]),'MISSING'),
])
def test_bad_observations_rejected(catalog,change,match):
    data=obs();change(data)
    with pytest.raises(ValueError,match=match):inv.update_catalog(catalog,data,'now')

def test_scroll_endpoint_ignores_detail_panel_but_not_grid():
    a=Image.fromarray(np.zeros((1111,603,3),dtype=np.uint8))
    b=a.copy();b.paste((255,255,255),(20,770,580,1080))
    assert inv.same_grid(a,b)
    b.paste((255,255,255),(30,300,550,700))
    assert not inv.same_grid(a,b)


def test_recognition_keeps_an_unresolved_slot_in_an_overlapping_row(tmp_path, monkeypatch):
    all_icons = inv.load_warehouse_icons()
    names = list(all_icons)[:11]
    unknown = names[6]
    cards = [(None, all_icons[name]) for name in names]
    first, shared, last = cards[:5], cards[5:10], cards[10:]
    manifest = tmp_path/'manifest.json'
    inv.write_json(manifest, {
        'platform': 'qq', 'top_confirmed': True, 'bottom_confirmed': True, 'warehouse_closed': True,
        'views': [{'index': 0}, {'index': 1}], 'bottom_confirmation': {'index': 2},
    })
    screens = [[first, shared], [shared, last], [shared, last]]
    monkeypatch.setattr(inv, 'read_capture_view', lambda _, record: (screens[record['index']], []))
    monkeypatch.setattr(inv, 'load_warehouse_icons', lambda: {n: v for n, v in all_icons.items() if n != unknown})

    report = inv.recognize_inventory(manifest)
    assert report['status'] == 'warehouse_order_needs_review'
    assert report['overlap_rows'] == [1]
    assert [e['name'] for e in report['entries']] == names[:6] + [None] + names[7:]
    assert [(e['page'], e['slot'], e['page_items']) for e in report['entries'][6:]] == [
        (2, 2, 5), (2, 3, 5), (2, 4, 5), (2, 5, 5), (3, 1, 1),
    ]

    screens[1] = [first[::-1], last]
    with pytest.raises(ValueError, match='CAPTURE_ROW_OVERLAP_NOT_UNIQUE'):
        inv.recognize_inventory(manifest)


def test_recognition_reports_two_equally_good_names():
    icon = next(iter(inv.load_warehouse_icons().values()))
    result = inv.identify_seed(icon, {'甲': icon, '乙': icon})
    assert result['name'] is None and result['reason'] == 'close_candidates'
    assert {c['name'] for c in result['candidates']} == {'甲', '乙'}


@pytest.fixture
def files(tmp_path,catalog,monkeypatch):
    monkeypatch.setattr(inv,'ROOT',tmp_path)
    (tmp_path/'data').mkdir();(tmp_path/'docs').mkdir()
    cp=tmp_path/'data/seed-catalog.json';cp.write_text(json.dumps(catalog))
    (tmp_path/'docs/seed-catalog.md').write_text('header\n### QQ old\nold\n### 微信 keep\nunchanged')
    pending=tmp_path/'data/hamster-inventory-pending.json';pending.write_text(json.dumps({'platform':'qq','status':'legacy_purchase_pending_verification'}))
    image=tmp_path/'view.png';Image.new('RGB',(603,1111)).save(image)
    view={'index':0,'path':str(image),'sha256':inv.digest(image)}
    m=tmp_path/'manifest.json';inv.write_json(m,{'platform':'qq','captured_at':inv.now(),'top_confirmed':True,'bottom_confirmed':True,'warehouse_closed':True,'catalog_sha256_before':inv.digest(cp),'views':[view],'bottom_confirmation':view})
    o=tmp_path/'observations.json';inv.write_json(o,obs())
    return m,o,pending,cp

def test_apply_readback_clear_pending_and_no_double_apply(files):
    m,o,pending,cp=files
    assert inv.apply_inventory(m,o,after_reopen=True)['status']=='inventory_applied'
    assert not pending.exists()
    assert inv.apply_inventory(m,o,after_reopen=True)['status']=='inventory_already_applied'
    assert json.loads(cp.read_text())['seeds'][0]['observations']['qq']['quantity_latest_known']==13

@pytest.mark.parametrize('case',['catalog_changed','image_changed','view_unread','capture_incomplete','reopen_required'])
def test_failed_preconditions_do_not_write(files,case):
    m,o,pending,cp=files
    if case=='catalog_changed':cp.write_text(cp.read_text()+' ')
    elif case=='image_changed':Path(json.loads(m.read_text())['views'][0]['path']).write_bytes(b'changed')
    elif case=='view_unread':data=obs();data['reviewed_views']=[];inv.write_json(o,data)
    elif case=='capture_incomplete':data=json.loads(m.read_text());data['bottom_confirmed']=False;inv.write_json(m,data)
    elif case=='reopen_required':inv.write_json(pending,{'platform':'qq','status':'recheck_order_after_reopen'})
    original=cp.read_bytes()
    with pytest.raises(ValueError):inv.apply_inventory(m,o)
    assert cp.read_bytes()==original and pending.exists()

def test_newly_owned_seed_keeps_reopen_marker(files):
    m,o,pending,cp=files
    inv.write_json(o,obs([{'name':'A','quantity':5},{'name':'B','quantity':2}]))
    assert inv.apply_inventory(m,o)['pending_remaining']
    assert json.loads(pending.read_text())['status']=='recheck_order_after_reopen'


def test_registered_capture_applies_original_order_in_same_window(files):
    m, o, pending, cp = files
    manifest = json.loads(m.read_text())
    cp.write_text(cp.read_text() + ' ')
    window = {'pid': 123, 'window_id': 456}
    manifest.update(window=window, registered_catalog_sha256=inv.digest(cp),
                    registered_seed_names=['A', 'B'])
    inv.write_json(m, manifest)
    data = obs([{'name': 'A', 'quantity': 5}, {'name': 'B', 'quantity': 2}])
    inv.write_json(o, {**data, 'entries': data['entries'][::-1]})
    with pytest.raises(ValueError, match='OBSERVATIONS_DIFFER_FROM_REGISTERED_ORDER'):
        inv.apply_inventory(m, o)
    inv.write_json(o, data)
    assert inv.apply_inventory(m, o)['pending_remaining']
    assert json.loads(pending.read_text())['window'] == window

    # A later capture from the same open game can account for intervening
    # consumption without claiming that the next window's order is verified.
    manifest['catalog_sha256_before'] = inv.digest(cp)
    manifest.pop('registered_catalog_sha256')
    manifest.pop('registered_seed_names')
    inv.write_json(m, manifest)
    assert inv.apply_inventory(m, o)['pending_remaining']
    assert json.loads(pending.read_text())['new_seed_names'] == ['B']


def test_inventory_collects_details_before_the_only_close(tmp_path, monkeypatch):
    from farm_seed_details import collect_details
    import farm_seed_details as details

    layout = inv.ROOT / 'data/ui-layout.json'
    anchors = inv.ROOT / 'data/ui-anchors.json'
    data = tmp_path / 'data'
    data.mkdir()
    for path in (layout, anchors):
        (data / path.name).write_text(path.read_text())
    (data / 'seed-catalog.json').write_text('{}')
    monkeypatch.setattr(inv, 'ROOT', tmp_path)
    image = Image.new('RGB', inv.WAREHOUSE_SIZE)
    bottom = image.copy()
    bottom.putpixel((0, 0), (255, 0, 0))
    target = {'pid': 123, 'window_id': 456}
    actions = []
    monkeypatch.setattr(inv, 'HomeRecognizer', object)
    monkeypatch.setattr(inv, 'live_check', lambda *a, **kw: {'ready_for_input': True})
    monkeypatch.setattr(inv, 'farm_target', lambda *a: (None, target))
    monkeypatch.setattr(inv, 'find_point', lambda _points, _platform, key: key)
    monkeypatch.setattr(inv, 'click_point', lambda _target, point: actions.append(point))
    monkeypatch.setattr(inv, 'scroll', lambda _target, direction: actions.append(direction))
    frames = iter((image, image, bottom, bottom, bottom))
    monkeypatch.setattr(inv, 'checked_image', lambda _layout: (next(frames), target))
    monkeypatch.setattr(inv, 'recognize_capture', lambda *a: {'unresolved_count': 1})
    monkeypatch.setattr(details, 'read_order', lambda _path, order: order)
    reference = {'center': [85, 470], 'column': 1, 'icon_rect': [57, 446, 113, 494]}
    visible = {'center': [85, 358], 'column': 1, 'icon_rect': [57, 334, 113, 382]}
    monkeypatch.setattr(inv, 'locate_seed_cells', lambda shot: {
        'rows': [[visible if shot.getpixel((0, 0))[0] else reference]],
    })
    monkeypatch.setattr(details, 'selected_detail', lambda _image, _cell: (85, 358) in actions)

    def inspect(path, manifest, _order, *args):
        assert not json.loads(path.read_text())['warehouse_closed']
        entry = {'page': 1, 'slot': 1, 'view_index': 0, 'icon_rect': reference['icon_rect'], 'name': None}
        return collect_details(path, manifest, {'entries': [entry]}, *args)

    monkeypatch.setattr(details, 'collect_details', inspect)
    monkeypatch.setattr(details, 'write_detail_report', lambda _path, _evidence, rows: {
        'report': rows[0]['image'],
    })
    folder = tmp_path / 'capture'
    def check_saved_before_ocr(report):
        manifest = json.loads((folder / 'manifest.json').read_text())
        assert manifest['warehouse_closed'] and manifest['seed_details'] == report['report']
    monkeypatch.setattr(details, 'add_detail_ocr', check_saved_before_ocr)
    captured = inv.capture_inventory(folder)
    assert actions == ['warehouse', 'seed', 'top', 'bottom', (85, 358), 'close']
    assert Path(captured['seed_details']).is_file()
    assert json.loads(Path(captured['manifest']).read_text())['warehouse_closed']


@pytest.mark.parametrize('window_id, quantity, error', [
    (456, 2, None),
    (789, 2, 'APPLIED_ORDER_REQUIRES_SAME_FARM_WINDOW'),
    (456, 3, 'APPLIED_INVENTORY_INSUFFICIENT'),
])
def test_resume_applied_capture_checks_window_and_stock(files, monkeypatch, window_id, quantity, error):
    import farm_plant_once as plant
    import farm_seed_details as details

    m, o, _, cp = files
    manifest = json.loads(m.read_text())
    manifest.update(window={'pid': 123, 'window_id': 456})
    inv.write_json(m, manifest)
    inv.write_json(o, obs([{'name': 'A', 'quantity': 5}, {'name': 'B', 'quantity': 2}]))
    inv.apply_inventory(m, o)
    monkeypatch.setattr(plant, 'ROOT', cp.parent.parent)
    order = {'status': 'warehouse_order_confirmed', 'entries': [
        {'name': 'A', 'page': 1, 'slot': 1}, {'name': 'B', 'page': 1, 'slot': 2},
    ]}
    monkeypatch.setattr(details, 'read_order', lambda path: order if path == m else None)

    target = {'pid': 123, 'window_id': window_id}
    entries = [{'seed_name': 'B', 'quantity': quantity}]
    if error:
        with pytest.raises(ValueError, match=error):
            plant.read_applied_order(m, target, entries)
    else:
        assert plant.read_applied_order(m, target, entries) == order
        order['entries'][1]['slot'] = 3
        with pytest.raises(ValueError, match='APPLIED_ORDER_NO_LONGER_MATCHES'):
            plant.read_applied_order(m, target, entries)


def test_new_seed_obligation_survives_document_write_failure(files,monkeypatch):
    m,o,pending,cp=files
    inv.write_json(o,obs([{'name':'A','quantity':5},{'name':'B','quantity':2}]))
    original=Path.write_text
    def fail_document(self,*args,**kwargs):
        if self.name=='seed-catalog.md':raise OSError('simulated disk failure')
        return original(self,*args,**kwargs)
    monkeypatch.setattr(Path,'write_text',fail_document)
    with pytest.raises(OSError):inv.apply_inventory(m,o)
    assert json.loads(pending.read_text())['status']=='recheck_order_after_reopen'
    assert json.loads(cp.read_text())['seeds'][1]['observations']['qq']['quantity_latest_known']==2
    # A fresh capture can match the partly updated catalog, but cannot clear
    # the obligation without an explicit fresh-mini-program-open confirmation.
    data=json.loads(m.read_text());data['catalog_sha256_before']=inv.digest(cp);inv.write_json(m,data)
    with pytest.raises(ValueError,match='REOPEN_ORDER'):inv.apply_inventory(m,o)
    assert pending.exists()


def test_apply_refuses_another_commit_lock(files):
    import fcntl
    m,o,pending,cp=files
    original=cp.read_bytes()
    with (cp.parent/'.inventory-apply.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(ValueError,match='INVENTORY_APPLY_BUSY'):inv.apply_inventory(m,o)
    assert cp.read_bytes()==original and pending.exists()


@pytest.mark.parametrize("rgb, expected", [
    ((200,154,48), "gold"), ((165,146,230), "purple"), ((160,184,239), "blue"),
    ((203,190,164), "white"), ((190,175,120), None),
])
def test_card_footprint_uses_quality_stripe(rgb, expected):
    from farm_seed_details import card_grade
    image = Image.new("RGB", inv.WAREHOUSE_SIZE, (200,154,48))
    image.paste(rgb, (70,403,102,407))
    assert card_grade(image, (85,358)) == expected
    assert card_grade(image, (85,695)) is None
