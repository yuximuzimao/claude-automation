#!/usr/bin/env python3
"""Conservative QQ home recognition. Offline images never authorize live input."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'data/home-recognition.json'
CLICK_HELPER = ROOT / '_sandbox/farm_click_batch'


class HomeRecognizer:
    def __init__(self):
        self.config = json.loads(CONFIG.read_text())
        self.templates = []
        for spec in self.config['templates']:
            with Image.open(ROOT / spec['path']) as source:
                patch = source.crop(spec['source_rect']) if spec.get('crop_from_reference') else source
                self.templates.append((spec, np.asarray(patch.convert('RGB'))))

    def classify(self, image):
        if image.size not in ((603,1111), (1206,2222)):
            return {'visual_ready': False, 'state': 'invalid_image_size', 'size': list(image.size)}
        rgb = np.asarray(image.convert('RGB').resize((603,1111), Image.Resampling.LANCZOS))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        results = {}
        for spec, template in self.templates:
            x0,y0,x1,y1 = spec['roi']
            tgray = cv2.cvtColor(template, cv2.COLOR_RGB2GRAY)
            scores = cv2.matchTemplate(gray[y0:y1,x0:x1],tgray,cv2.TM_CCOEFF_NORMED)
            _,score,_,(x,y) = cv2.minMaxLoc(scores)
            h,w = tgray.shape
            patch = rgb[y0+y:y0+y+h,x0+x:x0+x+w]
            error = float(np.abs(patch.astype(float)-template).mean())
            # NCC alone accepts a darkened page behind a modal; raw color rejects it.
            results[spec['id']] = {'matched':score>=spec.get('threshold',0.90) and error<=24,
                                    'position':[x0+x,y0+y],
                                    'score':round(score,4),'color_error':round(error,2)}
        hits = lambda kind: [s['id'] for s,_ in self.templates if s['kind']==kind and results[s['id']]['matched']]
        misaligned = [s['id'] for s,_ in self.templates if 'alignment_tolerance' in s
                      and results[s['id']]['matched']
                      and max(abs(a-b) for a,b in zip(results[s['id']]['position'],s['source_rect'][:2]))>s['alignment_tolerance']]
        missing = [s['id'] for s,_ in self.templates if s['kind']=='home' and not results[s['id']]['matched']]
        blockers = hits('overlay')
        announcement = [s['id'] for s,_ in self.templates if s['kind']=='update_announcement']
        atlas_title = 'crop-atlas-upgrade-title'
        atlas_recognized = (results['title']['matched'] and results[atlas_title]['matched']
                            and results['crop-atlas-upgrade-dismiss-hint']['matched'])
        if results[atlas_title]['matched']:
            blockers.append(atlas_title)
        if (results['title']['matched'] and announcement
                and all(results[key]['matched'] for key in announcement)):
            state = 'update_announcement'
        elif atlas_recognized:
            state = 'crop_atlas_upgrade'
        elif blockers:
            state = 'overlay'
        elif hits('friend'):
            state = 'friend_farm'
        elif hits('non_home'):
            state = 'non_home'
        elif misaligned:
            state = 'scene_misaligned'
        elif not missing:
            state = 'home'
        elif float(np.mean(np.min(rgb[40:],axis=2)>240)) > .96:
            state = 'loading_or_blank'
        else:
            state = 'unknown_or_non_home'
        result = {'visual_ready':state=='home','state':state,'missing_home_features':missing,
                  'blockers':blockers,'misaligned':misaligned,'features':results}
        if state == 'crop_atlas_upgrade':
            x, y = self.config['crop_atlas_upgrade_dismiss_point']
            blank = rgb[y-7:y+8, x-7:x+8]
            result['crop_atlas_dismiss_point_blank'] = bool(np.ptp(blank, axis=(0, 1)).max() <= 28)
        return result


def probe_window(helper, mode='--check'):
    p = subprocess.run([str(helper), mode], capture_output=True, text=True, timeout=10)
    result = json.loads(p.stdout)
    if p.returncode or result.get('state') != 'window_ready':
        raise ValueError(result.get('state', 'window_probe_failed'))
    return result


def live_check(recognizer, helper, prepare=False, click_helper=CLICK_HELPER, *, pre_action=False,
               dismiss_crop_atlas_upgrade=False):
    from farm_capture import capture_window
    from farm_geometry import WindowFrame
    before = probe_window(helper, '--prepare' if prepare else '--check')
    frame = WindowFrame(before['owner'],before['title'],**before['frame'])
    layout = json.loads((ROOT/'data/ui-layout.json').read_text())
    def check_identity(reason):
        if probe_window(helper) != before:
            raise ValueError(reason)

    def classify_capture():
        capture = capture_window(frame,'qq',layout)
        check_identity('window_changed_during_capture')
        return recognizer.classify(Image.fromarray(capture.rgb))

    result = classify_capture()
    announcement_click_sent = False
    crop_atlas_upgrade_click_sent = False
    if (prepare or pre_action) and result['state'] == 'update_announcement':
        from farm_fertilize_once import FertilizerStop, click_batch
        x, y = recognizer.config['update_announcement_dismiss_point']
        target = {key: before[key] for key in ('window_id', 'pid', 'owner', 'title', 'frame')}
        check_identity('window_changed_before_announcement_click')
        try:
            click_batch(click_helper, '--execute', target, [{'x': x, 'y': y, 'delay_ms': 800}])
        except (FertilizerStop, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
            raise ValueError(f'update_announcement_click_failed: {exc}') from exc
        announcement_click_sent = True
        check_identity('window_changed_after_announcement_click')
        result = classify_capture()
    elif dismiss_crop_atlas_upgrade and result['state'] == 'crop_atlas_upgrade':
        if not result['crop_atlas_dismiss_point_blank']:
            raise ValueError('crop_atlas_upgrade_dismiss_point_not_blank')
        from farm_fertilize_once import FertilizerStop, click_batch
        x, y = recognizer.config['crop_atlas_upgrade_dismiss_point']
        target = {key: before[key] for key in ('window_id', 'pid', 'owner', 'title', 'frame')}
        check_identity('window_changed_before_crop_atlas_upgrade_click')
        try:
            click_batch(click_helper, '--execute', target, [{'x': x, 'y': y, 'delay_ms': 800}])
        except (FertilizerStop, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
            raise ValueError(f'crop_atlas_upgrade_click_failed: {exc}') from exc
        crop_atlas_upgrade_click_sent = True
        try:
            check_identity('window_changed_after_crop_atlas_upgrade_click')
            result = classify_capture()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            result = {'state': 'error', 'visual_ready': False, 'reason': str(exc)}
    return {'mode':'live','ready_for_input':result['visual_ready'],
            'announcement_click_sent':announcement_click_sent,
            'crop_atlas_upgrade_click_sent':crop_atlas_upgrade_click_sent,**result}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--image',type=Path)
    mode.add_argument('--live',action='store_true',help='Read current window and capture once; no game input.')
    phase=parser.add_mutually_exclusive_group()
    phase.add_argument('--prepare',action='store_true',
                        help='Activate the existing farm, wait 5 seconds and dismiss a recognized update announcement once.')
    phase.add_argument('--pre-action',action='store_true',
                       help='Check the already-front farm without startup wait; dismiss a recognized update announcement once.')
    phase.add_argument('--dismiss-crop-atlas-upgrade', action='store_true',
                       help='Allow one guarded click on the recognized QQ crop atlas upgrade overlay.')
    parser.add_argument('--window-helper',type=Path,default=ROOT/'_sandbox/farm_home_window')
    parser.add_argument('--click-helper',type=Path,default=CLICK_HELPER)
    args=parser.parse_args()
    if (args.prepare or args.pre_action or args.dismiss_crop_atlas_upgrade) and not args.live:
        parser.error('--prepare, --pre-action and --dismiss-crop-atlas-upgrade require --live')
    try:
        recognizer=HomeRecognizer()
        if args.live:
            result=live_check(recognizer,args.window_helper,args.prepare,args.click_helper,pre_action=args.pre_action,
                              dismiss_crop_atlas_upgrade=args.dismiss_crop_atlas_upgrade)
        else:
            with Image.open(args.image) as im:
                result={'mode':'offline','ready_for_input':False,**recognizer.classify(im)}
        print(json.dumps(result,ensure_ascii=False))
        return 0 if result['visual_ready'] else 2
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({'mode':'live' if args.live else 'offline','ready_for_input':False,
                          'visual_ready':False,'state':'error','reason':str(exc)}))
        return 2


if __name__=='__main__':
    raise SystemExit(main())
