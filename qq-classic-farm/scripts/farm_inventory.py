#!/usr/bin/env python3
"""Guarded QQ inventory capture, offline seed recognition and explicit observation writeback."""
from __future__ import annotations
import argparse, copy, fcntl, hashlib, json, re, subprocess, tempfile
from collections import Counter
from datetime import datetime
from io import BytesIO
from pathlib import Path
from time import sleep
from zoneinfo import ZoneInfo
import cv2
import numpy as np
from PIL import Image
from farm_capture import capture_window
from farm_daily_clicks import farm_target, find_point
from farm_fertilize_once import click_batch, FertilizerStop
from farm_home_check import HomeRecognizer, live_check
ROOT=Path(__file__).resolve().parents[1]
GRID=(24,294,580,738)
REGIONS={'qq-title.png':(230,100,375,155),'qq-seed-tab.png':(310,175,430,226)}
WAREHOUSE_SIZE = (603, 1111)
SEED_COLUMNS = (85, 193, 301, 409, 517)
CARD_FILL = (254, 244, 220)
ICON_HALF_SIZE = (28, 24)
SEED_MATCH_MIN = 0.92
SEED_MATCH_MARGIN = 0.10
OVERLAP_MATCH_MIN = 0.93
MAX_COLOR_ERROR = 16

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def now():return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()

def write_json(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,suffix='.tmp',delete=False) as f:
        temp=Path(f.name);json.dump(value,f,ensure_ascii=False,indent=2)
    try:temp.replace(path)
    finally:temp.unlink(missing_ok=True)
    if json.loads(path.read_text())!=value:raise ValueError('JSON_READBACK_FAILED')

def same_grid(a,b):
    delta=np.abs(np.asarray(a.crop(GRID),dtype=np.int16)-np.asarray(b.crop(GRID),dtype=np.int16))
    return float(delta.mean())<2 and float((delta.max(axis=2)>18).mean())<.02

def confirm_seed_page(image):
    for name, rect in REGIONS.items():
        expected = np.asarray(Image.open(ROOT / 'assets/ui/warehouse' / name).convert('RGB'), dtype=np.int16)
        actual = np.asarray(image.crop(rect), dtype=np.int16)
        if actual.shape != expected.shape or np.abs(actual - expected).mean() > 8:
            raise ValueError('WAREHOUSE_SEED_PAGE_NOT_CONFIRMED: ' + name)


def locate_seed_cells(image):
    """Find full icon crops in one warehouse screenshot, in logical pixels."""
    if image.size not in (WAREHOUSE_SIZE, (1206, 2222)):
        raise ValueError('INVALID_WAREHOUSE_IMAGE_SIZE')
    image = image.convert('RGB').resize(WAREHOUSE_SIZE, Image.Resampling.LANCZOS)
    confirm_seed_page(image)
    rgb = np.asarray(image, dtype=np.int16)
    top, bottom = GRID[1], GRID[3]
    half_width, half_height = ICON_HALF_SIZE
    cells = []
    clipped = set()
    for column, x in enumerate(SEED_COLUMNS, start=1):
        # Blank inner left strip of each card. It avoids the icon, inventory count
        # and selection border. Empty spaces have the darker grid background.
        strip = rgb[top:bottom, x-42:x-37]
        fill = np.max(np.abs(strip - CARD_FILL), axis=2) <= 4
        edges = np.flatnonzero(np.diff(np.r_[False, fill.sum(axis=1) >= 3, False])) + top
        for start, end in zip(edges[::2], edges[1::2]):
            height = end - start
            if height < 25:
                continue
            # At the lower viewport edge, use the visible top of the fill.
            if end >= bottom - 3 and start > top + 1:
                y = int(start + 46)
            elif height >= 70 or start <= top + 1:
                # The bottom edge remains stable when a grade badge interrupts
                # the top of the strip.
                y = int(end - 44)
            else:
                continue
            if y - half_height < top or y + half_height > bottom:
                clipped.add('top' if y - half_height < top else 'bottom')
                continue
            cells.append((y, column, x))

    rows = []
    for y, column, x in sorted(cells):
        if not rows or y - rows[-1][0] > 2:
            rows.append((y, []))
        rows[-1][1].append({
            'column': column, 'center': [x, y],
            'icon_rect': [x-half_width, y-half_height, x+half_width, y+half_height],
        })
    if not rows:
        raise ValueError('WAREHOUSE_SEED_CELLS_NOT_FOUND')
    for index, (y, row) in enumerate(rows):
        row.sort(key=lambda cell: cell['column'])
        expected_columns = list(range(1, len(row) + 1))
        if ([cell['column'] for cell in row] != expected_columns
                or (index < len(rows) - 1 and len(row) != len(SEED_COLUMNS))
                or (index and not 109 <= y - rows[index-1][0] <= 115)):
            raise ValueError('WAREHOUSE_SEED_GRID_INCONSISTENT')
    return {'size': list(WAREHOUSE_SIZE), 'rows': [row for _, row in rows],
            'clipped_edges': sorted(clipped)}


