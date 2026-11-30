from pathlib import Path
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import farm_sell_crops as farm


def line(text, x, y, confidence=1):
    return {'text': text, 'confidence': confidence, 'x': x / 603, 'y': y / 1111}


def confirmation_lines():
    return [line('已勾选', 224, 793), line('总收入：', 233, 889),
            line('取消', 181, 996), line('确认', 419, 995)]


def test_sale_confirmation_requires_all_four_warehouse_panel_labels():
    lines = confirmation_lines()
    for index in range(len(lines)):
        with pytest.raises(ValueError, match='SALE_CONFIRMATION'):
            farm.sale_confirmation(lines[:index] + lines[index + 1:])
    with pytest.raises(ValueError, match='SALE_CONFIRMATION'):
        farm.sale_confirmation([*lines, line('确认', 390, 995)])
    with pytest.raises(ValueError, match='SALE_CONFIRMATION'):
        farm.sale_confirmation([*lines[:3], line('确认', 419, 600)])
    assert farm.sale_confirmation(lines) == (419, 995)


def test_currency_requires_full_balances_from_the_overview_rows():
    lines = [line('货币总览', 495, 223), line('金币', 452, 272),
             line('274,617,434', 502, 296), line('金豆豆', 462, 329),
             line('33,778', 471, 352), line('2.7亿', 550, 133)]
    assert farm.read_balances(lines) == {'coins': 274617434, 'gold_beans': 33778}
    lines[2]['text'] = '2.7亿'
    with pytest.raises(ValueError, match='CURRENCY_OCR_NOT_EXACT'):
        farm.read_balances(lines)


def test_balance_rereads_only_unconfirmed_number_and_still_requires_exact_digits():
    lines = [line('货币总览', 495, 223), line('金币', 452, 272),
             line('288,968,188', 502, 296), line('金豆豆', 462, 329),
             line('34,330.', 471, 352)]
    crops = []

    def read_crop(region):
        crops.append(region)
        return [{'text': '34,330', 'confidence': 0.5, 'x': 0.23, 'y': 0.52}]

    assert farm.read_balances(lines, read_crop=read_crop) == {'coins': 288968188, 'gold_beans': 34330}
    assert crops == [(430, 340, 587, 373)]
    with pytest.raises(ValueError, match='CURRENCY_OCR_NOT_EXACT: 金豆豆'):
        farm.read_balances(lines, read_crop=lambda _: [{'text': '3.4万', 'confidence': 1}])


@pytest.mark.parametrize('close_fails', [False, True])
def test_currency_ocr_failure_keeps_own_stage_and_close_result(monkeypatch, capsys, tmp_path, close_fails):
    monkeypatch.setattr(sys, 'argv', ['sale', '--balances-only'])
    environment = iter(['home', 'currency', 'covered' if close_fails else 'home'])
    monkeypatch.setattr(farm, 'capture_checked', lambda _: (next(environment), {}))
    monkeypatch.setattr(farm, 'HomeRecognizer', lambda: SimpleNamespace(
        classify=lambda frame: {'visual_ready': frame == 'home'}))
    monkeypatch.setattr(farm.os, 'access', lambda *_: True)
    monkeypatch.setattr(farm, 'click_point', lambda *_: None)
    monkeypatch.setattr(farm, 'ocr', lambda *_: [line('货币总览', 495, 223)])
    monkeypatch.setattr(farm, 'read_level', lambda *_: 113)
    monkeypatch.setattr(farm, 'mkdtemp', lambda **_: str(tmp_path), raising=False)
    assert farm.main() == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['stage'] == 'read_currency_ocr'
    assert receipt['ocr_error'] == receipt['reason'] == 'CURRENCY_ROW_NOT_CONFIRMED: 金币'
    assert receipt['currency_close'] == ('failed' if close_fails else 'verified_home')
    assert receipt.get('close_error') == ('CURRENCY_CLOSE_NOT_HOME' if close_fails else None)


