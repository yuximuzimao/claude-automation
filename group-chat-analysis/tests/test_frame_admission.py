"""Only the native window adapter is replaced; run real staged screenshot admission on disk."""
import hashlib
import json
from pathlib import Path
import random
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from src.app.run_capture import CapturePreScrollRejected, CaptureRunConfig, CaptureRunner, UnprovenPageOverlap
from src.app.saved_frames import has_page, read_receipt, read_retained_seam, remove_processed_candidates, retain_seam
from tests.test_full_capture import raw_page


class FrameAdmissionTests(unittest.TestCase):
    width, height = 320, 460

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = CaptureRunConfig("batch", "group", "group", None, 0, 0, self.width, self.height,
                                    defer_ocr=True, expected_message_date="2026-01-01",
                                    scroll_pixels=140, runtime_root=self.root)
        self.runner = CaptureRunner(self.root, self.cfg)
        self.runner._capture_step_binary = Path("/offline/worker")
        self.runner._frame_session = self
        self.prev = self.runner._page_path(0)
        self.page = self.runner._page_path(1)
        self.world = Image.frombytes("L", (self.width, 1400), random.Random(314).randbytes(self.width*1400))
        self.origin = 200
        self.requests = []
        self.motion = lambda s: s
        self.simulated_crash = False

    def record(self, index):
        page = raw_page("batch", "group", index)
        page["window"]["frame_points"].update(width=self.width, height=self.height)
        page["window"]["capture_size_pixels"] = {"width": self.width, "height": self.height}
        return page

    def view(self, position):
        return self.world.crop((0, position, self.width, position+self.height))

    def write_frame(self, path, index, image):
        path.mkdir(parents=True)
        page = self.record(index)
        png = path/"frame.png"
        image.save(png)
        (path/"meta.json").write_text(json.dumps({
            "batchID": "batch", "groupKey": "group", "pageIndex": index, "window": page["window"],
            "region": page["content_region"], "capturedAt": page["captured_at"],
            "fingerprint": page["visual_fingerprint"], "pngSHA256": hashlib.sha256(png.read_bytes()).hexdigest(),
        }))

    def request(self, argv):
        opts = dict(zip(argv[::2],argv[1::2]))
        dst = Path(opts["--output"])
        self.assertNotEqual(dst, self.page.with_suffix(".frame"))
        self.assertFalse(has_page(self.page))
        self.requests.append(opts)
        step = int(opts["--scroll-pixels"]) if opts["--mode"] == "scroll" else 0
        pos = self.origin + self.motion(step)
        self.write_frame(dst, int(opts["--page-index"]), self.view(pos))
        self.assertFalse(has_page(self.page))
        if self.simulated_crash:
            raise OSError("crash after native result")
        return 0, "native-success"

    def step(self, previous=None):
        self.runner._execute_swift_step(self.cfg, "scroll", 1, self.page, previous or self.prev.with_suffix(".frame"))

    def begin_pending(self):
        st=self.runner.state_store
        st.start_batch("batch",started_at="2026-01-01T00:00:00Z",group_keys=["group"])
        st.begin_capture("batch","group",0,mode="current",started_at="2026-01-01T00:00:00Z")
        st.record_page("batch","group",0,updated_at="2026-01-01T00:00:00Z")
        st.begin_capture("batch","group",1,mode="scroll",started_at="2026-01-01T00:00:01Z")

    def test_only_certified_bundle_can_be_reconciled_after_crash(self):
        self.begin_pending()
        self.write_frame(self.prev.with_suffix(".frame"),0,self.view(self.origin))
        self.simulated_crash=True
        with self.assertRaisesRegex(OSError,"native result"): self.step()
        self.assertFalse(has_page(self.page))
        state=self.runner.state_store.load()
        self.assertEqual(self.runner._reconcile_pending(state)["pending_capture"]["page_index"],1)
        self.assertEqual(len(list(self.page.parent.glob(".scroll-candidates/*/page-000001.frame"))),1)

        # Simulate safe recovery restoring the original viewport, then crash after rename but before record_page.
        self.simulated_crash=False
        self.step()
        self.assertEqual(self.runner.state_store.load()["next_page_index"],1)
        frame=self.page.with_suffix(".frame")
        proof=json.loads((frame/"seam.json").read_text())
        self.assertEqual(proof["shifts"],[-140])
        self.assertEqual(proof["toPNG"],read_receipt(frame,"batch","group",1)["pngSHA256"])
        self.assertEqual(proof["fromPNG"],read_receipt(self.prev,"batch","group",0)["pngSHA256"])
        recovered=self.runner._reconcile_pending(self.runner.state_store.load())
        self.assertEqual(recovered["next_page_index"],2)
        self.assertIsNone(recovered["pending_capture"])
        remove_processed_candidates(self.page.parent)
        self.assertFalse((self.page.parent/".scroll-candidates").exists())
        self.assertTrue(frame.is_dir())

    def test_crash_after_seam_check_but_before_rename_cannot_advance(self):
        self.begin_pending()
        self.write_frame(self.prev.with_suffix(".frame"), 0, self.view(self.origin))
        def stop_before_rename(candidate, raw):
            self.assertEqual(json.loads((candidate/"seam.json").read_text())["shifts"], [-140])
            self.assertFalse(has_page(raw))
            raise OSError("crash before rename")
        with patch("src.app.run_capture.publish_candidate", side_effect=stop_before_rename):
            with self.assertRaisesRegex(OSError, "before rename"):
                self.step()
        state = self.runner._reconcile_pending(self.runner.state_store.load())
        self.assertEqual(state["next_page_index"], 1)
        self.assertEqual(state["pending_capture"]["mode"], "scroll")
        self.assertFalse(has_page(self.page))

    def test_bound_seam_outlives_cleanup_and_identical_retry_keeps_one_record(self):
        self.write_frame(self.prev.with_suffix(".frame"), 0, self.view(self.origin))
        self.step()
        for i, raw in enumerate((self.prev, self.page)):
            raw.write_text(json.dumps(self.record(i)))
        frame = self.page.with_suffix(".frame")
        meta = read_receipt(frame, "batch", "group", 1)
        seam = (frame / "seam.json").read_bytes()
        self.assertEqual(meta["seamSHA256"], hashlib.sha256(seam).hexdigest())
        retain_seam(frame, meta)  # process stops between persisting proof and retiring screenshot
        archive = self.page.parent / "seams/page-000001.json"
        inode = archive.stat().st_ino
        self.runner._clean_processed_frames()
        self.runner._clean_processed_frames()
        self.assertFalse(list(self.page.parent.rglob("*.png")))
        self.assertFalse(archive.with_name("page-000000.json").exists())  # unbound original, no retroactive proof
        self.assertEqual(archive.stat().st_ino, inode)
        self.assertEqual(read_retained_seam(archive, "batch", "group", 1), json.loads(seam))
        tampered = json.loads(archive.read_bytes())
        tampered["seam"]["shifts"] = [-33]
        archive.write_text(json.dumps(tampered))
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            read_retained_seam(archive, "batch", "group", 1)

    def test_missing_or_changed_bound_proof_preserves_frame_and_rejects_conflicting_archive(self):
        self.begin_pending()
        self.write_frame(self.prev.with_suffix(".frame"), 0, self.view(self.origin))
        self.step()
        for i, raw in enumerate((self.prev, self.page)):
            raw.write_text(json.dumps(self.record(i)))
        frame = self.page.with_suffix(".frame")
        proof = frame / "seam.json"
        original = proof.read_bytes()
        for change, reason in ((None, "missing certified seam"), (original + b" ", "checksum mismatch")):
            if change is None:
                proof.unlink()
            else:
                proof.write_bytes(change)
            with self.assertRaisesRegex(ValueError, reason): read_receipt(frame, "batch", "group", 1)
            # Even if OCR already exists, an extant bound frame must validate before reconciliation.
            with self.assertRaisesRegex(ValueError, reason):
                self.runner._reconcile_pending(self.runner.state_store.load())
            self.assertEqual(self.runner.state_store.load()["next_page_index"], 1)
            with self.assertRaisesRegex(ValueError, reason): self.runner._clean_processed_frames()
            self.assertTrue((frame / "frame.png").is_file())
        proof.write_bytes(original)
        archive = self.page.parent / "seams/page-000001.json"
        archive.parent.mkdir()
        archive.write_bytes(b"other once-published proof")
        with self.assertRaisesRegex(ValueError, "conflicting retained seam"):
            self.runner._clean_processed_frames()
        self.assertEqual(archive.read_bytes(), b"other once-published proof")
        self.assertTrue((frame / "frame.png").is_file())

    def test_zero_reverse_and_skipped_screen_are_quarantined(self):
        self.write_frame(self.prev.with_suffix(".frame"),0,self.view(self.origin))
        for offset in (0, -100, self.height+10):
            with self.subTest(offset=offset):
                self.motion=lambda _step:offset
                with self.assertRaises(UnprovenPageOverlap): self.step()
                self.assertFalse(has_page(self.page))

    def test_zero_registered_shift_records_full_raster_equality_and_one_pixel_difference(self):
        origin = self.view(self.origin)
        self.write_frame(self.prev.with_suffix(".frame"), 0, origin)
        for same in (True, False):
            modified = origin.copy()
            if not same:
                x, y = self.width-1, 3
                modified.putpixel((x,y), modified.getpixel((x,y)) ^ 1)
            self.view = lambda _pos: modified
            candidates = self.page.parent/".scroll-candidates"
            before = set(candidates.glob("*/page-000001.frame/seam.json"))
            with self.assertRaises(UnprovenPageOverlap):
                self.step()
            after = set(candidates.glob("*/page-000001.frame/seam.json"))
            proof = json.loads((after-before).pop().read_text())
            self.assertEqual(proof["shifts"], [0])
            self.assertIs(proof["identicalNativePixels"], same)

    def test_flat_repeated_and_single_object_cannot_prove_traversal(self):
        self.view=lambda pos:Image.new("L",(self.width,self.height),250)
        self.write_frame(self.prev.with_suffix(".frame"),0,self.view(self.origin))
        with self.assertRaises(UnprovenPageOverlap): self.step()
        self.assertFalse(has_page(self.page))
        tile=Image.frombytes("L",(self.width,12),random.Random(21).randbytes(self.width*12))
        sticker=Image.frombytes("L",(80,140),random.Random(19).randbytes(80*140))
        def repeating(pos):
            img=Image.new("L",(self.width,self.height),245)
            for y in range(-(pos%12),self.height,12): img.paste(tile,(0,y))
            return img
        def animated(pos):
            img=Image.new("L",(self.width,self.height),245)
            img.paste(sticker,(50,180 if pos==self.origin else 150))
            return img
        for render in (repeating, animated):
            shutil.rmtree(self.prev.with_suffix(".frame"))
            self.view=render
            self.write_frame(self.prev.with_suffix(".frame"),0,self.view(self.origin))
            with self.assertRaises(UnprovenPageOverlap): self.step()
            self.assertFalse(has_page(self.page))

    def test_aligned_left_landmarks_cannot_publish_replaced_text_anywhere_in_shared_pane(self):
        from PIL import ImageDraw
        # The production registration strip ends near x=150. Both the left
        # mutation and the right mutation are inside the calibrated text pane.
        for x in (48, 240):
            with self.subTest(x=x):
                original = lambda pos: self.world.crop((0, pos, self.width, pos + self.height))
                if not self.prev.with_suffix(".frame").exists():
                    self.write_frame(self.prev.with_suffix(".frame"), 0, original(self.origin))
                def render(pos):
                    image = original(pos)
                    draw = ImageDraw.Draw(image)
                    draw.rectangle((x, 146, x + 33, 184), fill=255)
                    draw.text((x, 146), "lost", fill=0)
                    draw.text((x, 163), "line", fill=0)
                    return image
                self.view = render
                with self.assertRaisesRegex(UnprovenPageOverlap, "full-width"):
                    self.step()
                self.assertFalse(has_page(self.page))
                attempts = self.page.parent / ".scroll-candidates"
                proof = max(attempts.glob("*/page-000001.frame/seam.json"), key=lambda path: path.stat().st_mtime_ns)
                evidence = json.loads(proof.read_text())
                self.assertEqual(evidence["shifts"], [-self.cfg.scroll_pixels])
                self.assertFalse(evidence["fullWidthOverlapRGBAEqual"])

    def test_sparse_tail_uses_one_shorter_wheel_and_still_requires_a_real_seam(self):
        world=Image.new("L", (self.width,1400), 248)
        rng=random.Random(21)
        # Normal wheel would leave only a blank area; a smaller one keeps separated rows.
        for y in (305, 370, 565, 643):
            world.paste(Image.frombytes("L", (130,14), rng.randbytes(130*14)), (20,y))
        self.world=world
        self.write_frame(self.prev.with_suffix(".frame"),0,self.view(self.origin))
        self.step()
        self.assertEqual(len(self.requests),1)
        amount=int(self.requests[0]["--scroll-pixels"])
        self.assertLess(amount,self.cfg.scroll_pixels)
        self.assertEqual(json.loads((self.page.with_suffix(".frame")/"seam.json").read_text())["shifts"],[-amount])

    def test_three_nearby_bands_without_entering_detail_cannot_certify_a_scroll(self):
        world = Image.new("L", (self.width,1400), 248)
        rng = random.Random(21)
        for y in (360,402,440):
            world.paste(Image.frombytes("L", (130,14), rng.randbytes(130*14)), (20,y))
        self.world = world
        self.write_frame(self.prev.with_suffix(".frame"), 0, self.view(self.origin))
        with self.assertRaises(UnprovenPageOverlap):
            self.step()
        self.assertFalse(has_page(self.page))

    def test_ocr_only_predecessor_is_bound_by_fresh_baseline_before_wheel(self):
        self.prev.parent.mkdir(parents=True)
        self.prev.write_text(json.dumps(self.record(0)))
        def ocr(command, **kwargs):
            self.assertEqual(command[-1],"--ocr-frames")
            [baseline]=json.loads(kwargs["input"])
            Path(baseline).with_suffix(".json").write_text(json.dumps(self.record(0)))
        with patch("src.app.run_capture.subprocess.run",side_effect=ocr):
            self.step(previous=self.prev)
        self.assertEqual([r["--mode"] for r in self.requests],["current","scroll"])
        self.assertTrue(self.page.with_suffix(".frame").exists())
        self.assertFalse((self.prev.parent/".scroll-candidates").exists())

    def test_wrong_legacy_date_cannot_match_identical_body(self):
        self.prev.parent.mkdir(parents=True)
        self.prev.write_text(json.dumps(self.record(0)))
        def ocr(command, **kwargs):
            [baseline] = json.loads(kwargs["input"])
            observed = self.record(0)
            observed["blocks"][0]["text"] = "2026/01/02"
            Path(baseline).with_suffix(".json").write_text(json.dumps(observed))
        with patch("src.app.run_capture.subprocess.run", side_effect=ocr):
            with self.assertRaisesRegex(CapturePreScrollRejected, "date"):
                self.step(previous=self.prev)
        self.assertEqual([r["--mode"] for r in self.requests], ["current"])
        self.assertFalse(has_page(self.page))

    def test_old_sender_headers_alone_cannot_bind_an_edited_raw_page(self):
        self.prev.parent.mkdir(parents=True)
        self.prev.write_text(json.dumps(self.record(0)))
        def ocr(command, **kwargs):
            [baseline] = json.loads(kwargs["input"])
            observed = self.record(0)
            for i in (2, 4):
                observed["blocks"][i]["text"] = f"entirely different message {i}"
            Path(baseline).with_suffix(".json").write_text(json.dumps(observed))
        with patch("src.app.run_capture.subprocess.run", side_effect=ocr):
            with self.assertRaises(CapturePreScrollRejected):
                self.step(previous=self.prev)
        self.assertEqual([r["--mode"] for r in self.requests], ["current"])
        self.assertFalse(has_page(self.page))

    def test_wrong_legacy_baseline_stops_before_wheel(self):
        self.prev.parent.mkdir(parents=True)
        self.prev.write_text(json.dumps(self.record(0)))
        def ocr(command, **kwargs):
            [baseline]=json.loads(kwargs["input"])
            record=self.record(0)
            for b in record["blocks"]: b["text"]="unrelated"
            Path(baseline).with_suffix(".json").write_text(json.dumps(record))
        with patch("src.app.run_capture.subprocess.run",side_effect=ocr), self.assertRaises(CapturePreScrollRejected):
            self.step(previous=self.prev)
        self.assertEqual([r["--mode"] for r in self.requests],["current"])
        self.assertFalse(has_page(self.page))
