"""Pure matching helpers for conservative pending-scroll re-anchoring."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil, floor
from pathlib import Path
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image as Bitmap

from src.normalize.page_reconstruct import DATE_RE


SAME_VIEW_MAX_DISTANCE = 20
POSITION_TOLERANCE = 0.025


def _normalize_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", "", value).casefold()


def _fingerprint_bits(value: object) -> int | None:
    if not isinstance(value, str) or not value.startswith("dhash512:"):
        return None
    hex_value = value.split(":", 1)[1]
    if len(hex_value) != 128:
        return None
    try:
        return int(hex_value, 16)
    except ValueError:
        return None


def fingerprint_distance(left: Mapping[str, object], right: Mapping[str, object]) -> int | None:
    lhs = _fingerprint_bits(left.get("visual_fingerprint"))
    rhs = _fingerprint_bits(right.get("visual_fingerprint"))
    if lhs is None or rhs is None:
        return None
    return (lhs ^ rhs).bit_count()


def _content_blocks(page: Mapping[str, object]) -> list[tuple[str, float, float]]:
    region = page.get("content_region")
    blocks = page.get("blocks")
    if not isinstance(region, Mapping) or not isinstance(blocks, Sequence):
        return []
    try:
        min_x = float(region["x"])
        min_y = float(region["y"])
        max_x = min_x + float(region["width"])
        max_y = min_y + float(region["height"])
    except (KeyError, TypeError, ValueError):
        return []

    result: list[tuple[str, float, float]] = []
    for block in blocks:
        if not isinstance(block, Mapping):
            continue
        bbox = block.get("bbox")
        if not isinstance(bbox, Mapping):
            continue
        try:
            mid_x = float(bbox["x"]) + float(bbox["width"]) / 2.0
            mid_y = float(bbox["y"]) + float(bbox["height"]) / 2.0
        except (KeyError, TypeError, ValueError):
            continue
        if not (min_x <= mid_x <= max_x and min_y <= mid_y <= max_y):
            continue
        text = _normalize_text(block.get("text"))
        if len(text) < 2:
            continue
        result.append((text, mid_x, mid_y))
    return result


def raw_pages_same_view(
    probe: Mapping[str, object],
    durable: Mapping[str, object],
    *,
    maximum_distance: int = SAME_VIEW_MAX_DISTANCE,
    position_tolerance: float = POSITION_TOLERANCE,
) -> bool:
    """Return whether a probe conservatively matches one already-durable viewport.

    dHash alone is not unique enough because adjacent QQ history pages overlap.
    Require at least one/two exact normalized OCR strings at approximately the
    same screen position as an additional same-view signal.
    """

    distance = fingerprint_distance(probe, durable)
    if distance is None or distance > maximum_distance:
        return False

    probe_blocks = _content_blocks(probe)
    durable_blocks = _content_blocks(durable)
    if not probe_blocks or not durable_blocks:
        return False

    used: set[int] = set()
    positional_matches = 0
    for text, x, y in probe_blocks:
        # A sticky date can be the only OCR on several sections of one image.
        # Keep the original sample-count threshold, but never count it or a
        # standalone clock as evidence of which section we are looking at.
        if DATE_RE.fullmatch(text) or re.fullmatch(r"[•.]?\d{1,2}:\d{2}", text):
            continue
        best_index: int | None = None
        best_delta: float | None = None
        for index, (other_text, other_x, other_y) in enumerate(durable_blocks):
            if index in used or text != other_text:
                continue
            dx = abs(x - other_x)
            dy = abs(y - other_y)
            if dx > position_tolerance or dy > position_tolerance:
                continue
            delta = dx + dy
            if best_delta is None or delta < best_delta:
                best_delta = delta
                best_index = index
        if best_index is not None:
            used.add(best_index)
            positional_matches += 1

    required = 1 if min(len(probe_blocks), len(durable_blocks)) < 4 else 2
    return positional_matches >= required


def matching_durable_indices(
    probe: Mapping[str, object],
    durable_pages: Mapping[int, Mapping[str, object]],
) -> set[int]:
    return {
        index
        for index, page in durable_pages.items()
        if raw_pages_same_view(probe, page)
    }


def unique_rewind_anchor(
    first_probe: Mapping[str, object],
    second_probe: Mapping[str, object],
    durable_pages: Mapping[int, Mapping[str, object]],
) -> int | None:
    """Find a unique consecutive durable sequence after two rewind observations.

    Rewinding moves toward newer messages, so page indices must decrease by one:
    the first probe should match N and the next probe N-1.  Return the current
    (second probe) durable index when exactly one such sequence exists.
    """

    first = matching_durable_indices(first_probe, durable_pages)
    second = matching_durable_indices(second_probe, durable_pages)
    pairs = [(left, right) for left in first for right in second if right == left - 1]
    if len(pairs) != 1:
        return None
    return pairs[0][1]


@dataclass
class RecoveryViewport:
    """Native bitmap rows from the moving chat body, excluding the sticky date."""
    pixels: Bitmap
    top: int
    size: tuple[int, int]
    rows: dict[bytes, int]

    @classmethod
    def read(cls, png: Path, record: dict, columns: tuple[int, int]) -> RecoveryViewport:
        try:
            from PIL import Image
        except ImportError as exc:
            raise ValueError("saved screenshot recovery requires Pillow in the capture Python environment") from exc

        region = record["content_region"]
        expected = record["window"]["capture_size_pixels"]
        with Image.open(png) as image:
            width, height = image.size
            left, right = columns
            top = ceil((1 - region["y"] - region["height"] * .95) * height)
            bottom = floor((1 - region["y"]) * height)
            if ((width, height) != (expected["width"], expected["height"])
                    or not (region["x"] * width <= left < right <= (region["x"] + region["width"]) * width)
                    or not 0 <= top < bottom <= height):
                raise ValueError(f"recovery PNG does not match its calibrated pane: {png}")
            pixels = image.crop((left, top, right, bottom)).convert("L")
        unique = {}
        raster = pixels.tobytes()
        for offset in range(0, len(raster), pixels.width):
            row = raster[offset:offset + pixels.width]
            if max(row) - min(row) >= 32 and len(set(row)) >= 7:
                unique[row] = -1 if row in unique else top + offset // pixels.width
        return cls(pixels, top, (width, height), {row: y for row, y in unique.items() if y >= 0})

    def shifts_to(self, other: RecoveryViewport, *, minimum_span: int = 36) -> set[int]:
        """A shift needs unique textured rows AND matching ink across the overlap."""
        if any(abs(a - b) > 3 for a, b in zip(self.size, other.size)):
            return set()
        votes = defaultdict(list)
        for row, y in self.rows.items():
            if row in other.rows:
                votes[other.rows[row] - y].append(y)
        accepted = set()
        for shift, ys in votes.items():
            if len(ys) < 12 or max(ys) - min(ys) < minimum_span:
                continue
            if self.overlap_agrees(other, shift):
                accepted.add(shift)
        return accepted


    def overlap_agrees(self, other: RecoveryViewport, shift: int) -> bool:
        """Verify a shift supplied by independent landmarks against the full shared ink."""
        from PIL import ImageChops
        if self.pixels.width != other.pixels.width or any(abs(a-b)>3 for a,b in zip(self.size, other.size)):
            return False
        start = max(self.top, other.top - shift)
        end = min(self.top + self.pixels.height, other.top + other.pixels.height - shift)
        if end - start < 64:
            return False
        a = self.pixels.crop((0, start-self.top, self.pixels.width, end-self.top))
        b = other.pixels.crop((0, start+shift-other.top, other.pixels.width, end+shift-other.top))
        mask = ImageChops.darker(a, b).point([255 if v < 190 else 0 for v in range(256)])
        errors = ImageChops.difference(a, b).histogram(mask=mask)
        ink = sum(errors)
        return ink >= 256 and sum(errors[:9]) >= .90 * ink


@dataclass(frozen=True)
class RecoveryPosition:
    page: int
    pixels: int


class SavedPagePositions:
    """Pixel positions on the verified, contiguous suffix ending at the last saved page."""
    def __init__(self, frames: dict[int, RecoveryViewport]):
        self.frames = frames
        last = max(frames)
        self.positions = {last: 0}
        self._extend_saved_links()

    def _extend_saved_links(self):
        for i in range(min(self.positions), min(self.frames), -1):
            shifts = self.frames[i-1].shifts_to(self.frames[i])
            if len(shifts) != 1:
                break
            shift, = shifts
            if shift >= 0:
                break
            self.positions[i-1] = self.positions[i] + shift

    def verify_suffix_edge(self, probe: RecoveryViewport):
        """A fresh zero-offset view can bridge a sparse seam between adjacent saved pages."""
        edge = min(self.positions)
        if edge-1 not in self.frames:
            return
        current = self.frames[edge]
        previous = self.frames[edge-1]
        if current.shifts_to(probe, minimum_span=100) != {0}:
            return
        offsets = previous.shifts_to(probe)
        if len(offsets) != 1:
            return
        shift, = offsets
        if shift >= 0 or not previous.overlap_agrees(current, shift):
            return
        direct = previous.shifts_to(current)
        if direct and direct != offsets:
            return
        self.positions[edge-1] = self.positions[edge] + shift
        self._extend_saved_links()

    @staticmethod
    def columns(record: dict) -> tuple[int, int]:
        region = record["content_region"]
        width = record["window"]["capture_size_pixels"]["width"]
        return (ceil((region["x"] + region["width"] * .008) * width),
                floor((region["x"] + region["width"] * .51) * width))

    def locate(self, probe: RecoveryViewport) -> RecoveryPosition | None:
        positions = set()
        matched_pages = set()
        for i, frame in self.frames.items():
            shifts = frame.shifts_to(probe)
            if not shifts:
                continue
            if i not in self.positions or len(shifts) != 1:
                return None
            shift, = shifts
            positions.add(self.positions[i] - shift)
            matched_pages.add(i)
        if len(positions) != 1:
            return None
        position, = positions
        distances = {i: abs(n-position) for i, n in self.positions.items()}
        closest = min(distances.values())
        nearest = [i for i, distance in distances.items() if distance == closest]
        if len(nearest) != 1 or nearest[0] not in matched_pages:
            return None
        page = nearest[0]
        # A short run shared by an avatar or repeated header cannot locate a live view.
        if self.frames[page].shifts_to(probe, minimum_span=100) != {self.positions[page] - position}:
            return None
        return RecoveryPosition(page, position)

    def rewind_pair(self, first: RecoveryViewport, second: RecoveryViewport) -> RecoveryPosition | None:
        a, b = self.locate(first), self.locate(second)
        if a is None or b is None or a.page != b.page + 1 or a.pixels <= b.pixels:
            return None
        shift = a.pixels - b.pixels
        overlap = min(first.top + first.pixels.height, second.top + second.pixels.height - shift) - max(first.top, second.top - shift)
        direct = first.shifts_to(second)
        if overlap < 64 or (direct and direct != {shift}):
            return None
        return b
