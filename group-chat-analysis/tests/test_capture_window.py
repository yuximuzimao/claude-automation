import hashlib
import json
import random
import shutil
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

    def seed_pending(self, day, index=2):
        from PIL import Image
        batch = f"history-{day:%Y%m%d}-full"
        root = self.days / str(day)
        raw = root / "raw" / batch / window.GROUP
        raw.mkdir(parents=True)
        for i in range(index):
            frame = raw / f"page-{i:06d}.frame"
            frame.mkdir()
            png = frame / "frame.png"
            Image.new("RGB", (32,32), (i,28,91)).save(png)
            window.write(frame/"meta.json", dict(batchID=batch,groupKey=window.GROUP,pageIndex=i,
                capturedAt="2026-10-26T00:00:00Z",window={"title":"test","capture_size_pixels":{"width":32,"height":32}},
                pngSHA256=hashlib.sha256(png.read_bytes()).hexdigest()))
        state = dict(batch_id=batch, status="incomplete", next_page_index=index, batch_kind="capture",
            groups={window.GROUP:dict(capture_complete=False,last_page_index=index-1)},
            pending_capture=dict(group_key=window.GROUP,page_index=index,mode="scroll"))
        (root/"state").mkdir()
        window.write(root/"state/batch-state.json",state)
        window.write(self.root/"config/local.json",{"groups":[{"group_key":window.GROUP,"history_title":"test"}],"scroll_pixels":630})
        return state

    def finish_day(self, day, pages=1, *, runtime=None, batch_id=None):
        root = runtime or self.days / str(day)
        batch = batch_id or f"history-{day:%Y%m%d}-full"
        raw = root / "raw" / batch / window.GROUP
        raw.mkdir(parents=True, exist_ok=True)
        for i in range(pages):
            (raw / f"page-{i:06d}.json").write_text("{}")
        for frame in raw.glob("page-*.frame"):
            shutil.rmtree(frame)
        (root / "state").mkdir(exist_ok=True)
        window.write(root / "state/batch-state.json", dict(batch_id=batch, next_page_index=pages,
                     status="completed", pending_capture=None,
                     groups={window.GROUP: dict(capture_complete=True, last_page_index=pages-1)}))
        (root / "messages").mkdir()
        (root / "messages/messages.jsonl").write_text(json.dumps(
            dict(batch_id=batch, group_key=window.GROUP, sequence=0, message_date=str(day)))+"\n")
        (root / "inbox").mkdir()
        (root / "inbox/current.md").write_text(f"# inbox\n\nbatch_id: {batch}\nmessage_count: 1\n")

    def test_selected_day_skips_its_original_incomplete_capture(self):
        original = self.seed_pending(self.first)
        root = self.days.parent / "experiments/history-one-line" / str(self.first)
        batch = f"history-{self.first:%Y%m%d}-one-line"
        self.finish_day(self.first, pages=3, runtime=root, batch_id=batch)
        marker = self.days / str(self.first) / "selected-source.json"
        window.write(marker, {
            "schema_version": 1, "date": str(self.first), "batch_id": batch,
            "capture_runtime": root.relative_to(self.days.parent).as_posix(),
            "messages_sha256": hashlib.sha256((root / "messages/messages.jsonl").read_bytes()).hexdigest(),
        })
        self.finish_day(self.last)
        with patch.object(window, "capture_day", side_effect=AssertionError("would recapture a complete day")):
            window.run(self.after, self.last, self.until, self.logdir)
        self.assertEqual(window.verify_day(self.first, window.state_for(self.first)), (3, 1))
        self.assertEqual(window.read(marker.parent / "state/batch-state.json"), original)
        with (root / "messages/messages.jsonl").open("a") as handle:
            handle.write("\n")
        with self.assertRaisesRegex(ValueError, "selected messages changed"):
            window.state_for(self.first)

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
        state = dict(batch_id=bid,status="incomplete", next_page_index=3,
                     groups={window.GROUP:dict(capture_complete=False,last_page_index=2)},
                     pending_capture={"group_key":window.GROUP,"page_index":3,"mode":"scroll"})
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
        self.seed_pending(self.first, index=9)
        config.write_text(json.dumps(dict(window.read(self.root/"config/local.json"),scroll_pixels=350)))
        with patch.object(window, "queue_busy", return_value=False), patch.object(window, "capture_day", side_effect=RuntimeError("uncertain")) as child:
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                window.run(self.after, self.first, self.until, self.logdir, repair)
            with self.assertRaisesRegex(ValueError, "already attempted"):
                window.run(self.after, self.first, self.until, self.logdir, repair)
            self.assertEqual(child.call_count, 1)


    def test_unresolved_child_escalates_to_one_bound_origin_and_then_advances_day(self):
        self.seed_pending(self.first)
        commands = []
        def native(argv, *, log, **_):
            commands.append(argv)
            if len(commands) == 1:
                log.write_text("arbitrary diagnostics; wording is not a control input")
                raise window.ChildProcessFailure(window.run_capture.COVERAGE_UNRESOLVED_EXIT, log)
            if len(commands) == 2:
                self.assertEqual(argv[-2:], ["--reacquire-date-origin", "2"])
                record = window.read(self.logdir/"window.json")["date_origin_attempts"][str(self.first)]
                self.assertEqual((record["page"], record["status"]), (2, "reserved"))
                self.finish_day(self.first, pages=3)
            else:
                self.assertEqual(argv[argv.index("--history-date")+1], str(self.last))
                self.finish_day(self.last)
        with patch.object(window,"queue_busy",return_value=False), patch.object(window,"run_bounded",side_effect=native):
            window.run(self.after,self.last,self.until,self.logdir)
        report = window.read(self.logdir/"window.json")
        self.assertEqual(len(commands),3)
        self.assertEqual(report["status"],"completed")
        self.assertEqual(report["date_origin_attempts"][str(self.first)]["status"],"returned")
        self.assertEqual(set(report["completed"]),{str(self.first),str(self.last)})
        receipts=[json.loads(line) for line in (self.logdir/"attempts.jsonl").read_text().splitlines()]
        self.assertEqual(receipts[0]["exit_code"],window.run_capture.COVERAGE_UNRESOLVED_EXIT)
        self.assertEqual(receipts[1]["reacquire_date_origin"],2)

    def test_failed_short_then_failed_origin_stays_on_same_day_even_after_window_restart(self):
        original=self.seed_pending(self.first)
        raw=(self.days/str(self.first)/"raw")
        originals={p:p.read_bytes() for p in raw.rglob("frame.png")}
        config=self.root/"short.json"
        window.write(config,dict(window.read(self.root/"config/local.json"),scroll_pixels=315))
        commands=[]
        def native(argv, *, log, **_):
            commands.append(argv)
            log.write_text("incomplete")
            raise window.ChildProcessFailure(window.run_capture.COVERAGE_UNRESOLVED_EXIT, log)
        with patch.object(window,"queue_busy",return_value=False), patch.object(window,"run_bounded",side_effect=native), \
             patch.object(window,"repair_from_evidence",return_value=(self.first,2,config)):
            with self.assertRaises(window.ChildProcessFailure):
                window.run(self.after,self.last,self.until,self.logdir)
            with self.assertRaisesRegex(RuntimeError, "already attempted"):
                window.run(self.after,self.last,self.until,self.logdir)
        self.assertEqual(len(commands),3)
        self.assertNotIn("--config",commands[0])
        self.assertIn("--expect-pending-page",commands[1])
        self.assertEqual(commands[2][-2:],["--reacquire-date-origin","2"])
        self.assertNotIn("--config",commands[2])
        report=window.read(self.logdir/"window.json")
        self.assertEqual(report["completed"],{})
        self.assertEqual(report["status"],"stopped")
        self.assertEqual(report["last_checkpoint"]["pending"],original["pending_capture"])
        self.assertEqual(report["date_origin_attempts"][str(self.first)]["exit_code"],21)
        self.assertEqual(window.state_for(self.first),original)
        self.assertFalse((self.days/str(self.last)).exists())
        self.assertEqual({p:p.read_bytes() for p in raw.rglob("frame.png")},originals)

    def test_general_failures_and_deadline_never_start_date_reacquisition(self):
        self.seed_pending(self.first)
        for tag,error,cutoff in (
            ("ui",window.ChildProcessFailure(1,Path("error")),False),
            ("signal",window.ChildProcessFailure(-9,Path("error")),False),
            ("stagnant",RuntimeError("child failed (21); pending preserved"),False),
            ("deadline",window.DeadlineExceeded("absolute cutoff"),True),
        ):
            with self.subTest(tag=tag), patch.object(window,"queue_busy",return_value=False), \
                 patch.object(window,"capture_day",side_effect=error) as child, \
                 patch.object(window,"repair_from_evidence",side_effect=AssertionError("unexpected repair")):
                logdir=self.logdir/tag
                if cutoff:
                    window.run(self.after,self.last,self.until,logdir)
                else:
                    with self.assertRaises(type(error)):
                        window.run(self.after,self.last,self.until,logdir)
                self.assertEqual(child.call_count,1)
                report=window.read(logdir/"window.json")
                self.assertFalse(report["date_origin_attempts"])
                self.assertEqual(report["status"],"cutoff" if cutoff else "stopped")

    def test_queue_checked_again_before_origin_action(self):
        self.seed_pending(self.first)
        with patch.object(window,"queue_busy",side_effect=[False,True]), \
             patch.object(window,"capture_day",side_effect=window.ChildProcessFailure(21,Path("log"))) as child:
            with self.assertRaisesRegex(RuntimeError,"queue"):
                window.run(self.after,self.last,self.until,self.logdir)
        self.assertEqual(child.call_count,1)
        self.assertFalse(window.read(self.logdir/"window.json")["date_origin_attempts"])


    def test_global_error_during_short_step_cannot_escalate_to_origin(self):
        self.seed_pending(self.first)
        cfg=self.root/"short.json"
        window.write(cfg,dict(window.read(self.root/"config/local.json"),scroll_pixels=315))
        errors=[window.ChildProcessFailure(21,Path("normal")),window.ChildProcessFailure(1,Path("short"))]
        with patch.object(window,"queue_busy",return_value=False), \
             patch.object(window,"capture_day",side_effect=errors) as child, \
             patch.object(window,"repair_from_evidence",return_value=(self.first,2,cfg)):
            with self.assertRaises(window.ChildProcessFailure) as caught:
                window.run(self.after,self.last,self.until,self.logdir)
        self.assertEqual(caught.exception.returncode,1)
        self.assertEqual(child.call_count,2)
        self.assertEqual(child.call_args.kwargs,{"short_page":2})
        self.assertFalse(window.read(self.logdir/"window.json")["date_origin_attempts"])

    def test_proven_short_wheel_without_new_page_returns_control_to_normal_mode(self):
        state = self.seed_pending(self.first)
        self.logdir.mkdir(exist_ok=True, parents=True)
        cfg = self.root/"short.json"
        def native(argv, **kwargs):
            self.assertEqual(argv[argv.index("--expect-pending-page")+1], "2")
            kwargs["log"].write_text("DONE batch=test status=incomplete pages=2 messages=0 new_pages=0 resume_normal_step=true\n")
            window.write(self.days/str(self.first)/"state/batch-state.json", dict(state, pending_capture=None))
        with patch.object(window, "run_bounded", side_effect=native):
            result = window.capture_day(self.first, self.logdir, window.Deadline(self.until.isoformat()),
                                        cfg, short_page=2)
        self.assertIsNone(result)
        self.assertEqual(window.state_for(self.first)["next_page_index"], 2)

    def test_checkpoint_changed_or_durable_slot_is_not_dispatched(self):
        state=self.seed_pending(self.first)
        raw=self.days/str(self.first)/"raw"/state["batch_id"]/window.GROUP
        (raw/"page-000002.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"checkpoint has changed"), patch.object(window,"run_bounded") as child:
            window.capture_day(self.first,self.logdir,window.Deadline(self.until.isoformat()),reacquire_page=2)
        child.assert_not_called()
        (raw/"page-000002.json").unlink()
        wrong=dict(state,batch_id="other-batch")
        self.assertIsNone(window.missing_scroll(self.first,wrong))
        self.assertIsNone(window.missing_scroll(self.first,dict(state,pending_capture=None)))
