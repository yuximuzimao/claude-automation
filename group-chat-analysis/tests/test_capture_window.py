import hashlib
import json
import random
import tempfile
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.app import run_capture_window as window


class CaptureWindowTests(unittest.TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.root = Path(ctx.enter_context(tempfile.TemporaryDirectory()))
        self.days = self.root / "runtime/history-days"
        self.logdir = self.root / "runtime/diagnostics/test"
        self.after = date(2026, 10, 25)
        self.first = self.after + timedelta(days=1)
        self.last = self.first + timedelta(days=1)
        self.until = datetime.now(timezone.utc) + timedelta(minutes=10)
        ctx.enter_context(patch.object(window, "ROOT", self.root))
        ctx.enter_context(patch.object(window, "DAYS", self.days))
        (self.root / "config").mkdir()
        (self.root / "config/local.json").write_text('{"scroll_pixels":630,"groups":["fixture"]}')
        self.finish_day(self.after)

    def finish_day(self, day):
        root = self.days / str(day)
        batch = f"history-{day:%Y%m%d}-full"
        raw = root / "raw" / batch / window.GROUP
        raw.mkdir(parents=True)
        (raw / "page-000000.json").write_text("{}")
        (root / "state").mkdir(exist_ok=True)
        window.write(root / "state/batch-state.json", dict(batch_id=batch, next_page_index=1,
                     status="completed", pending_capture=None,
                     groups={window.GROUP: dict(capture_complete=True, last_page_index=0)}))
        (root / "messages").mkdir()
        (root / "messages/messages.jsonl").write_text(json.dumps(
            dict(batch_id=batch, group_key=window.GROUP, sequence=0, message_date=str(day)))+"\n")
        (root / "inbox").mkdir()
        (root / "inbox/current.md").write_text(f"# inbox\n\nbatch_id: {batch}\nmessage_count: 1\n")

    def test_skips_prior_verified_day_and_resumes_at_first_incomplete(self):
        self.finish_day(self.first)
        calls = []
        def succeed(day, logdir, deadline, config):
            calls.append(day)
            self.finish_day(day)
            return dict(pages=1, messages=1)
        with patch.object(window, "queue_busy", return_value=False), patch.object(window, "capture_day", side_effect=succeed):
            window.run(self.after, self.last, self.until, self.logdir)
            window.run(self.after, self.last, self.until, self.logdir)
        self.assertEqual(calls, [self.last])
        report = window.read(self.logdir / "window.json")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(list(report["completed"]), [str(self.last)])

    def test_queue_and_cutoff_make_no_desktop_call(self):
        with patch.object(window, "queue_busy", return_value=True), patch.object(window, "capture_day") as child:
            with self.assertRaisesRegex(RuntimeError, "queue"):
                window.run(self.after, self.first, self.until, self.logdir)
            self.assertEqual(window.read(self.logdir / "window.json")["status"], "stopped")
            window.run(self.after, self.first, datetime.now(timezone.utc)+timedelta(seconds=15), self.logdir.parent/"cutoff")
            child.assert_not_called()
        self.assertEqual(window.read(self.logdir.parent/"cutoff/window.json")["status"], "cutoff")

    def test_never_launches_early(self):
        with patch.object(window, "capture_day") as child, self.assertRaisesRegex(ValueError, "not opened"):
            window.run(self.after, self.first, self.until, self.logdir,
                       not_before=self.until-timedelta(seconds=30))
        child.assert_not_called()

    def test_rebuilds_missing_inbox_before_skipping_a_completed_day(self):
        self.finish_day(self.first)
        inbox = self.days / str(self.first) / "inbox/current.md"
        original = inbox.read_bytes()
        inbox.unlink()
        def rebuild(day, *_):
            self.assertEqual(day, self.first)
            inbox.write_bytes(original)
        with patch.object(window, "capture_day", side_effect=rebuild) as child:
            window.run(self.after, self.first, self.until, self.logdir)
        self.assertEqual(child.call_count, 1)

    def test_finished_child_at_cutoff_is_accounted_for(self):
        def cutoff(day, *_):
            self.finish_day(day)
            raise window.DeadlineExceeded("at boundary")
        with patch.object(window, "queue_busy", return_value=False), patch.object(window, "capture_day", side_effect=cutoff):
            window.run(self.after, self.first, self.until, self.logdir)
        r = window.read(self.logdir / "window.json")
        self.assertEqual(r["completed"][str(self.first)], {"pages": 1, "messages": 1})

    def test_automatic_short_step_needs_confirmed_origin_movement_and_stability(self):
        from PIL import Image
        day = self.first
        bid = f"history-{day:%Y%m%d}-full"
        base = self.days/str(day)/"raw"/bid/window.GROUP
        frame = base/"page-000002.frame"
        pair = base/"scroll-failures/page-000003-test"
        pair.mkdir(parents=True)
        frame.mkdir()
        self.logdir.mkdir(parents=True)
        config = {"groups":[{"group_key":window.GROUP,"history_title":"test"}],"scroll_pixels":180}
        window.write(self.root/"config/local.json", config)
        size = {"width":320,"height":460}
        pane = {"x":0.,"y":.02,"width":.95,"height":.90}
        img = Image.frombytes("L",(320,800),random.Random(19).randbytes(320*800))
        origin = img.crop((0,0,320,460))
        origin.save(frame/"frame.png"); origin.save(pair/"before.png")
        img.crop((0,180,320,640)).save(pair/"after.png")
        window.write(frame/"meta.json",dict(batchID=bid,groupKey=window.GROUP,pageIndex=2,region=pane,
                     window={"title":"test","capture_size_pixels":size},capturedAt="2026-10-26T00:00:00Z",
                     pngSHA256=hashlib.sha256((frame/"frame.png").read_bytes()).hexdigest()))
        meta = dict(beforeSize=size,afterSize=size,region=pane,lastTwoSamplesMAD=0,
                    lastTwoSamplesExact={"changedPanePixels":0,"panePixels":100000})
        window.write(pair/"comparison.json",meta)
        state = dict(batch_id=bid,next_page_index=3,pending_capture={"group_key":window.GROUP,"page_index":3,"mode":"scroll"})
        result=window.repair_from_evidence(day,state,self.logdir)
        self.assertEqual(result[:2],(day,3))
        self.assertEqual(window.read(result[2]),dict(config,scroll_pixels=90))
        meta["lastTwoSamplesMAD"]=1.0
        window.write(pair/"comparison.json",meta)
        self.assertIsNone(window.repair_from_evidence(day,state,self.logdir))
        (base/"page-000003.json").write_text("{}")
        self.assertIsNone(window.repair_from_evidence(day,state,self.logdir))

    def test_repair_cannot_change_target_or_repeat_unchanged_failure(self):
        config = self.root / "single.json"
        config.write_text('{"scroll_pixels":350,"groups":["other"]}')
        repair = (self.first, 9, config)
        with self.assertRaisesRegex(ValueError, "only shorten"):
            window.run(self.after, self.first, self.until, self.logdir, repair)
        config.write_text('{"scroll_pixels":350,"groups":["fixture"]}')
        root = self.days / str(self.first) / "state"
        root.mkdir(parents=True)
        window.write(root/"batch-state.json", {"status": "incomplete", "batch_id":f"history-{self.first:%Y%m%d}-full", "next_page_index": 9,
                            "pending_capture":{"mode":"scroll","page_index":9,"group_key":window.GROUP}})
        with patch.object(window, "queue_busy", return_value=False), patch.object(window, "capture_day", side_effect=RuntimeError("uncertain")) as child:
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                window.run(self.after, self.first, self.until, self.logdir, repair)
            with self.assertRaisesRegex(ValueError, "already attempted"):
                window.run(self.after, self.first, self.until, self.logdir, repair)
            self.assertEqual(child.call_count, 1)
