#!/usr/bin/env python3
"""Sell QQ fruit on two warehouse tabs and read exact balances with local Vision OCR."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image

from farm_capture import capture_window
from farm_daily_clicks import farm_target, find_point
from farm_fertilize_once import FertilizerStop
from farm_home_check import HomeRecognizer
from farm_inventory import click_point
from farm_process import ActionCancelled, ActionCleanupError, MANAGED_ENV, run_action

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / '_sandbox'
SIZE = (603, 1111)
COIN_ICON = (479, 134)
TAB_COLORS = ((235, 164, 81), (188, 114, 72))
CURRENCY_PANEL = (380, 199, 598, 497)
SELECTED_ITEMS = (165, 770, 275, 820)
TOTAL_INCOME = (175, 865, 265, 915)
CANCEL_BUTTON = (130, 970, 240, 1020)
CONFIRM_BUTTON = (365, 970, 475, 1020)
BATCH_LOCK_BUTTON = (475, 240, 580, 280)
ACTION_ERRORS = (OSError, ValueError, KeyError, TypeError, FertilizerStop, subprocess.SubprocessError)


def load(name):
    return json.loads((ROOT / 'data' / name).read_text())


def ocr(image, path, rect=None, scale=1):
    if rect:
        image = image.crop(rect)
    if scale != 1:
        image = image.resize((image.width * scale, image.height * scale), Image.Resampling.LANCZOS)
    image.save(path)
    output = subprocess.check_output([HELPERS / 'farm_ocr', path], text=True, timeout=15)
    lines = json.loads(output)
    if not isinstance(lines, list):
        raise ValueError('INVALID_OCR_RESULT')
    return lines


def in_rect(row, rect):
    x, y = (row['x'] * SIZE[0], row['y'] * SIZE[1])
    left, top, right, bottom = rect
    return left <= x <= right and top <= y <= bottom


def label(lines, text, rect, *, required=True):
    matches = [line for line in lines if line['text'].strip() == text and in_rect(line, rect)]
    if len(matches) == 1 and matches[0]['confidence'] >= .45:
        return matches[0]
    if matches or required:
        raise ValueError(f'OCR_LABEL_UNCONFIRMED: {text}')
    return None


def warehouse_page(image, lines):
    label(lines, '仓库', (235, 100, 375, 155))
    colors = [np.asarray(image.getpixel((x, 185)), dtype=int) for x in (38, 178)]
    selected, inactive = (np.asarray(color) for color in TAB_COLORS)
    for index, name in enumerate(('fruit', 'super-fruit')):
        if (np.max(np.abs(colors[index] - selected)) <= 16
                and np.max(np.abs(colors[1-index] - inactive)) <= 16):
            return name
    raise ValueError('WAREHOUSE_FRUIT_TAB_NOT_CONFIRMED')


def sale_confirmation(lines):
    # The batch-sale controls occupy the lower part of the warehouse itself.
    try:
        label(lines, '已勾选', SELECTED_ITEMS)
        label(lines, '总收入：', TOTAL_INCOME)
        label(lines, '取消', CANCEL_BUTTON)
        confirm = label(lines, '确认', CONFIRM_BUTTON)
    except ValueError as exc:
        raise ValueError(f'SALE_CONFIRMATION_NOT_CONFIRMED: {exc}') from exc
    return round(confirm['x'] * SIZE[0]), round(confirm['y'] * SIZE[1])


def require_warehouse_idle(image, lines, tab):
    if warehouse_page(image, lines) != tab:
        raise ValueError(f'WAREHOUSE_WRONG_TAB: {tab}')
    label(lines, '批量锁定', BATCH_LOCK_BUTTON)
    if (label(lines, '取消', CANCEL_BUTTON, required=False)
            or label(lines, '确认', CONFIRM_BUTTON, required=False)):
        raise ValueError('WAREHOUSE_STILL_IN_CONFIRMATION')


def read_level(image, path):
    lines = ocr(image, path, (146, 152, 177, 174), scale=4)
    if len(lines) != 1 or lines[0]['confidence'] < .45 or not re.fullmatch(r'[1-9][0-9]{0,2}', lines[0]['text']):
        raise ValueError('FARM_LEVEL_OCR_UNCONFIRMED')
    return int(lines[0]['text'])


def exact_balance(matches, name):
    if len(matches) != 1 or matches[0]['confidence'] < .45:
        raise ValueError(f'CURRENCY_OCR_UNCONFIRMED: {name}')
    value = matches[0]['text'].strip()
    if not re.fullmatch(r'0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+', value):
        raise ValueError(f'CURRENCY_OCR_NOT_EXACT: {name}')
    return int(value.replace(',', ''))


def read_balances(lines, *, read_crop=None):
    label(lines, '货币总览', (430, 202, 562, 242))
    # Validate the corresponding row labels before taking their exact numeric lines.
    for text, region in [('金币', (430, 254, 487, 282)), ('金豆豆', (430, 315, 502, 340))]:
        matches = [line for line in lines if in_rect(line, region) and line['text'].strip() == text]
        if len(matches) != 1:
            raise ValueError(f'CURRENCY_ROW_NOT_CONFIRMED: {text}')
    balances = {}
    for key, name, region in [('coins', '金币', (430, 283, 587, 315)),
                              ('gold_beans', '金豆豆', (430, 340, 587, 373))]:
        matches = [line for line in lines if in_rect(line, region)]
        try:
            balances[key] = exact_balance(matches, name)
        except ValueError:
            if read_crop is None:
                raise
            # Full-window Vision OCR can attach stray punctuation to a value.
            balances[key] = exact_balance(read_crop(region), name)
    return balances


def eligible_plots(level, coins, gold_beans, layout, reference):
    grades = layout['platforms']['qq']['land_grades']
    targets = ('normal', 'red', 'black', 'gold', 'purple', 'blue')
    by_plot = {entry['plot']: entry['upgrades'] for entry in reference['land_upgrades']}
    observed = {}
    for grade in targets:
        for u, v in grades.get(f'{grade}_cells', []):
            if not (0 <= u < 6 and 0 <= v < 4) or (plot := 4 * u + v + 1) in observed:
                raise ValueError('QQ_LAND_GRADE_MAP_INVALID')
            observed[plot] = grade
    if set(observed) != set(by_plot) or set(observed) != set(range(1, 25)):
        raise ValueError('QQ_LAND_GRADE_MAP_INCOMPLETE')
    if any(grade not in ('gold', 'purple', 'blue') for grade in observed.values()):
        raise ValueError('QQ_LAND_GRADE_UPGRADE_ORDER_UNSUPPORTED')

    eligible = []
    # For each upgrade tier, level and currency requirements rise with plot number.
    # Therefore only the lowest-numbered current plot in each tier can be the next candidate.
    for grade, next_grade in (('gold', 'purple'), ('purple', 'blue')):
        candidates = [plot for plot, current in observed.items() if current == grade]
        if not candidates:
            continue
        plot = min(candidates)
        cost = by_plot[plot][next_grade]
        if (level >= cost['required_level'] and coins >= cost['coins']
                and gold_beans >= (cost['gold_beans'] or 0)):
            eligible.append({'plot': plot, 'from': grade, 'to': next_grade, **cost})
    return eligible


def capture_checked(layout):
    def probe():
        payload = subprocess.check_output([HELPERS / 'farm_home_window', '--check'], text=True, timeout=10)
        state = json.loads(payload)
        if state['state'] != 'window_ready':
            raise ValueError(state['state'])
        return state

    before = probe()
    frame, target = farm_target(HELPERS / 'farm_window_registry', 'qq', layout)
    if any(target[key] != before[key] for key in ('window_id', 'pid', 'title', 'owner', 'frame')):
        raise ValueError('FARM_WINDOW_IDENTITY_MISMATCH')
    image = capture_window(frame, 'qq', layout)
    if probe() != before:
        raise ValueError('FARM_WINDOW_CHANGED_DURING_CAPTURE')
    return Image.fromarray(image.rgb).resize(SIZE, Image.Resampling.LANCZOS), target


def write_audit(path, audit):
    temp = path.with_suffix('.tmp')
    try:
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(audit, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def operate(args, audit, audit_file):
    def checkpoint(**changes):
        write_audit(audit_file, audit | changes)
        audit.update(changes)

    layout = load('ui-layout.json')
    reference = load('farm-planning-reference.json')
    fixed = load('ui-anchors.json')['fixed_points']
    warehouse = fixed['scenes']['warehouse']['points']
    recognizer = HomeRecognizer()
    if not os.access(HELPERS / 'farm_ocr', os.X_OK):
        raise ValueError('FARM_OCR_HELPER_MISSING')
    eligible_plots(0, 0, 0, layout, reference)
    with TemporaryDirectory(prefix='farm-sale-ocr-') as directory:
        path = Path(directory) / 'current.png'
        screen, target = capture_checked(layout)
        if not recognizer.classify(screen)['visual_ready']:
            raise ValueError('FARM_HOME_NOT_READY')
        # Verify the level OCR works on this window before changing inventory.
        checkpoint(stage='read_home_level_ocr')
        try:
            read_level(screen, path)
        except ACTION_ERRORS as exc:
            checkpoint(ocr_error=str(exc))
            raise
        if not args.balances_only:
            checkpoint(stage='open_warehouse')
            click_point(target, find_point(fixed['home']['points'], 'qq', 'warehouse'))
            screen, target = capture_checked(layout)
            lines = ocr(screen, path)
            if warehouse_page(screen, lines) != 'fruit':
                checkpoint(stage='select_fruit')
                click_point(target, find_point(warehouse, 'qq', 'fruit'))
                screen, target = capture_checked(layout)
                lines = ocr(screen, path)
            for tab in ('fruit', 'super-fruit'):
                checkpoint(stage=tab, tabs=audit['tabs'] | {tab: 'checking'})
                require_warehouse_idle(screen, lines, tab)
                x, y = find_point(warehouse, 'qq', 'sell-all')
                sell = label(lines, '批量出售', (x - 125, y - 125, 590, 1085), required=False)
                if sell and not args.preview:
                    checkpoint(stage=f'{tab}_open_confirmation',
                               tabs=audit['tabs'] | {tab: 'sale_dialog_open_attempted'})
                    click_point(target, (round(sell['x'] * SIZE[0]), round(sell['y'] * SIZE[1])))
                    checkpoint(stage=f'{tab}_read_confirmation')
                    screen, target = capture_checked(layout)
                    try:
                        lines = ocr(screen, path)
                        if warehouse_page(screen, lines) != tab:
                            raise ValueError(f'WAREHOUSE_WRONG_TAB: {tab}')
                        confirm = sale_confirmation(lines)
                    except ACTION_ERRORS:
                        sample = audit_file.with_name(f'{tab}-unrecognized-dialog.png')
                        screen.save(sample)
                        checkpoint(dialog_sample=str(sample))
                        raise
                    checkpoint(stage=f'{tab}_confirm_sale', confirmation_attempted=tab,
                               tabs=audit['tabs'] | {tab: 'confirmation_attempted'})
                    click_point(target, confirm)
                    checkpoint(stage=f'{tab}_verify_return')
                    screen, target = capture_checked(layout)
                    lines = ocr(screen, path)
                    require_warehouse_idle(screen, lines, tab)
                    checkpoint(tabs=audit['tabs'] | {tab: 'confirmed_and_returned'})
                else:
                    checkpoint(tabs=audit['tabs'] | {tab: 'sale_button_seen' if sell else 'sale_button_absent'})
                if tab == 'fruit':
                    checkpoint(stage='select_super_fruit')
                    click_point(target, find_point(warehouse, 'qq', 'super-fruit'))
                    screen, target = capture_checked(layout)
                    lines = ocr(screen, path)
            checkpoint(stage='close_warehouse')
            click_point(target, find_point(warehouse, 'qq', 'close'))
            screen, target = capture_checked(layout)
            if not recognizer.classify(screen)['visual_ready']:
                raise ValueError('WAREHOUSE_CLOSE_NOT_HOME')

        checkpoint(stage='open_currency_overview', currency_close='not_attempted')
        click_point(target, COIN_ICON)
        screen, target = capture_checked(layout)
        checkpoint(stage='read_currency_ocr')
        panel_confirmed = False
        read_error = None
        try:
            lines = ocr(screen, path)
            label(lines, '货币总览', CURRENCY_PANEL)
            panel_confirmed = True
            balance = read_balances(lines, read_crop=lambda region: ocr(screen, path, region, scale=2))
            level = read_level(screen, path)
        except ACTION_ERRORS as exc:
            read_error = exc
            checkpoint(ocr_error=str(exc))
        else:
            checkpoint(level=level, **balance,
                       observed_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'))

        if panel_confirmed:
            checkpoint(stage='read_currency_ocr' if read_error else 'close_currency_overview',
                       currency_close='attempted')
            try:
                click_point(target, COIN_ICON)
                screen, _ = capture_checked(layout)
                if not recognizer.classify(screen)['visual_ready']:
                    raise ValueError('CURRENCY_CLOSE_NOT_HOME')
            except ACTION_ERRORS as exc:
                checkpoint(currency_close='failed', close_error=str(exc))
                if read_error is None:
                    raise
            else:
                checkpoint(currency_close='verified_home')
        if read_error is not None:
            raise read_error
        checkpoint(stage='complete', eligible_plots=eligible_plots(
            level, **balance, layout=layout, reference=reference))


def new_audit_file():
    return Path(mkdtemp(dir=ROOT.parent / '_sandbox', prefix='qq-farm-sale-run-')) / 'audit.json'


def report(audit_file, audit, status, **details):
    receipt = {**audit, 'status': status, **details}
    if audit_file is not None:
        receipt['audit_file'] = str(audit_file)
        try:
            write_audit(audit_file, receipt)
        except OSError as exc:
            receipt.update(status='stopped', audit_write_error=str(exc))
    print(json.dumps(receipt, ensure_ascii=False))
    return 2 if receipt['status'] == 'stopped' else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--execute', action='store_true', help='Allow batch-sale confirmation.')
    mode.add_argument('--preview', action='store_true', help='Inspect tabs and balances without selling.')
    mode.add_argument('--balances-only', action='store_true', help='Read balances and level without opening the warehouse.')
    parser.add_argument('--audit-file', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not any((args.execute, args.preview, args.balances_only)):
        print(json.dumps({'status': 'plan_ok_no_click'}))
        return 0

    audit = {'status': 'in_progress', 'stage': 'preflight', 'tabs': {}}
    audit_file = args.audit_file
    try:
        if audit_file is None:
            audit_file = new_audit_file()
        write_audit(audit_file, audit)
        operate(args, audit, audit_file)
    except ACTION_ERRORS as exc:
        return report(audit_file, audit, 'stopped', reason=str(exc))
    return report(audit_file, audit, 'sale_complete' if args.execute else 'inspection_complete')


def run_sale_process():
    audit_file = None
    audit = {'stage': 'preflight', 'tabs': {}}
    details = {}
    try:
        audit_file = new_audit_file()
        write_audit(audit_file, audit | {'status': 'in_progress'})
        result = run_action([sys.executable, __file__, *sys.argv[1:], '--audit-file', str(audit_file)],
                            timeout=120)
        if result.returncode and not result.stdout.strip():
            print(result.stderr, end='', file=sys.stderr)
            raise subprocess.CalledProcessError(result.returncode, result.args)
    except (ActionCancelled, ActionCleanupError, OSError, subprocess.SubprocessError) as exc:
        if audit_file is not None:
            try:
                snapshot = json.loads(audit_file.read_text())
                if not isinstance(snapshot, dict):
                    raise ValueError('INVALID_SALE_AUDIT')
                audit = snapshot
            except (OSError, ValueError) as read_error:
                details['audit_readback_error'] = str(read_error)
        reason = str(exc)
        if isinstance(exc, ActionCleanupError):
            details['cleanup_error'] = reason
            reason = audit.get('reason') or reason
        return report(audit_file, audit, 'stopped', reason=reason, **details)
    print(result.stdout, end='')
    print(result.stderr, end='', file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    if os.environ.get(MANAGED_ENV) == '1' or len(sys.argv) == 1 or '--help' in sys.argv or '-h' in sys.argv:
        raise SystemExit(main())
    raise SystemExit(run_sale_process())
