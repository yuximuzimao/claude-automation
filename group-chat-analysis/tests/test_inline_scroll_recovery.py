"""Exercise the real capture loop, pixel registration, receipt checks and publication offline."""
import hashlib
import json
import random
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from src.app.full_capture import FullCaptureConfig, FullCaptureRunner, GroupTarget
from src.app.run_capture import CapturePaused, CaptureRunner, PostScrollUncertain, RecoveryRequired
from src.store import BatchStateStore
from tests.test_full_capture import raw_page


class ReplayDesktop:
    """Only the native/desktop boundary is simulated. Diagnostic indices do not set the cursor."""
    width, height, stride = 320, 460, 140
    group = "group"

    def __init__(self, root, pages=7):
        self.root, self.pages = root, pages
        self.cursor = 0
        height = self.height + (pages + 1) * self.stride
        self.world = Image.frombytes("L", (self.width, height),
                                     random.Random(307).randbytes(self.width * height))
        self.faults = {}
        self.uncertain_shift = 40
        self.wrong_final = False
        self.unrelated_probes = False
        self.active = False
        self.sessions = 0
        self.formal = []
        self.wheel_sizes = []
        self.probes = []
        self.logs = StringIO()
        self.opened = []
        self.selections = []
        self.false_origin_target = None
        self.updated_origin_row = None
        self.config = FullCaptureConfig(
            batch_id="batch", groups=(GroupTarget(self.group, self.group),),
            window_x=0, window_y=0, window_width=self.width, window_height=self.height,
            runtime_root=root, scroll_pixels=self.stride, history_date="2026-01-01")

    @property
    def state(self):
        return json.loads((self.root / "state/batch-state.json").read_text())

    @property
    def raw(self):
        return self.root / "raw" / self.config.batch_id / self.group

    def page(self, physical_index, index):
        record = raw_page(self.config.batch_id, self.group, physical_index)
        record["page_index"] = index
        record["window"]["capture_size_pixels"] = {"width": self.width, "height": self.height}
        record["window"]["frame_points"].update(width=self.width, height=self.height)
        for i in (2, 4):
            record["blocks"][i]["text"] += f" page {physical_index}"
        return record

    def png(self, path, position):
        self.world.crop((0, position, self.width, position + self.height)).save(path)

    def new_session(self, *_):
        assert not self.active
        self.active = True
        self.sessions += 1
        session = Mock()
        def close():
            assert self.active
            self.active = False
        session.close.side_effect = close
        session.request.side_effect = self.request
        return session

    def request(self, args):
        assert self.active
        opts = dict(zip(args[::2], args[1::2]))
        index = int(opts["--page-index"])
        output = Path(opts["--output"])
        passive = output.parent != self.raw and opts["--mode"] == "current"
        if passive:
            code = 0
        else:
            calls = self.faults.get(index, [])
            code = calls.pop(0) if calls else (10 if index == self.pages else 0)
            self.formal.append((index, code))
            self.wheel_sizes.append((index, int(opts["--scroll-pixels"])))
        if code in {13, 14}:
            evidence = output.parent / "scroll-failures" / f"page-{index:06d}-{len(self.formal)}"
            evidence.mkdir(parents=True)
            self.png(evidence / "before.png", self.cursor)
            if code == 13:
                self.cursor = min(self.cursor + self.uncertain_shift, (self.pages - 1) * self.stride)
            self.png(evidence / "after.png", self.cursor)
            (evidence / "comparison.json").write_text(json.dumps({"observedAt": datetime.now(timezone.utc).isoformat()}))
            return code, "NO_PROGRESS_LOCAL_ANIMATION" if code == 14 else "Scroll stability uncertain"
        if code:
            return code, f"injected result {code}"
        if opts["--mode"] == "scroll":
            assert self.cursor == (index - 1) * self.stride, "formal re-read started at the wrong position"
            self.cursor += int(opts["--scroll-pixels"])
        if not passive:
            assert self.cursor == index * self.stride
        record = self.page(round(self.cursor / self.stride), index)
        output.mkdir()
        png = output / "frame.png"
        self.png(png, self.cursor)
        (output / "meta.json").write_text(json.dumps({
            "batchID": self.config.batch_id, "groupKey": self.group, "pageIndex": index,
            "capturedAt": record["captured_at"], "window": record["window"],
            "region": record["content_region"], "fingerprint": record["visual_fingerprint"],
            "pngSHA256": hashlib.sha256(png.read_bytes()).hexdigest(),
        }))
        return 0, f"FRAME page={index}"

    def native_command(self, command, **kwargs):
        assert str(command[0]) == "/offline/capture-step" and not self.active
        if command[1] == "--confirm-history-extension":
            return subprocess.CompletedProcess(command, 0, stdout="")
        if command[1] == "--ocr-frames":
            for item in json.loads(kwargs["input"]):
                frame = Path(item)
                index = json.loads((frame / "meta.json").read_text())["pageIndex"]
                frame.with_suffix(".json").write_text(json.dumps(self.page(index, index)))
        else:
            opts = dict(zip(command[1::2], command[2::2]))
            assert opts["--save-recovery-evidence"] == "true"
            path = Path(opts["--output"])
            index = int(opts["--page-index"])
            mode = opts["--mode"]
            self.probes.append(path.stem)
            if mode != "current":
                pixels = int(opts["--scroll-pixels"])
                self.cursor = max(0, self.cursor + (pixels if mode == "scroll" else -pixels))
            position = self.cursor + (40 if self.wrong_final and path.name.startswith("final-") else 0)
            if self.false_origin_target is not None and path.name.startswith(f"align-{self.false_origin_target:06d}"):
                position = (self.pages-2)*self.stride  # repeated tail in the wrong part of the traversal
            img = path.with_suffix(".png")
            self.png(img, position)
            if self.unrelated_probes:
                Image.new("L", (self.width, self.height), color=250).save(img)
            record = self.page(round(position / self.stride), index)
            if self.updated_origin_row is not None and path.name.startswith(f"align-{self.updated_origin_row:06d}"):
                record["blocks"][2]["text"] = "changed text in a fixed message box"
            path.write_text(json.dumps(record))
        return subprocess.CompletedProcess(command, 0)

    def run(self):
        def select(_target, day):
            self.selections.append(day)
            self.cursor = 0
        runner = FullCaptureRunner(self.root, self.config, history_opener=self.opened.append,
                                   history_date_selector=select)
        with ExitStack() as stack:
            stack.enter_context(redirect_stdout(self.logs))
            stack.enter_context(patch.object(CaptureRunner, "_build_capture_step", return_value=Path("/offline/capture-step")))
            stack.enter_context(patch("src.app.run_capture.FrameSession", side_effect=self.new_session))
            stack.enter_context(patch("src.app.run_capture.subprocess.run", side_effect=self.native_command))
            return runner.run()