@pytest.mark.parametrize('exception', [
    subprocess.TimeoutExpired('sale', 120),
    farm.ActionCancelled('ACTION_CANCELLED_SIGNAL_15'),
])
def test_outer_stop_reads_last_attempt_and_both_pages(monkeypatch, capsys, tmp_path, exception):
    monkeypatch.setattr(farm, 'mkdtemp', lambda **_: str(tmp_path), raising=False)
    monkeypatch.setattr(sys, 'argv', ['sale', '--execute'])

    def stopped(argv, *, timeout):
        audit_file = Path(argv[argv.index('--audit-file') + 1])
        audit_file.write_text(json.dumps({
            'stage': 'super-fruit_confirm_sale',
            'tabs': {'fruit': 'confirmed_and_returned', 'super-fruit': 'confirmation_attempted'},
            'confirmation_attempted': 'super-fruit',
        }))
        assert timeout == 120
        raise exception

    monkeypatch.setattr(farm, 'run_action', stopped)
    assert farm.run_sale_process() == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['status'] == 'stopped'
    assert receipt['tabs'] == {'fruit': 'confirmed_and_returned', 'super-fruit': 'confirmation_attempted'}
    assert receipt['confirmation_attempted'] == 'super-fruit'
    assert json.loads(Path(receipt['audit_file']).read_text()) == receipt


