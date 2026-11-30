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
                self.assertEqual(track.rewind_pair(first, second), RecoveryPosition(2, -offset))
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
            self.assertEqual(track.locate(clean), RecoveryPosition(1, 0))
            self.assertEqual(track.rewind_pair(clean, bank[0]), RecoveryPosition(0, 0))
            duplicate = SavedPagePositions({0: clean, 1: clean, 2: bank[2]})
            self.assertIsNone(duplicate.locate(clean))

    def test_exact_pixels_do_not_identify_message_index_with_repeated_minute_labels(self):
        from PIL import Image, ImageDraw
        width, height, row = 320, 320, 32
        world = Image.new("RGB", (width, 100*row), "white")
        draw = ImageDraw.Draw(world)
        for n in range(100):
            draw.text((24, n*row+3), "Alice   12:34    same message", fill="black")
        record = {"window":{"capture_size_pixels":{"width":width,"height":height}},
                  "content_region":{"x":0,"y":0,"width":1,"height":1}}
        with tempfile.TemporaryDirectory() as tmp:
            views = []
            for n in (10, 11):
                p = Path(tmp)/f"{n}.png"
                world.crop((0,n*row,width,n*row+height)).save(p)
                views.append(RecoveryViewport.read(p, record, SavedPagePositions.columns(record)))
            first, second = views
            self.assertTrue(first.identical_pixels(second))
            self.assertIsNone(SavedPagePositions({0:first,1:second}).rewind_pair(first,second))

    def test_shared_observation_cannot_prove_its_own_rewind(self):
        from types import SimpleNamespace
        class View:
            top = 0
            pixels = SimpleNamespace(height=780)
            def __init__(self):
                self.shifts = {}
            def shifts_to(self, other, **_):
                return self.shifts.get(other, set())
            def identical_pixels(self, other):
                return self is other
        old, tail, a, b = (View() for _ in range(4))
        tail.shifts[a] = {-20}
        old.shifts[a], old.shifts[b] = {-420}, {-30}
        track = SavedPagePositions({0:old, 1:tail})
        self.assertIsNone(track.rewind_pair(a, b))
        a.shifts[b] = {390}
        self.assertEqual(track.rewind_pair(a, b), RecoveryPosition(0, -30))
        a.shifts[b] = {-390}
        self.assertIsNone(track.rewind_pair(a, b))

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


class PixelEvidenceTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.Image = Image
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.png = Path(temp.name) / "view.png"
        self.record = {"content_region": {"x": 0, "y": 0, "width": 1, "height": 1},
                       "window": {"capture_size_pixels": {"width": 300, "height": 400}}}

    def view(self, image, **save_options):
        image.save(self.png, **save_options)
        return RecoveryViewport.read(self.png, self.record, (0, 300))

    def noise(self, size, seed):
        return self.Image.frombytes("L", size, random.Random(seed).randbytes(size[0]*size[1]))

    def test_exact_full_frame_includes_alpha_chrome_and_unsampled_color_channels(self):
        image = self.Image.new("RGBA", (300, 400), (200, 200, 200, 255))
        first = self.view(image, compress_level=0)
        same = self.view(image, compress_level=9)
        self.assertTrue(first.identical_pixels(same))
        self.assertEqual(first.shifts_to(same), set())  # two identical blank frames cannot locate a scroll
        for color in ((199, 200, 200, 255), (200, 200, 200, 254)):
            copy = image.copy()
            copy.putpixel((299, 0), color)
            self.assertFalse(first.identical_pixels(self.view(copy)))

    def test_content_certificate_checks_every_rgba_channel_across_the_body(self):
        source = self.noise((300, 600), 504).convert("RGBA")
        first = self.view(source.crop((0, 0, 300, 400)))
        after = source.crop((0, 40, 300, 440))
        self.assertTrue(first.equal_full_body_overlap(self.view(after), -40))
        # This single alpha bit at the far right cannot change any grayscale landmark.
        rr, gg, bb, alpha = after.getpixel((298, 200))
        after.putpixel((298, 200), (rr, gg, bb, alpha ^ 1))
        self.assertFalse(first.equal_full_body_overlap(self.view(after), -40))

    def test_exact_full_width_comparison_begins_below_a_verified_fixed_date_strip(self):
        from PIL import ImageDraw
        world = self.noise((300, 650), 505).convert("RGBA")
        def render(pos):
            image = world.crop((0, pos, 300, pos + 400))
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, 299, 21), fill=(245,245,245,255))
            draw.line((0, 2, 299, 2), fill=(234,234,234,255))  # top edge of the date strip
            draw.text((12, 3), "date", fill=(0,0,0,255))
            draw.line((0, 22, 299, 22), fill=(234,234,234,255))
            # Make the row directly under the rule mostly the canvas background.
            draw.rectangle((0, 23, 265, 23), fill=(245,245,245,255))
            return image
        # In a real frame, the first line of moving body must also match after
        # registration; do not silently exclude an extra row below the separator.
        a = render(0)
        b = render(40)
        a.paste(b.crop((0,23,300,24)), (0,63))
        first = self.view(a)
        self.assertTrue(first.equal_full_body_overlap(self.view(b), -40))
        c = b.copy(); c.putpixel((297,23),(255,255,255,255))
        self.assertFalse(first.equal_full_body_overlap(self.view(c), -40))
        changed_header = b.copy(); changed_header.putpixel((10,8),(2,3,4,255))
        self.assertFalse(first.equal_full_body_overlap(self.view(changed_header), -40))

    def test_local_repaint_and_actual_scroll_are_distinct_observations(self):
        # Several separate text bands and a high-contrast media block on a predominantly white surface.
        world = self.Image.new("L", (300, 520), 251)
        for i,y in enumerate((45, 95, 184, 255, 304, 372, 410, 440, 480)):
            world.paste(self.noise((105, 10), 10+i), (92+i%3*32, y))
        world.paste(self.noise((64,82), 101), (22,130))
        new = world.copy()
        new.paste(self.noise((64,82), 102), (22,130))
        original = self.view(world.crop((0, 0, 300, 400)))
        still = self.view(new.crop((0, 0, 300, 400)))
        advanced = self.view(new.crop((0, 32, 300, 432)))
        self.assertFalse(original.identical_pixels(still))
        self.assertEqual(original.shifts_to(still, minimum_span=100), {0})
        self.assertEqual(original.shifts_to(advanced), {-32})
        self.assertEqual(advanced.shifts_to(original), {32})

    def test_moving_one_sticker_does_not_prove_scroll_on_light_or_dark_background(self):
        # A 115×150 sticker moves up 30px. The pointer has no evidence the surrounding chat moved.
        for background in (255, 10):
            with self.subTest(background=background):
                a = self.Image.new("L",(300,400),background)
                b = a.copy()
                sticker = self.noise((115,150),99)
                a.paste(sticker,(45,150))
                b.paste(sticker,(45,120))
                first, second = self.view(a), self.view(b)
                self.assertFalse(first.identical_pixels(second))
                self.assertEqual(first.shifts_to(second, minimum_span=100), set())

    def test_one_sticker_with_separated_textured_bands_stays_unresolved(self):
        for background in (255, 12):
            sticker = self.Image.new("L", (115, 150), background)
            sticker.paste(self.noise((115, 45), 60), (0, 0))
            sticker.paste(self.noise((115, 45), 61), (0, 100))
            a = self.Image.new("L", (300, 400), background)
            b = a.copy()
            a.paste(sticker, (45, 150))
            b.paste(sticker, (45, 120))
            first, second = self.view(a), self.view(b)
            self.assertNotIn(-30, first.shifts_to(second, minimum_span=100))
            self.assertFalse(first.shifts_to(second))
            # Unrelated repaints at the top/bottom make edge-change alone insufficient.
            # Even then the common displaced detail belongs to the one compact object.
            a.paste(self.noise((24, 7), 62), (210, 25))
            b.paste(self.noise((24, 7), 63), (210, 382))
            self.assertFalse(self.view(a).shifts_to(self.view(b), minimum_span=100))

    def test_repeating_blocks_and_fixed_header_do_not_identify_a_position(self):
        a = self.Image.new("L", (300,400), 250)
        row = self.noise((100,12),13)
        for y in range(24,400,30):
            a.paste(row, (72,y))
        b = a.copy(); b.paste(self.noise((260,12),30),(2,0))
        first,second = self.view(a),self.view(b)
        self.assertFalse(first.identical_pixels(second))
        self.assertEqual(first.shifts_to(second),set())

    def test_repeating_wallpaper_with_one_moving_unique_patch_remains_unresolved(self):
        background = self.Image.new("L", (300,400))
        repeat = self.noise((300,10),48)
        for y in range(0,400,10):
            background.paste(repeat,(0,y))
        a,b = background.copy(),background.copy()
        patch = self.noise((115,150), 51)
        a.paste(patch,(45,150))
        b.paste(patch,(45,120))
        self.assertEqual(self.view(a).shifts_to(self.view(b)),set())

    def test_conflicting_directions_are_not_a_verified_scroll(self):
        world = self.noise((300,500), 20)
        a = world.crop((0,50,300,450))
        b = world.crop((0,20,300,420))
        b.paste(world.crop((0,280,300,480)),(0,200))
        self.assertEqual(self.view(a).shifts_to(self.view(b)),set())


if __name__ == "__main__":
    unittest.main()
