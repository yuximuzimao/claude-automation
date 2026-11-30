"""Home gate boundary tests: no native helper or desktop capture is executed."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import farm_home_check as home
import farm_capture
import farm_fertilize_once


@pytest.mark.parametrize('size',[(43,132),(603,1100),(625,1155),(2560,1440)])
def test_rejects_thumbnail_wrong_platform_and_clipped_image(size):
    result=home.HomeRecognizer().classify(Image.new('RGB',size,'white'))
    assert result['state']=='invalid_image_size'
    assert result['visual_ready'] is False


def test_blank_cannot_pass_as_home():
    r=home.HomeRecognizer().classify(Image.new('RGB',(603,1111),'white'))
    assert r['state']=='loading_or_blank'
    assert r['visual_ready'] is False


def test_scene_sign_absence_is_allowed_but_confirmed_displacement_is_blocked():
    recognizer = home.HomeRecognizer()
    image = Image.new('RGB', (603, 1111), 'white')
    for spec, patch in recognizer.templates:
        if spec['kind'] == 'home':
            image.paste(Image.fromarray(patch), tuple(spec['source_rect'][:2]))
    result = recognizer.classify(image)
    assert result['state'] == 'home'
    assert not result['features']['scene-sign']['matched']
    spec, patch = next((s, p) for s, p in recognizer.templates if s['id'] == 'scene-sign')
    x, y = spec['source_rect'][:2]
    image.paste(Image.fromarray(patch), (x + 5, y))
    result = recognizer.classify(image)
    assert result['state'] == 'scene_misaligned'
    assert result['misaligned'] == ['scene-sign']


def test_update_announcement_requires_the_dismiss_hint():
    recognizer = home.HomeRecognizer()
    with Image.open(ROOT/'assets/ui/home/qq-update-announcement-reference.png') as reference:
        for image in (reference, reference.resize((1206, 2222), Image.Resampling.LANCZOS)):
            result = recognizer.classify(image)
            assert result['state'] == 'update_announcement'
            assert result['visual_ready'] is False
        without_hint = reference.copy()
        without_hint.paste((35, 30, 17), (222, 1026, 381, 1060))
        result = recognizer.classify(without_hint)
        assert result['state'] != 'update_announcement'
        assert result['visual_ready'] is False


def window(x=100):
    return {'state':'window_ready','window_id':20,'pid':30,'owner':'QQ小程序',
            'title':'QQ经典农场','frame':{'x':x,'y':200,'width':603,'height':1111}}


def install_probe(monkeypatch,replies):
    calls=[];replies=iter(replies)
    def run(command,**kwargs):
        calls.append(command)
        payload=next(replies)
        return SimpleNamespace(returncode=0 if payload['state']=='window_ready' else 2,stdout=json.dumps(payload))
    monkeypatch.setattr(home.subprocess,'run',run)
    return calls


@pytest.mark.parametrize('state',['farm_not_found','farm_not_unique','farm_not_frontmost','window_occluded','nonstandard_window','activation_failed'])
def test_bad_window_never_captures_or_classifies(monkeypatch,state):
    install_probe(monkeypatch,[{'state':state}])
    monkeypatch.setattr(farm_capture,'capture_window',lambda *a:pytest.fail('capture must not run'))
    recognizer=Mock()
    with pytest.raises(ValueError,match=state): home.live_check(recognizer,'helper')
    recognizer.classify.assert_not_called()


def test_rejects_window_change_between_capture_and_decision(monkeypatch):
    install_probe(monkeypatch,[window(),window(101)])
    monkeypatch.setattr(farm_capture,'capture_window',lambda *a:SimpleNamespace(rgb=np.zeros((1111,603,3),dtype=np.uint8)))
    recognizer=Mock()
    with pytest.raises(ValueError,match='window_changed'):home.live_check(recognizer,'helper')
    recognizer.classify.assert_not_called()


@pytest.mark.parametrize('visual_ready',[True,False])
def test_prepare_is_explicit_and_requires_visual_acceptance(monkeypatch,visual_ready):
    calls=install_probe(monkeypatch,[window(),window()])
    monkeypatch.setattr(farm_capture,'capture_window',lambda *a:SimpleNamespace(rgb=np.zeros((1111,603,3),dtype=np.uint8)))
    recognizer=Mock();recognizer.classify.return_value={'visual_ready':visual_ready,'state':'home' if visual_ready else 'overlay'}
    r=home.live_check(recognizer,'helper',prepare=True)
    assert calls==[['helper','--prepare'],['helper','--check']]
    assert r['ready_for_input'] is visual_ready


def test_offline_never_sets_live_permission(monkeypatch,tmp_path,capsys):
    image=tmp_path/'image.png';Image.new('RGB',(603,1111)).save(image)
    monkeypatch.setattr(sys,'argv',['home','--image',str(image)])
    monkeypatch.setattr(home.HomeRecognizer,'classify',lambda *a:{'visual_ready':True,'state':'home'})
    monkeypatch.setattr(home.subprocess,'run',lambda *a,**k:pytest.fail('offline must not touch native tools'))
    assert home.main()==0
    assert json.loads(capsys.readouterr().out)['ready_for_input'] is False


@pytest.mark.parametrize(('prepare', 'pre_action', 'next_state'), [
    (False, False, None), (True, False, 'home'), (True, False, 'update_announcement'),
    (True, False, 'scene_misaligned'), (False, True, 'home'),
    (False, True, 'update_announcement'), (False, True, 'scene_misaligned'),
])
def test_update_announcement_click_requires_explicit_mode_and_fresh_home(monkeypatch, prepare, pre_action, next_state):
    dismiss = prepare or pre_action
    calls = install_probe(monkeypatch, [window()] * (5 if dismiss else 2))
    capture = Mock(return_value=SimpleNamespace(rgb=np.zeros((1111,603,3),dtype=np.uint8)))
    monkeypatch.setattr(farm_capture, 'capture_window', capture)
    click = Mock()
    monkeypatch.setattr(farm_fertilize_once, 'click_batch', click)
    recognizer = Mock(config=home.HomeRecognizer().config)
    recognizer.classify.side_effect = [
        {'state': state, 'visual_ready': state == 'home'}
        for state in ('update_announcement', next_state)
    ]
    result = home.live_check(recognizer, 'helper', prepare=prepare, click_helper='click-helper',
                             pre_action=pre_action)
    assert [call[1] for call in calls] == (['--prepare' if prepare else '--check']
                                           + ['--check'] * (4 if dismiss else 1))
    assert result['state'] == (next_state or 'update_announcement')
    assert result['ready_for_input'] is (next_state == 'home')
    assert result['announcement_click_sent'] is dismiss
    assert capture.call_count == (2 if dismiss else 1)
    if dismiss:
        target = {key: value for key, value in window().items() if key != 'state'}
        click.assert_called_once_with('click-helper', '--execute', target,
                                      [{'x': 301, 'y': 1088, 'delay_ms': 800}])
    else:
        click.assert_not_called()


def test_window_change_after_announcement_recognition_prevents_click(monkeypatch):
    install_probe(monkeypatch, [window(), window(), window(101)])
    monkeypatch.setattr(farm_capture, 'capture_window',
                        lambda *a: SimpleNamespace(rgb=np.zeros((1111,603,3),dtype=np.uint8)))
    click = Mock()
    monkeypatch.setattr(farm_fertilize_once, 'click_batch', click)
    recognizer = Mock(config=home.HomeRecognizer().config)
    recognizer.classify.return_value = {'state': 'update_announcement', 'visual_ready': False}
    with pytest.raises(ValueError, match='window_changed_before_announcement_click'):
        home.live_check(recognizer, 'helper', prepare=True)
    click.assert_not_called()


def atlas_image(recognizer, *, title=True, hint=True, blank=True):
    image = Image.new('RGB', (603, 1111), (21, 42, 55))
    omitted = set()
    if not title:
        omitted.add('crop-atlas-upgrade-title')
    if not hint:
        omitted.add('crop-atlas-upgrade-dismiss-hint')
    for spec, patch in recognizer.templates:
        if spec['id'] == 'title' or (spec['kind'] == 'crop_atlas_upgrade' and spec['id'] not in omitted):
            image.paste(Image.fromarray(patch), tuple(spec['source_rect'][:2]))
    if not blank:
        image.putpixel((301, 70), (240, 240, 240))
    return image


@pytest.mark.parametrize(('title', 'hint'), [(True, True), (True, False), (False, True)])
def test_crop_atlas_requires_both_features_on_same_frame(title, hint):
    recognizer = home.HomeRecognizer()
    image = atlas_image(recognizer, title=title, hint=hint)
    result = recognizer.classify(image)
    assert (result['state'] == 'crop_atlas_upgrade') is (title and hint)
    assert not result['visual_ready']
    if title and hint:
        assert result['crop_atlas_dismiss_point_blank']
        retina = image.resize((1206, 2222), Image.Resampling.LANCZOS)
        assert recognizer.classify(retina)['state'] == 'crop_atlas_upgrade'


@pytest.mark.parametrize(('enabled', 'second_state', 'changed'), [
    (False, None, False),
    (True, 'home', False),
    (True, 'crop_atlas_upgrade', False),
    (True, 'update_announcement', False),
    (True, None, True),
])
def test_crop_atlas_click_is_opt_in_once_and_requires_fresh_home(monkeypatch, enabled, second_state, changed):
    replies = [window()] * (5 if enabled else 2)
    if changed:
        replies[-2] = window(101)
    install_probe(monkeypatch, replies)
    capture = Mock(return_value=SimpleNamespace(rgb=np.zeros((1111, 603, 3), dtype=np.uint8)))
    monkeypatch.setattr(farm_capture, 'capture_window', capture)
    click = Mock()
    monkeypatch.setattr(farm_fertilize_once, 'click_batch', click)
    recognizer = Mock(config=home.HomeRecognizer().config)
    recognizer.classify.side_effect = [
        {'state': 'crop_atlas_upgrade', 'visual_ready': False, 'crop_atlas_dismiss_point_blank': True},
        {'state': second_state, 'visual_ready': second_state == 'home'},
    ]
    result = home.live_check(recognizer, 'helper', click_helper='click-helper',
                             dismiss_crop_atlas_upgrade=enabled)
    assert result['state'] == ('error' if changed else second_state or 'crop_atlas_upgrade')
    assert result['ready_for_input'] is (second_state == 'home')
    assert result['crop_atlas_upgrade_click_sent'] is enabled
    assert result['announcement_click_sent'] is False
    if enabled:
        target = {key: value for key, value in window().items() if key != 'state'}
        click.assert_called_once_with('click-helper', '--execute', target,
                                      [{'x': 301, 'y': 70, 'delay_ms': 800}])
    else:
        click.assert_not_called()
    assert capture.call_count == (2 if second_state else 1)


@pytest.mark.parametrize('blank', [False, True])
def test_crop_atlas_rejects_nonblank_point_or_changed_window_before_click(monkeypatch, blank):
    install_probe(monkeypatch, [window(), window(), window(101)])
    recognizer = home.HomeRecognizer()
    image = atlas_image(recognizer, blank=blank)
    monkeypatch.setattr(farm_capture, 'capture_window',
                        lambda *a: SimpleNamespace(rgb=np.asarray(image)))
    click = Mock()
    monkeypatch.setattr(farm_fertilize_once, 'click_batch', click)
    reason = 'window_changed_before' if blank else 'dismiss_point_not_blank'
    with pytest.raises(ValueError, match=reason):
        home.live_check(recognizer, 'helper', dismiss_crop_atlas_upgrade=True)
    click.assert_not_called()