class InlineScrollRecoveryTests(unittest.TestCase):
    def desktop(self, pages=7):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return ReplayDesktop(Path(tmp.name), pages=pages)

    def test_two_different_pages_recover_in_one_run_with_identical_messages(self):
        clean, run = self.desktop(), self.desktop()
        clean.run()
        run.faults = {3: [13], 5: [13]}
        self.assertEqual(run.run().status, "completed")
        self.assertEqual(run.sessions, 3)
        self.assertEqual(len(run.opened), 1)
        self.assertFalse(run.active)
        self.assertEqual(run.formal.count((3, 0)), 1)
        self.assertEqual(run.formal.count((5, 0)), 1)
        self.assertEqual([i for i, code in run.formal if code == 0], list(range(run.pages)))
        self.assertEqual(run.logs.getvalue().count("SCROLL_RECOVERY_START"), 2)
        self.assertEqual(run.logs.getvalue().count("source=capture_loop"), 2)
        self.assertNotIn("source=startup", run.logs.getvalue())
        self.assertIsNone(run.state["pending_capture"])
        for path in ("messages/messages.jsonl", "inbox/current.md"):
            self.assertEqual((run.root / path).read_bytes(), (clean.root / path).read_bytes())
        self.assertFalse(list(run.root.rglob("*.png")))

    def test_near_aligned_pair_recovers_when_saved_geometry_is_disconnected(self):
        clean, run = self.desktop(), self.desktop()
        clean.run()
        run.uncertain_shift = 2
        run.faults = {5: [13]}
        def local_only(index, frames):
            index.frames = frames
            index.saved_edges = []
        with patch("src.app.run_capture.SavedPagePositions.__init__", local_only):
            self.assertEqual(run.run().status, "completed")
        self.assertEqual(run.logs.getvalue().count("SCROLL_RECOVERY_START"), 1)
        self.assertEqual((run.root/"messages/messages.jsonl").read_bytes(),
                         (clean.root/"messages/messages.jsonl").read_bytes())

    def test_same_page_cannot_recover_twice_even_across_no_change_and_extension(self):
        run = self.desktop()
        run.faults = {3: [13, 10, 12, 13]}
        with self.assertRaisesRegex(RecoveryRequired, "still uncertain"):
            run.run()
        self.assertEqual(run.logs.getvalue().count("SCROLL_RECOVERY_START"), 1)
        self.assertEqual(run.sessions, 2)
        self.assertEqual([code for i, code in run.formal if i == 3], [13, 10, 12, 13])
        self.assertEqual(run.state["pending_capture"]["page_index"], 3)
        self.assertEqual(run.state["next_page_index"], 3)
        self.assertEqual(len(list((run.raw / "scroll-failures").rglob("*.png"))), 4)
        self.assertFalse((run.raw / "page-000003.frame").exists())
        self.assertFalse((run.root / "inbox/current.md").exists())

    def test_unmatched_or_wrong_final_view_preserves_evidence_without_a_formal_retry(self):
        for fault in ("unrelated_probes", "wrong_final"):
            with self.subTest(fault=fault):
                run = self.desktop()
                setattr(run, fault, True)
                run.faults = {6: [13]}
                with self.assertRaises(RecoveryRequired):
                    run.run()
                self.assertEqual(run.state["pending_capture"]["page_index"], 6)
                self.assertEqual(run.state["groups"]["group"]["last_page_index"], 5)
                self.assertEqual(run.sessions, 1)
                self.assertEqual(run.formal[-1], (6, 13))
                self.assertEqual(run.logs.getvalue().count("SCROLL_RECOVERY_START"), 1)
                self.assertEqual(len(list((run.raw / "scroll-failures").rglob("*.png"))), 2)
                self.assertTrue(list((run.root / "diagnostics").rglob("*.png")))
                self.assertFalse((run.root / "messages/messages.jsonl").exists())
                rewinds = sum(p.startswith("probe-rewind-") for p in run.probes)
                self.assertEqual(rewinds, 6 if fault == "unrelated_probes" else 1)

    def test_manual_restart_shares_page_budget_with_the_running_loop(self):
        run = self.desktop()
        run.faults = {3: [1]}
        with self.assertRaises(subprocess.CalledProcessError):
            run.run()
        self.assertFalse(run.probes)
        run.faults = {3: [13]}
        with self.assertRaisesRegex(RecoveryRequired, "still uncertain"):
            run.run()
        self.assertEqual(len(run.opened), 1)
        self.assertEqual(run.logs.getvalue().count("SCROLL_RECOVERY_START"), 1)
        self.assertIn("PENDING_SCROLL page=3 source=startup", run.logs.getvalue())
        self.assertEqual(run.state["pending_capture"]["page_index"], 3)

    def test_bound_short_step_cannot_repeat_or_declare_end(self):
        for code in (10, 12, 13):
            with self.subTest(code=code):
                run = self.desktop()
                run.config = replace(run.config, short_step_page=3, short_step_pixels=70)
                run.faults = {3: [code]}
                if code == 13:
                    with self.assertRaisesRegex(RecoveryRequired, "one-page short step"):
                        run.run()
                else:
                    result = run.run()
                    self.assertTrue(result.resume_normal_step)
                    self.assertEqual(result.new_pages, 0)
                    self.assertIsNone(run.state["pending_capture"])
                self.assertEqual([c for i,c in run.formal if i==3], [code])
                self.assertEqual(run.state["status"], "incomplete")
                self.assertEqual(run.state["next_page_index"], 3)
                self.assertFalse(run.probes)

    def test_date_origin_authenticates_the_prefix_before_resuming_missing_page(self):
        for fault in ("none", "repeated_tail", "edited_message"):
            with self.subTest(fault=fault):
                run = self.desktop(pages=19)
                run.config = replace(run.config, batch_id="history-20260101-full")
                run.faults = {17:[13]}
                run.unrelated_probes = True
                with self.assertRaises(RecoveryRequired):
                    run.run()
                pending = run.state
                run.unrelated_probes = False
                run.config = replace(run.config, origin_pending_page=17)
                if fault != "none":
                    if fault == "repeated_tail":
                        run.false_origin_target = 2
                    else:
                        run.updated_origin_row = 2
                    with self.assertRaises(RecoveryRequired):
                        run.run()
                    self.assertEqual(run.state, pending)
                    self.assertNotIn((17,0), run.formal)
                else:
                    clean = self.desktop(pages=19)
                    clean.config = replace(clean.config, batch_id=run.config.batch_id)
                    clean.run()
                    self.assertEqual(run.run().status, "completed")
                    self.assertEqual((run.root/"messages/messages.jsonl").read_bytes(),
                                     (clean.root/"messages/messages.jsonl").read_bytes())
                    for i in range(17):
                        self.assertIn(f"REPLAY_VERIFIED page={i} offset_px=0", run.logs.getvalue())
                self.assertEqual(run.selections, ["2026-01-01"]*2)
                self.assertIn("DATE_ORIGIN_VERIFIED page=0", run.logs.getvalue())

    def test_later_normal_completion_cleans_only_its_own_old_origin_probes(self):
        run = self.desktop()
        base = run.root/"diagnostics/date-origin-recovery"
        for batch in ("batch", "other"):
            directory = base/batch/run.group
            directory.mkdir(parents=True)
            (directory/"failed-origin.png").touch()
        self.assertEqual(run.run().status, "completed")
        self.assertFalse((base/"batch"/run.group).exists())
        self.assertTrue((base/"other"/run.group/"failed-origin.png").exists())

    def test_date_origin_refuses_stale_or_unbound_checkpoint_before_qq(self):
        run = self.desktop()
        run.config = replace(run.config, batch_id="history-20260101-full", origin_pending_page=3)
        with self.assertRaisesRegex(RecoveryRequired, "does not match"):
            run.run()
        self.assertFalse(run.opened)
        self.assertFalse(run.formal)

    def test_missing_second_anchor_stops_before_another_wheel(self):
        run = self.desktop()
        run.faults = {1: [13]}
        with self.assertRaisesRegex(RecoveryRequired, "at least two durable pages"):
            run.run()
        self.assertFalse(run.probes)
        self.assertEqual(run.formal, [(0, 0), (1, 13)])
        self.assertEqual(run.state["pending_capture"]["page_index"], 1)
        self.assertEqual(len(list((run.raw / "scroll-failures").rglob("*.png"))), 2)

    def test_ordinary_full_capture_keeps_its_stop_behavior(self):
        run = self.desktop()
        run.config = replace(run.config, history_date=None)
        run.faults = {3: [13]}
        with self.assertRaises(PostScrollUncertain):
            run.run()
        self.assertFalse(run.probes)
        self.assertEqual(run.sessions, 1)
        self.assertEqual(run.state["pending_capture"]["page_index"], 3)

    def test_forecast_short_wheel_needs_five_fresh_normal_wheels_to_finish(self):
        run = self.desktop()
        def forecast(_view, _window, requested):
            return requested//2 if run.cursor == (run.pages-1)*run.stride else requested
        with patch.object(CaptureRunner, "_supported_scroll_pixels", side_effect=forecast):
            self.assertEqual(run.run().status, "completed")
        final_sizes = [s for i, s in run.wheel_sizes if i == run.pages]
        self.assertEqual(final_sizes, [run.stride//2] + [run.stride]*5)

    def test_recovery_restarts_boundary_confirmation_count(self):
        run = self.desktop()
        run.faults = {run.pages: [10] * 4 + [13]}
        self.assertEqual(run.run().status, "completed")
        self.assertEqual([code for i, code in run.formal if i == run.pages], [10]*4 + [13] + [10]*5)
        self.assertEqual(run.state["next_page_index"], run.pages)

    def test_one_line_retries_stationary_scrolls_without_rewinding_or_counting_them(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True)
        run.uncertain_shift = 0
        run.faults = {1: [13], run.pages: [10] * 4 + [13]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            self.assertEqual(run.run().status, "completed")
        self.assertNotIn("probe-rewind-", " ".join(run.probes))
        self.assertEqual(run.logs.getvalue().count("SAME_VIEW_RETRY"), 2)
        self.assertEqual([code for i, code in run.formal if i == 1], [13, 0])
        self.assertEqual([code for i, code in run.formal if i == run.pages], [10] * 4 + [13] + [10] * 5)

    def test_local_animation_hands_off_only_after_five_normal_wheels(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.faults = {run.pages: [14] * 5}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            with self.assertRaisesRegex(CapturePaused, "5 wheels without progress") as paused:
                run.run()
        self.assertEqual([code for page, code in run.formal if page == run.pages], [14] * 5)
        self.assertEqual([size for page, size in run.wheel_sizes if page == run.pages], [run.stride] * 5)
        self.assertEqual(run.state["pending_capture"]["page_index"], run.pages)
        self.assertFalse(run.state["groups"][run.group]["capture_complete"])
        self.assertEqual(run.sessions, 1)
        self.assertTrue((Path(paused.exception.details["wheel_evidence"]) / "after.png").is_file())

    def test_new_content_resets_the_animation_and_no_progress_counts(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.faults = {3: [14] * 4}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            self.assertEqual(run.run().status, "captured")
        self.assertEqual([code for page, code in run.formal if page == 3], [14] * 4 + [0])
        self.assertEqual([code for page, code in run.formal if page == run.pages], [10] * 5)
        self.assertEqual(run.sessions, 1)

    def test_paused_capture_reports_evidence_and_waits_for_a_matching_page(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True)
        run.uncertain_shift = 0
        run.faults = {run.pages: [13, 13]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            with self.assertRaises(CapturePaused) as raised:
                run.run()
            evidence = raised.exception.details
            self.assertEqual(evidence["page_index"], run.pages)
            self.assertEqual(evidence["date"], run.config.history_date)
            self.assertTrue(Path(evidence["last_saved"]).is_file())
            self.assertTrue((Path(evidence["wheel_evidence"]) / "after.png").is_file())
            self.assertTrue(evidence["observations"])
            self.assertTrue(all(Path(path).is_file() for path in evidence["observations"]))
            self.assertEqual(run.state["pending_capture"]["page_index"], run.pages)
            wheels = list(run.formal)
            with self.assertRaises(CapturePaused) as reopened:
                run.run()
            self.assertEqual(reopened.exception.details["observations"], evidence["observations"])
            run.config = replace(run.config, pending_scroll_action=("end", run.pages - 1))
            with self.assertRaisesRegex(RecoveryRequired, "does not match the active pending scroll"):
                run.run()
            run.config = replace(run.config, pending_scroll_action=("end", run.pages))
            self.assertEqual(run.run().status, "completed")
        self.assertEqual(run.formal, wheels)
        self.assertIsNone(run.state["pending_capture"])

    def test_capture_only_continue_saves_the_visible_next_screen_without_ocr(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.uncertain_shift = run.stride
        run.faults = {3: [13]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride), \
             patch("src.app.run_capture._fixed_header_end", return_value=40), \
             patch("src.app.pending_scroll_recovery.RecoveryViewport.equal_full_body_overlap", return_value=False):
            with self.assertRaises(CapturePaused):
                run.run()
            run.config = replace(run.config, pending_scroll_action=("continue", 3))
            self.assertEqual(run.run().status, "captured")
        self.assertEqual([code for i, code in run.formal if i == 3], [13])
        self.assertTrue((run.raw / "page-000003.frame").is_dir())
        self.assertFalse(list(run.raw.glob("page-*.json")))
        self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())
        self.assertIsNone(run.state["pending_capture"])

    def test_capture_only_continue_checks_date_and_resumes_with_a_normal_wheel(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.uncertain_shift = 0
        run.faults = {3: [13, 13]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            with patch("src.app.run_capture._fixed_header_end", return_value=40):
                with self.assertRaises(CapturePaused):
                    run.run()
            run.config = replace(run.config, pending_scroll_action=("continue", 3))
            before = list(run.formal)
            with patch("src.app.run_capture._fixed_header_end", return_value=None):
                with self.assertRaisesRegex(CapturePaused, "verify the selected history date"):
                    run.run()
            self.assertEqual(run.formal, before)
            self.assertEqual(run.state["pending_capture"]["page_index"], 3)
            with patch("src.app.run_capture._fixed_header_end", return_value=40):
                self.assertEqual(run.run().status, "captured")
        self.assertEqual([s for page, s in run.wheel_sizes if page == 3], [run.stride] * 3)
        self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())

    def test_screenshot_worker_error_reports_the_existing_breakpoint(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.faults = {3: [1]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            with self.assertRaises(CapturePaused) as raised:
                run.run()
            evidence = raised.exception.details
            self.assertEqual((evidence["page_index"], evidence["reason"]), (3, "injected result 1"))
            self.assertTrue(Path(evidence["last_saved"]).is_file())
            self.assertEqual(run.state["pending_capture"]["page_index"], 3)

    def test_capture_only_finish_preserves_the_visible_tail_if_state_write_is_interrupted(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        tail = run.pages - 1
        run.uncertain_shift = run.stride
        run.faults = {tail: [13]}
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride), \
             patch("src.app.run_capture._fixed_header_end", return_value=40), \
             patch("src.app.pending_scroll_recovery.RecoveryViewport.equal_full_body_overlap", return_value=False):
            with self.assertRaises(CapturePaused):
                run.run()
            wheels = list(run.formal)
            run.config = replace(run.config, pending_scroll_action=("end", tail))
            with patch.object(BatchStateStore, "record_page", side_effect=OSError("injected state write failure")):
                with self.assertRaisesRegex(OSError, "injected state write failure"):
                    run.run()
            self.assertTrue((run.raw / f"page-{tail:06d}.frame").is_dir())
            self.assertEqual(run.state["pending_capture"]["page_index"], tail)
            result = run.run()
            self.assertEqual((result.status, result.pages), ("captured", run.pages))
            self.assertEqual(run.run().status, "captured")
        self.assertEqual(run.formal, wheels)
        self.assertTrue(run.state["groups"][run.group]["capture_complete"])
        self.assertIsNone(run.state["pending_capture"])
        self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())

    def test_capture_only_releases_desktop_then_processing_uses_saved_frames_without_qq(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride):
            captured = run.run()
            self.assertEqual((captured.status, captured.pages), ("captured", run.pages))
            self.assertEqual(run.state["status"], "incomplete")
            self.assertTrue(run.state["groups"][run.group]["capture_complete"])
            self.assertIsNone(run.state["pending_capture"])
            self.assertFalse(list(run.raw.glob("page-*.json")))
            self.assertEqual(len(list(run.raw.glob("page-*.frame"))), run.pages)
            self.assertFalse(captured.current_path.exists())
            self.assertIn("DESKTOP_RELEASED", run.logs.getvalue())
            self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())
            desktop_activity = (len(run.opened), len(run.selections), run.sessions, len(run.formal))

            run.config = replace(run.config, capture_only=False, process_only=True)
            completed = run.run()
        self.assertEqual((completed.status, completed.pages), ("completed", run.pages))
        self.assertTrue(completed.current_path.is_file())
        self.assertEqual(desktop_activity, (len(run.opened), len(run.selections), run.sessions, len(run.formal)))
        self.assertIn("OFFLINE_OCR", run.logs.getvalue())
        self.assertEqual(run.logs.getvalue().count("DESKTOP_RELEASED"), 1)

    def test_capture_only_pause_does_not_start_ocr_or_allow_processing(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.faults = {run.pages: [13, 13]}
        run.uncertain_shift = 0
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride), \
             patch("src.app.run_capture._fixed_header_end", return_value=40):
            with self.assertRaises(CapturePaused):
                run.run()
            self.assertEqual(run.state["pending_capture"]["page_index"], run.pages)
            run.config = replace(run.config, capture_only=False, process_only=True)
            with self.assertRaisesRegex(RecoveryRequired, "requires all screenshot pages"):
                run.run()
            run.config = replace(run.config, capture_only=True, process_only=False,
                                 pending_scroll_action=("end", run.pages))
            self.assertEqual(run.run().status, "captured")
            self.assertFalse(list(run.raw.glob("page-*.json")))
            self.assertTrue(run.state["groups"][run.group]["capture_complete"])
            self.assertEqual(len(run.opened), 1)
        self.assertIn("DESKTOP_RELEASED", run.logs.getvalue())
        self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())

    def test_capture_only_saves_a_verified_successor_before_sending_another_wheel(self):
        run = self.desktop()
        run.config = replace(run.config, one_line=True, capture_only=True)
        run.faults = {3: [13]}
        run.uncertain_shift = run.stride
        with patch.object(CaptureRunner, "_one_line_wheel", return_value=run.stride), \
             patch("src.app.run_capture._fixed_header_end", return_value=40):
            self.assertEqual(run.run().status, "captured")
        self.assertEqual([code for i, code in run.formal if i == 3], [13])
        self.assertIn("REVIEWED_FRAME page=3", run.logs.getvalue())
        self.assertNotIn("OFFLINE_OCR", run.logs.getvalue())
        self.assertFalse(list(run.raw.glob("page-*.json")))