def icon_match(image, reference):
    # Match the colored center while allowing a few pixels of capture/scroll drift.
    template = reference[5:-5, 5:-5]
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED))
    h, w = template.shape[:2]
    color_error = np.abs(image[y:y+h, x:x+w].astype(np.int16) - template).mean()
    return score, float(color_error)


def load_warehouse_icons():
    catalog = json.loads((ROOT / 'data/seed-catalog.json').read_text())
    names = {Path(seed['image']).name: seed['name'] for seed in catalog['seeds'] if seed.get('image')}
    icons = {}
    for path in sorted((ROOT / 'assets/ui/warehouse/seed-icons').glob('*.png')):
        with Image.open(path) as image:
            if image.size != tuple(2 * half for half in ICON_HALF_SIZE):
                raise ValueError(f'INVALID_WAREHOUSE_ICON_SIZE: {path.name}')
            icons[names[path.name]] = np.asarray(image.convert('RGB'))
    if len(icons) < 2:
        raise ValueError('WAREHOUSE_ICON_TEMPLATES_MISSING')
    return icons


def identify_seed(image, icons):
    ranked = sorted(((icon_match(image, icon), name) for name, icon in icons.items()),
                    key=lambda row: row[0][0], reverse=True)
    (score, error), name = ranked[0]
    margin = score - ranked[1][0][0]
    reason = None
    if score < SEED_MATCH_MIN or error > MAX_COLOR_ERROR:
        reason = 'weak_match'
    elif margin < SEED_MATCH_MARGIN:
        reason = 'close_candidates'
    return {
        'name': name if reason is None else None,
        'reason': reason,
        'margin': round(margin, 4),
        'candidates': [{'name': candidate, 'score': round(s, 4), 'color_error': round(e, 2)}
                       for (s, e), candidate in ranked[:2]],
    }


def read_capture_view(directory, record):
    path = directory / record['path']
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != record['sha256']:
        raise ValueError(f'CAPTURE_IMAGE_CHANGED: {path}')
    with Image.open(BytesIO(data)) as image:
        layout = locate_seed_cells(image)
        normalized = image.convert('RGB').resize(WAREHOUSE_SIZE, Image.Resampling.LANCZOS)
    rows = [[(cell['icon_rect'], np.asarray(normalized.crop(cell['icon_rect'])))
             for cell in row] for row in layout['rows']]
    return rows, layout['clipped_edges']


def same_icon_row(previous, current):
    if len(previous) != len(current):
        return False
    for (_, reference), (_, observed) in zip(previous, current):
        score, error = icon_match(observed, reference)
        if score < OVERLAP_MATCH_MIN or error > MAX_COLOR_ERROR:
            return False
    return True


def recognize_inventory(manifest_path, *, icons=None):
    manifest = json.loads(manifest_path.read_text())
    if (manifest.get('platform') != 'qq'
            or not all(manifest.get(k) is True for k in ('top_confirmed', 'bottom_confirmed', 'warehouse_closed'))):
        raise ValueError('INCOMPLETE_CAPTURE_MANIFEST')
    return recognize_capture(manifest_path, manifest, icons=icons)


