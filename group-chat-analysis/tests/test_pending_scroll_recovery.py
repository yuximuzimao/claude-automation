"""Pure tests for conservative pending-scroll re-anchor matching."""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from src.app.pending_scroll_recovery import (
    RecoveryPosition, RecoveryViewport, SavedPagePositions, raw_pages_same_view, unique_rewind_anchor,
)


def page(fingerprint: int, label: str, *, y_offset: float = 0.0) -> dict:
    return {
        "visual_fingerprint": "dhash512:" + f"{fingerprint:0128x}",
        "content_region": {"x": 0.0, "y": 0.10, "width": 0.92, "height": 0.75},
        "blocks": [
            {
                "text": f"玩家{label} 12:34",
                "bbox": {"x": 0.05, "y": 0.60 + y_offset, "width": 0.10, "height": 0.02},
            },
            {
                "text": f"正文{label}",
                "bbox": {"x": 0.05, "y": 0.55 + y_offset, "width": 0.10, "height": 0.03},
            },
            {
                "text": f"第二行{label}",
                "bbox": {"x": 0.05, "y": 0.50 + y_offset, "width": 0.10, "height": 0.03},
            },
            {
                "text": f"第三行{label}",
                "bbox": {"x": 0.05, "y": 0.45 + y_offset, "width": 0.10, "height": 0.03},
            },
        ],
    }


class PendingScrollRecoveryMatchTests(unittest.TestCase):
    def test_translated_pair_requires_one_position_and_two_consecutive_views(self):
        from PIL import Image

        width, height = 320, 460
        raw = {"content_region": {"x": 0, "y": .02, "width": .95, "height": .9},
               "window": {"capture_size_pixels": {"width": width, "height": height}}}
        columns = SavedPagePositions.columns(raw)
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "viewport.png"
            def world(seed):
                return Image.frombytes("L", (width, 1600), random.Random(seed).randbytes(width*1600))
            original = world(19)
            def view(y, source=original):
                source.crop((0, y, width, y+height)).save(png)
                return RecoveryViewport.read(png, raw, columns)
            frames = {i: view(300+i*180) for i in range(4)}
            track = SavedPagePositions(frames)
            for offset in (-40, 40):
                first = view(300+3*180+offset)
                second = view(300+2*180+offset)
                self.assertEqual(track.rewind_pair(first, second), RecoveryPosition(2, -180+offset))
                self.assertIsNone(track.rewind_pair(second, first))
                self.assertIsNone(track.rewind_pair(first, first))
                self.assertIsNone(track.rewind_pair(first, view(300+180+offset)))
            self.assertIsNone(track.locate(view(300, world(20))))
            self.assertIsNone(track.locate(view(300, Image.new("L", (width, 1600), 255))))
            duplicate = SavedPagePositions({0: frames[2], **{i+1: frames[i] for i in range(4)}})
            self.assertIsNone(duplicate.locate(frames[2]))
            # One intact 40px object amid otherwise unrelated text cannot locate a viewport.
            wrong = world(21); wrong.paste(original.crop((0, 470, width, 510)), (0, 470))
            self.assertIsNone(track.locate(view(300, wrong)))

    def test_fresh_edge_witness_can_certify_sparse_overlap_without_accepting_duplicates(self):
        from PIL import Image, ImageDraw

        width, height, stride = 320, 460, 220
        src = Image.frombytes("L", (width, 1300), random.Random(1026).randbytes(width * 1300))
        record = {"content_region": {"x": 0, "y": .02, "width": .95, "height": .9},
                  "window": {"capture_size_pixels": {"width": width, "height": height}}}
        columns = SavedPagePositions.columns(record)
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "test.png"
            def view(i, stripe=False):
                im = src.crop((0, i*stride, width, i*stride+height))
                if stripe:
                    ImageDraw.Draw(im).rectangle((42, 0, 43, height-stride), fill=0)
                im.save(png)
                return RecoveryViewport.read(png, record, columns)
            clean = view(1)
            bank = {0: view(0), 1: view(1, stripe=True), 2: view(2)}
            track = SavedPagePositions(bank)
            self.assertEqual(set(track.positions), {1, 2})
            self.assertIsNone(track.locate(clean))
            track.verify_suffix_edge(clean)
            self.assertEqual(track.positions, {0: -440, 1: -220, 2: 0})
            self.assertEqual(track.rewind_pair(clean, bank[0]), RecoveryPosition(0, -440))
            duplicate = SavedPagePositions({0: clean, 1: clean, 2: bank[2]})
            duplicate.verify_suffix_edge(clean)
            self.assertNotIn(0, duplicate.positions)
            self.assertIsNone(duplicate.locate(clean))

    def test_same_view_requires_fingerprint_and_same_position_text(self) -> None:
        durable = page(0b1010, "A")
        recapture = page(0b1011, "A")
        shifted = page(0b1011, "A", y_offset=0.20)

        self.assertTrue(raw_pages_same_view(recapture, durable))
        self.assertFalse(raw_pages_same_view(shifted, durable))

    def test_image_page_cannot_reanchor_on_fixed_date_or_clock(self) -> None:
        durable = page(10, "long-image")
        durable["blocks"] = [
            {"text": text, "bbox": {"x": 0.015, "y": y, "width": 0.08, "height": 0.02}}
            for text, y in [("2026/10/21", 0.82), ("23:50", 0.52)]
        ]
        self.assertFalse(raw_pages_same_view(durable, durable))
        self.assertIsNone(unique_rewind_anchor(durable, durable, {1: durable, 2: durable}))

    def test_two_rewind_probes_must_form_one_consecutive_durable_sequence(self) -> None:
        durable = {
            5: page(0b00101, "5"),
            6: page(0b00110, "6"),
            7: page(0b00111, "7"),
        }
        first_probe = page(0b00110, "6")
        second_probe = page(0b00101, "5")

        self.assertEqual(unique_rewind_anchor(first_probe, second_probe, durable), 5)

    def test_nonconsecutive_or_ambiguous_probe_sequence_is_rejected(self) -> None:
        durable = {
            5: page(0b00101, "same"),
            6: page(0b00110, "same"),
            7: page(0b00111, "same"),
        }
        first_probe = page(0b00110, "same")
        second_probe = page(0b00101, "same")

        self.assertIsNone(unique_rewind_anchor(first_probe, second_probe, durable))


if __name__ == "__main__":
    unittest.main()