def test_cleanup_error_does_not_overwrite_child_failure(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(farm, 'mkdtemp', lambda **_: str(tmp_path))
    monkeypatch.setattr(sys, 'argv', ['sale', '--execute'])

    def stopped(argv, *, timeout):
        audit_file = Path(argv[argv.index('--audit-file') + 1])
        farm.write_audit(audit_file, {
            'status': 'stopped', 'stage': 'fruit_read_confirmation',
            'tabs': {'fruit': 'sale_dialog_open_attempted'},
            'reason': 'SALE_CONFIRMATION_NOT_CONFIRMED',
        })
        raise farm.ActionCleanupError('INPUT_RELEASE_FAILED')

    monkeypatch.setattr(farm, 'run_action', stopped)
    assert farm.run_sale_process() == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['stage'] == 'fruit_read_confirmation'
    assert receipt['reason'] == 'SALE_CONFIRMATION_NOT_CONFIRMED'
    assert receipt['cleanup_error'] == 'INPUT_RELEASE_FAILED'
    assert json.loads(Path(receipt['audit_file']).read_text()) == receipt

def test_upgrade_thresholds_are_monotonic_by_plot_for_purple_and_blue():
    reference = farm.load('farm-planning-reference.json')
    plots = sorted(reference['land_upgrades'], key=lambda entry: entry['plot'])
    for target in ('purple', 'blue'):
        previous = None
        for entry in plots:
            cost = entry['upgrades'][target]
            current = (cost['required_level'], cost['coins'], cost['gold_beans'] or 0)
            if previous is not None:
                assert all(before <= after for before, after in zip(previous, current))
            previous = current


def test_upgrade_check_uses_only_the_lowest_plot_in_each_current_grade():
    layout = farm.load('ui-layout.json')
    reference = farm.load('farm-planning-reference.json')
    purple = [[0, 0], [0, 1]]  # plots 1 and 2: next grade is blue
    gold = [[2, 1], [2, 2]]    # plots 10 and 11: next grade is purple
    selected = set(map(tuple, purple + gold))
    layout['platforms']['qq']['land_grades'] = {
        'purple_cells': purple,
        'gold_cells': gold,
        'blue_cells': [[u, v] for u in range(6) for v in range(4) if (u, v) not in selected],
    }
    assert [plot['plot'] for plot in farm.eligible_plots(
        200, 10_000_000_000, 10_000_000, layout, reference
    )] == [10, 1]


def test_upgrade_candidate_still_requires_all_three_thresholds():
    layout = farm.load('ui-layout.json')
    reference = farm.load('farm-planning-reference.json')
    gold = [[1, 3], [2, 0]]  # plots 8 and 9
    layout['platforms']['qq']['land_grades'] = {
        'gold_cells': gold,
        'blue_cells': [[u, v] for u in range(6) for v in range(4) if [u, v] not in gold],
    }
    assert [plot['plot'] for plot in farm.eligible_plots(111, 190000000, 1760, layout, reference)] == [8]
    for level, coins, beans in [(110, 190000000, 1760), (111, 189999999, 1760), (111, 190000000, 1759)]:
        assert farm.eligible_plots(level, coins, beans, layout, reference) == []
    # Plot 9 also meets the supplied balance, but only plot 8 is checked.
    assert [plot['plot'] for plot in farm.eligible_plots(114, 274617434, 33778, layout, reference)] == [8]


def test_live_qq_map_after_plot10_upgrade_uses_plot11_and_plot1_candidates():
    layout = farm.load('ui-layout.json')
    reference = farm.load('farm-planning-reference.json')
    grades = layout['platforms']['qq']['land_grades']
    assert len(grades['purple_cells']) == 10
    assert len(grades['gold_cells']) == 14
    assert farm.eligible_plots(117, 314335684, 14268, layout, reference) == []
    assert [plot['plot'] for plot in farm.eligible_plots(
        125, 10_000_000_000, 10_000_000, layout, reference
    )] == [11, 1]


def test_both_tabs_persist_attempt_before_click_and_return_before_next_tab(monkeypatch, tmp_path):
    screen = iter(('home', 'fruit', 'dialog', 'fruit', 'super-fruit',
                   'dialog', 'super-fruit', 'home', 'currency', 'home'))
    monkeypatch.setattr(farm, 'capture_checked', lambda layout: (next(screen), {}))
    monkeypatch.setattr(farm, 'HomeRecognizer', lambda: SimpleNamespace(
        classify=lambda frame: {'visual_ready': frame == 'home'}))
    monkeypatch.setattr(farm, 'read_level', lambda image, path: 113)
    monkeypatch.setattr(farm, 'warehouse_page',
                        lambda image, lines: next(dialogs) if image == 'dialog' else image)
    monkeypatch.setattr(farm.os, 'access', lambda path, mode: True)
    dialogs = iter(('fruit', 'super-fruit'))
    lock = line('批量锁定', 525, 260)
    label_sets = {
        'fruit': [lock, line('批量出售', 420, 1027)],
        'super-fruit': [lock, line('批量出售', 422, 1027)],
        'dialog': confirmation_lines(),
        'currency': [line('货币总览', 495, 223), line('金币', 452, 272),
                     line('274,617,434', 502, 296), line('金豆豆', 462, 329),
                     line('33,778', 471, 352)],
    }
    monkeypatch.setattr(farm, 'ocr', lambda image, path: label_sets[image])
    audit_file = tmp_path / 'audit.json'
    clicks = []

    def click(target, point):
        clicks.append(tuple(point))
        if point == (419, 995):
            tab = 'fruit' if clicks.count(point) == 1 else 'super-fruit'
            snapshot = json.loads(audit_file.read_text())
            assert snapshot['confirmation_attempted'] == tab
            assert snapshot['tabs'][tab] == 'confirmation_attempted'
            if tab == 'super-fruit':
                assert snapshot['tabs']['fruit'] == 'confirmed_and_returned'

    monkeypatch.setattr(farm, 'click_point', click)

    audit = {'stage': 'preflight', 'tabs': {}}
    farm.operate(SimpleNamespace(balances_only=False, preview=False), audit, audit_file)

    assert clicks[1:] == [(420, 1027), (419, 995), (231, 199), (422, 1027),
                          (419, 995), (568, 118), farm.COIN_ICON, farm.COIN_ICON]
    assert audit['tabs'] == {'fruit': 'confirmed_and_returned', 'super-fruit': 'confirmed_and_returned'}
    assert audit['level'] == 113 and audit['currency_close'] == 'verified_home'
    assert json.loads(audit_file.read_text()) == audit