def recognize_capture(manifest_path, manifest, *, icons=None):
    views = manifest['views']
    if not views or [v['index'] for v in views] != list(range(len(views))):
        raise ValueError('INVALID_CAPTURE_VIEW_ORDER')

    stitched = []
    overlaps = []
    previous = []
    for index, view in enumerate(views):
        rows, clipped = read_capture_view(manifest_path.parent, view)
        if index == 0 and 'top' in clipped:
            raise ValueError('CAPTURE_TOP_ROW_CLIPPED')
        if index == len(views) - 1 and 'bottom' in clipped:
            raise ValueError('CAPTURE_BOTTOM_ROW_CLIPPED')
        overlap = 0
        if index:
            # Compare image rows before naming icons so an unknown seed can still align.
            matches = [n for n in range(1, min(len(previous), len(rows)) + 1)
                       if all(same_icon_row(a, b) for a, b in zip(previous[-n:], rows[:n]))]
            if len(matches) != 1:
                raise ValueError(f'CAPTURE_ROW_OVERLAP_NOT_UNIQUE: views {index-1}, {index}; candidates={matches}')
            overlap = matches[0]
            overlaps.append(overlap)
        stitched.extend((index, row) for row in rows[overlap:])
        previous = rows

    bottom, clipped = read_capture_view(manifest_path.parent, manifest['bottom_confirmation'])
    if ('bottom' in clipped or len(previous) != len(bottom)
            or not all(same_icon_row(a, b) for a, b in zip(previous, bottom))):
        raise ValueError('CAPTURE_BOTTOM_CONFIRMATION_MISMATCH')
    if any(len(row) != len(SEED_COLUMNS) for _, row in stitched[:-1]):
        raise ValueError('CAPTURE_PARTIAL_ROW_BEFORE_LAST_PAGE')

    if icons is None:
        icons = load_warehouse_icons()
    entries = [
        {'page': page, 'slot': slot, 'page_items': len(row), 'view_index': view_index,
         'icon_rect': rect, **identify_seed(icon, icons)}
        for page, (view_index, row) in enumerate(stitched, start=1)
        for slot, (rect, icon) in enumerate(row, start=1)
    ]
    counts = Counter(entry['name'] for entry in entries if entry['name'] is not None)
    for entry in entries:
        if counts[entry['name']] > 1:
            entry.update(name=None, reason='duplicate_identity')
    unresolved = sum(entry['name'] is None for entry in entries)
    return {'status': 'warehouse_order_needs_review' if unresolved else 'warehouse_order_confirmed',
            'manifest': str(manifest_path.resolve()), 'overlap_rows': overlaps,
            'unresolved_count': unresolved, 'entries': entries}


def checked_image(layout):
    def probe():
        p=subprocess.run([str(ROOT/'_sandbox/farm_home_window'),'--check'],capture_output=True,text=True,timeout=10,check=True)
        return json.loads(p.stdout)
    before=probe();frame,target=farm_target(ROOT/'_sandbox/farm_window_registry','qq',layout)
    shot=capture_window(frame,'qq',layout)
    if probe()!=before:raise ValueError('WINDOW_CHANGED_DURING_CAPTURE')
    image=Image.fromarray(shot.rgb).resize(WAREHOUSE_SIZE)
    confirm_seed_page(image)
    return image,target

def click_point(target,point):
    click_batch(ROOT/'_sandbox/farm_click_batch','--execute',target,[{'x':point[0],'y':point[1],'delay_ms':650}])

def scroll(target,direction):
    payload={k:target[k] for k in ('window_id','pid','owner','title','frame')}
    payload.update(from_x=302,from_y=330 if direction=='top' else 680,to_x=302,to_y=680 if direction=='top' else 330,steps=20)
    p=subprocess.run([str(ROOT/'_sandbox/farm_drag'),'--execute'],input=json.dumps(payload),capture_output=True,text=True,timeout=8)
    if p.returncode or json.loads(p.stdout).get('status')!='drag_sent_unverified':
        raise ValueError('WAREHOUSE_SCROLL_FAILED: '+(p.stdout or p.stderr))
    sleep(.8)

