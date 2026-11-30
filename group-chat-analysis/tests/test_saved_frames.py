"""Crash and data-integrity checks for the screenshot/OCR phase boundary."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from src.app.run_capture import CaptureRunConfig, CaptureRunner, RecoveryRequired
from src.app.saved_frames import capture_owner, one_line_bottom_is_complete
from tests.test_full_capture import raw_page


class SavedFrameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = CaptureRunConfig(
            "batch", "group", "group", 2, 0, 0, 1000, 700, runtime_root=self.root, defer_ocr=True,
        )

    def frame(self, index, raw):
        page = raw_page("batch", "group", index)
        png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 1000, 700)
        frame = raw.with_suffix(".frame")
        frame.mkdir(parents=True)
        (frame / "frame.png").write_bytes(png)
        (frame / "meta.json").write_text(json.dumps({
            "batchID": "batch", "groupKey": "group", "pageIndex": index, "capturedAt": page["captured_at"],
            "window": page["window"], "pngSHA256": hashlib.sha256(png).hexdigest(),
            "fingerprint": page["visual_fingerprint"], "region": page["content_region"],
        }))

    def test_one_line_edge_needs_a_real_overlap_and_blank_gap(self):
        before = Image.new("RGBA", (320, 460), "#f8f8f8")
        ImageDraw.Draw(before).line((0, 96, 294, 96), fill="#ebebeb")
        following = before.copy()
        draw = ImageDraw.Draw(before)
        for row in range(410, 429):
            draw.line((34, row, 95 + row - 410, row), fill="black")
        following.paste(before.crop((0, 397, 295, 437)), (0, 97))
        ImageDraw.Draw(following).line((35, 146, 160, 146), fill="black")
        first, second = self.root / "first.frame", self.root / "second.frame"
        first.mkdir()
        second.mkdir()
        before.save(first / "frame.png")
        following.save(second / "frame.png")
        region = {"x": 0, "y": 0.05, "width": 0.92, "height": 0.80}

        def confirm():
            return one_line_bottom_is_complete(first, second, region, 1 - 429/460, 1 - 146/460, 300)

        self.assertTrue(confirm())
        ImageDraw.Draw(following).line((35, 141, 160, 141), fill="black")
        following.save(second / "frame.png")
        self.assertFalse(confirm())

    def test_mixed_raw_and_frame_resume_after_capture_or_ocr_failure(self):
        def capture(config, mode, index, output, previous):
            if index == 0:
                output.parent.mkdir(parents=True)
                output.write_text(json.dumps(raw_page("batch", "group", index)))
            else:
                self.assertEqual(previous.name, "page-000000.json")
                self.frame(index, output)
                raise RuntimeError("crash after PNG commit")

        runner = CaptureRunner(self.root, self.config, step_executor=capture)
        with self.assertRaisesRegex(RuntimeError, "PNG commit"):
            runner.run()
        self.assertEqual(runner.state_store.load()["pending_capture"]["page_index"], 1)

        def no_desktop(*args):
            self.fail("recovery attempted to use the desktop")
        runner = CaptureRunner(self.root, self.config, step_executor=no_desktop)
        runner._capture_step_binary = Path("/test/worker")

        def offline(command, **kwargs):
            self.assertEqual(command[-1], "--ocr-frames")
            state = runner.state_store.load()
            self.assertTrue(state["groups"]["group"]["capture_complete"])
            self.assertEqual(state["status"], "incomplete")
            self.assertIsNone(state["pending_capture"])
            self.assertFalse(runner.current_path.exists())
            frame, = map(Path, json.loads(kwargs["input"]))
            frame.with_suffix(".json").write_text(json.dumps(raw_page("batch", "group", 1)))
            raise RuntimeError("crash after OCR commit")
        with patch("subprocess.run", side_effect=offline), self.assertRaisesRegex(RuntimeError, "OCR commit"):
            runner.run()
        self.assertTrue(runner._page_path(1).with_suffix(".frame").is_dir())
        with patch("subprocess.run", side_effect=AssertionError("duplicate OCR")):
            self.assertEqual(runner.run().status, "completed")
        self.assertFalse(runner._page_path(1).with_suffix(".frame").exists())
        self.assertTrue(runner.current_path.exists())

    def test_corrupt_frame_cannot_advance_or_publish(self):
        def corrupt(config, mode, index, output, previous):
            self.frame(index, output)
            with (output.with_suffix(".frame") / "frame.png").open("ab") as f:
                f.write(b"bad")
        r = CaptureRunner(self.root, self.config, step_executor=corrupt)
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            r.run()
        self.assertEqual(r.state_store.load()["next_page_index"], 0)
        self.assertFalse(r.current_path.exists())

    def test_failure_pair_is_private_to_attempt_and_cleaned_only_after_commit(self):
        raw = self.root / "raw/batch/group"
        attempt = raw / "scroll-failures/page-000001-attempt"
        other = self.root / "raw/other/group/scroll-failures/page-000001-attempt"
        for directory in (attempt, other):
            directory.mkdir(parents=True)
            for name in ("before.png", "after.png", "comparison.json"):
                (directory / name).write_bytes(b"diagnostic")

        def capture(config, mode, index, output, previous):
            if index == 1:
                raise RuntimeError("scroll uncertain")
            output.write_text(json.dumps(raw_page("batch", "group", index)))

        runner = CaptureRunner(self.root, self.config, step_executor=capture)
        with self.assertRaisesRegex(RuntimeError, "scroll uncertain"):
            runner.run()
        self.assertEqual(runner.state_store.load()["pending_capture"]["page_index"], 1)
        self.assertTrue((attempt / "after.png").exists())
        self.assertFalse(runner.current_path.exists())
        # Simulate the durable output of a later successful recovery at the same page.
        runner._page_path(1).write_text(json.dumps(raw_page("batch", "group", 1)))
        self.assertEqual(runner.run().status, "completed")
        self.assertEqual({p.name for p in attempt.iterdir()}, {"comparison.json"})
        self.assertTrue((other / "before.png").exists())
        self.assertTrue(runner.current_path.exists())

    def test_stray_frame_and_concurrent_writer_rejected(self):
        r = CaptureRunner(self.root, self.config, step_executor=lambda *_: self.fail("desktop"))
        self.frame(0, r._page_path(0))
        with self.assertRaises(RecoveryRequired):
            r.run()
        with capture_owner(self.root), self.assertRaises(OSError):
            with capture_owner(self.root):
                self.fail("second writer acquired runtime")