def capture_inventory(folder,already_open=False,*,prepare=True,dismiss_crop_atlas_upgrade=False):
    from farm_seed_details import add_detail_ocr, collect_details, read_order, write_detail_report

    folder.mkdir(parents=True,exist_ok=False)
    layout=json.loads((ROOT/'data/ui-layout.json').read_text())
    fixed=json.loads((ROOT/'data/ui-anchors.json').read_text())['fixed_points']
    before_hash=digest(ROOT/'data/seed-catalog.json')
    if not already_open:
        home = live_check(HomeRecognizer(), ROOT/'_sandbox/farm_home_window', prepare=prepare,
                          dismiss_crop_atlas_upgrade=dismiss_crop_atlas_upgrade)
        if not home['ready_for_input']:
            if home.get('crop_atlas_upgrade_click_sent'):
                raise ValueError(f"HOME_NOT_READY_AFTER_CROP_ATLAS_UPGRADE_CLICK: {home.get('reason', home['state'])}")
            raise ValueError('HOME_NOT_READY')
        _,target=farm_target(ROOT/'_sandbox/farm_window_registry','qq',layout)
        click_point(target,find_point(fixed['home']['points'],'qq','warehouse'))
        click_point(target,find_point(fixed['scenes']['warehouse']['points'],'qq','seed'))
    image,target=checked_image(layout)
    warehouse_window = {key: target[key] for key in ('pid', 'window_id')}

    def capture_same_warehouse():
        shot, current = checked_image(layout)
        if any(current[key] != value for key, value in warehouse_window.items()):
            raise ValueError('WAREHOUSE_WINDOW_CHANGED_DURING_CAPTURE')
        return shot, current

    # Only successful bounded scrolling is repeated; a failed input stops immediately.
    for _ in range(12):
        scroll(target,'top');next_image,target=capture_same_warehouse()
        if same_grid(image,next_image):image=next_image;break
        image=next_image
    else:raise ValueError('WAREHOUSE_TOP_NOT_REACHED')
    views=[]
    for index in range(20):
        path=folder/f'view-{index:02d}.png';image.save(path)
        views.append({'index':index,'path':str(path.resolve()),'sha256':digest(path)})
        scroll(target,'bottom');next_image,target=capture_same_warehouse()
        if same_grid(image,next_image):
            end=folder/'bottom-confirm.png';next_image.save(end);break
        image=next_image
    else:raise ValueError('WAREHOUSE_BOTTOM_NOT_REACHED')
    manifest={'version':1,'platform':'qq','captured_at':now(),'top_confirmed':True,'bottom_confirmed':True,
              'warehouse_closed':False,'window':warehouse_window,'catalog_sha256_before':before_hash,'views':views,
              'bottom_confirmation':{'path':str(end.resolve()),'sha256':digest(end)}}
    path=folder/'manifest.json';write_json(path,manifest)
    order = recognize_capture(path, manifest)
    if order['unresolved_count']:
        order = read_order(path, order)
        evidence, details = collect_details(path, manifest, order, next_image, target, layout)
    click_point(target,find_point(fixed['scenes']['warehouse']['points'],'qq','close'))
    if not live_check(HomeRecognizer(),ROOT/'_sandbox/farm_home_window')['ready_for_input']:
        raise ValueError('WAREHOUSE_CLOSE_NOT_HOME')
    manifest['warehouse_closed'] = True
    if order['unresolved_count']:
        report = write_detail_report(path, evidence, details)
        manifest['seed_details'] = report['report']
    write_json(path,manifest)
    if 'seed_details' in manifest:
        order['seed_details'] = manifest['seed_details']
        add_detail_ocr(report)
    return {'status':'inventory_capture_complete','manifest':str(path.resolve()),'views':views,'warehouse_closed':True,
            'order':order, **({'seed_details': manifest['seed_details']} if 'seed_details' in manifest else {}),
            'next':'Read every image with view_image, deduplicate overlap, write observations JSON, then apply.'}

def update_catalog(catalog,observations,stamp):
    if observations.get('complete') is not True:raise ValueError('COMPLETE_OBSERVATIONS_REQUIRED')
    entries=observations.get('entries')
    if not isinstance(entries,list) or not entries:raise ValueError('NONEMPTY_ENTRIES_REQUIRED')
    names=[]
    for row in entries:
        if not isinstance(row,dict) or not isinstance(row.get('name'),str) or not row['name'].strip():raise ValueError('INVALID_SEED_NAME')
        if type(row.get('quantity')) is not int or row['quantity']<=0:raise ValueError('INVALID_SEED_QUANTITY')
        names.append(row['name'])
    if len(names)!=len(set(names)):raise ValueError('DUPLICATE_SEED_NAME_DEDUPLICATE_OVERLAP')
    result=copy.deepcopy(catalog);by_name={s['name']:s for s in result['seeds']}
    unknown=set(names)-set(by_name)
    if unknown:raise ValueError('UNKNOWN_SEED_NEEDS_CATALOG_ENTRY: '+', '.join(sorted(unknown)))
    previous={s['name']:s['observations']['qq']['quantity_latest_known'] for s in catalog['seeds'] if s.get('observations',{}).get('qq',{}).get('quantity_latest_known',0)>0}
    missing=set(previous)-set(names)
    if set(observations.get('confirmed_absent_names',[]))!=missing:raise ValueError('MISSING_KNOWN_SEEDS_REQUIRE_EXPLICIT_ABSENCE_CONFIRMATION')
    changes=[]
    for name in missing:
        item=by_name[name]['observations']['qq'];changes.append({'name':name,'before':previous[name],'after':0})
        item.update(quantity_latest_known=0,quantity_latest_known_at=stamp,quantity_confidence='verified',quantity_latest_known_basis='Absent from complete live warehouse capture')
    for i,row in enumerate(entries):
        item=by_name[row['name']].setdefault('observations',{}).setdefault('qq',{'platform':'qq','name':row['name']})
        old=item.get('quantity_latest_known',0)
        if old!=row['quantity']:changes.append({'name':row['name'],'before':old,'after':row['quantity']})
        item.update(quantity_latest_known=row['quantity'],quantity_latest_known_at=stamp,quantity_confidence='verified',
                    quantity_latest_known_basis='Complete live warehouse capture and Agent image reading',latest_warehouse_position={'page':i//5+1,'slot':i%5+1})
    result.setdefault('latest_warehouse_scan',{})['qq']={'completed_at':stamp,'in_stock_entries':len(entries),'total_quantity':sum(e['quantity'] for e in entries),'source':'farm_inventory capture with Agent verified observations'}
    result['platform_entry_counts']['qq']=sum('qq' in s.get('observations',{}) for s in result['seeds'])
    return result,changes

def update_markdown(text,entries,stamp):
    text=re.sub(r'QQ：最近一次完整仓库读取为 [^。]+。', f'QQ：最近一次完整仓库读取为 {stamp}。', text, count=1)
    a=text.index('### QQ');b=text.index('### 微信',a)
    lines=[f"### QQ · {len(entries)} 种，{sum(e['quantity'] for e in entries):,} 颗",'',
           f'{stamp} 完整仓库种子页现场读取并核对数量与顺序；盘点不执行收种动作。','',
           '| 页码 | 槽 1 | 槽 2 | 槽 3 | 槽 4 | 槽 5 |','| --- | --- | --- | --- | --- | --- |']
    for i in range(0,len(entries),5):
        row=[f"{e['name'].removesuffix('种子')} {e['quantity']}" for e in entries[i:i+5]];row+=['—']*(5-len(row))
        lines.append('| '+str(i//5+1)+' | '+' | '.join(row)+' |')
    return text[:a]+'\n'.join(lines)+'\n\n'+text[b:]

def apply_inventory(manifest_path,observations_path,after_reopen=False):
    # Local file commit lock only; not a desktop scheduler or a retry loop.
    lock_path=ROOT/'data/.inventory-apply.lock'
    lock_path.parent.mkdir(parents=True,exist_ok=True)
    with lock_path.open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('INVENTORY_APPLY_BUSY')
        return _apply_inventory(manifest_path,observations_path,after_reopen)


def _apply_inventory(manifest_path,observations_path,after_reopen=False):
    manifest=json.loads(manifest_path.read_text());observations=json.loads(observations_path.read_text())
    if manifest.get('platform')!='qq' or not all(manifest.get(k) is True for k in ('top_confirmed','bottom_confirmed','warehouse_closed')):raise ValueError('INCOMPLETE_CAPTURE_MANIFEST')
    age=datetime.now(ZoneInfo('Asia/Shanghai'))-datetime.fromisoformat(manifest['captured_at'])
    if not 0<=age.total_seconds()<=3600:raise ValueError('CAPTURE_TOO_OLD_RECAPTURE_REQUIRED')
    for view in [*manifest['views'],manifest['bottom_confirmation']]:
        if digest(Path(view['path']))!=view['sha256']:raise ValueError('CAPTURE_IMAGE_CHANGED')
    if sorted(observations.get('reviewed_views',[]))!=list(range(len(manifest['views']))):raise ValueError('EVERY_VIEW_MUST_BE_REVIEWED')
    catalog_path=ROOT/'data/seed-catalog.json';doc_path=ROOT/'docs/seed-catalog.md';pending=ROOT/'data/hamster-inventory-pending.json'
    if manifest.get('applied_catalog_sha256'):
        if digest(catalog_path)==manifest['applied_catalog_sha256'] and digest(observations_path)==manifest.get('applied_observations_sha256'):return {'status':'inventory_already_applied','manifest':str(manifest_path)}
        raise ValueError('CATALOG_CHANGED_AFTER_APPLY')
    if manifest.get('registration_pending'):
        raise ValueError('SEED_REGISTRATION_INCOMPLETE')
    expected_hash = manifest.get('registered_catalog_sha256', manifest['catalog_sha256_before'])
    if digest(catalog_path)!=expected_hash:raise ValueError('CATALOG_CHANGED_SINCE_CAPTURE')
    if 'registered_seed_names' in manifest:
        if [row['name'] for row in observations['entries']] != manifest['registered_seed_names']:
            raise ValueError('OBSERVATIONS_DIFFER_FROM_REGISTERED_ORDER')
    state=json.loads(pending.read_text()) if pending.exists() else None
    if state and state.get('platform')!='qq':raise ValueError('PENDING_PLATFORM_MISMATCH')
    awaiting_reopen = state and state.get('status') == 'recheck_order_after_reopen'
    if awaiting_reopen:
        same_window = bool(state.get('window') and state['window'] == manifest.get('window'))
        if not after_reopen and not same_window:
            raise ValueError('REOPEN_ORDER_CONFIRMATION_REQUIRED')
        if after_reopen and same_window:
            raise ValueError('REOPEN_REQUIRES_NEW_WAREHOUSE_WINDOW')
    catalog=json.loads(catalog_path.read_text());updated,changes=update_catalog(catalog,observations,manifest['captured_at'])
    document=update_markdown(doc_path.read_text(),observations['entries'],manifest['captured_at'])
    added=[c['name'] for c in changes if c['before']==0 and c['after']>0]
    # Persist the re-open obligation BEFORE quantities become positive. If a
    # later write fails, recapturing must not erase the fact that a new seed arrived.
    if added and not after_reopen:
        names = list(dict.fromkeys((state.get('new_seed_names', []) if awaiting_reopen else []) + added))
        write_json(pending,{'platform':'qq','status':'recheck_order_after_reopen',
                            'new_seed_names':names,'window':manifest.get('window'),'at':now()})
    write_json(catalog_path,updated);doc_path.write_text(document)
    if doc_path.read_text()!=document:raise ValueError('MARKDOWN_READBACK_FAILED')
    if (after_reopen or not (added or awaiting_reopen)) and pending.exists():pending.unlink()
    manifest.update(applied_at=now(),applied_catalog_sha256=digest(catalog_path),applied_observations_sha256=digest(observations_path),changes=changes);write_json(manifest_path,manifest)
    return {'status':'inventory_applied','changes':changes,'entries':len(observations['entries']),
            'total_quantity':sum(e['quantity'] for e in observations['entries']),'pending_remaining':pending.exists()}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('capture','apply','locate','recognize'))
    parser.add_argument('--image',type=Path,help='Saved warehouse screenshot for read-only cell location.')
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--already-open',action='store_true',help='Explicitly start from the verified seed warehouse.')
    parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--observations',type=Path)
    parser.add_argument('--after-reopen',action='store_true',help='Caller confirms capture followed a fresh mini-program open.')
    args=parser.parse_args()
    try:
        if args.action=='locate':
            if args.image is None or args.execute:
                raise ValueError('LOCATE_REQUIRES_IMAGE_WITHOUT_EXECUTE')
            with Image.open(args.image) as image:
                result = {'status': 'warehouse_seed_cells_located', **locate_seed_cells(image)}
        elif args.action=='recognize':
            if args.manifest is None or args.execute:
                raise ValueError('RECOGNIZE_REQUIRES_MANIFEST_WITHOUT_EXECUTE')
            result = recognize_inventory(args.manifest)
        elif not args.execute:
            result = {'status': 'plan_ok_no_input', 'action': args.action}
        elif args.action=='capture':
            folder=args.output_dir or ROOT.parent/'_sandbox'/('qq-inventory-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            result=capture_inventory(folder,args.already_open)
            result.pop('order')
        else:
            if args.manifest is None or args.observations is None:raise ValueError('MANIFEST_AND_OBSERVATIONS_REQUIRED')
            result=apply_inventory(args.manifest,args.observations,args.after_reopen)
        print(json.dumps(result,ensure_ascii=False))
        return 2 if result['status'] == 'warehouse_order_needs_review' else 0
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,FertilizerStop) as exc:
        print(json.dumps({'status':'stopped','action':args.action,'reason':str(exc)},ensure_ascii=False));return 2

if __name__=='__main__':raise SystemExit(main())
