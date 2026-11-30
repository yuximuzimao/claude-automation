"""Pure matching helpers for conservative pending-scroll re-anchoring."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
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
    repeated_rows: frozenset[bytes]
    native_png: bytes
    pane_box: tuple[int, int, int, int]
    landmarks: tuple[range, ...]
    wide_rows: frozenset[int]
    distributed_body: bool

    def identical_pixels(self, other: RecoveryViewport) -> bool:
        """Equality of the full decoded native-size RGBA rasters, independent of registration."""
        from PIL import Image
        if self.size != other.size:
            return False
        if self.native_png == other.native_png:
            return True
        # Different compression or ancillary PNG chunks can still encode
        # identical pixels. Compare every channel, including alpha.
        with Image.open(BytesIO(self.native_png)) as a, Image.open(BytesIO(other.native_png)) as b:
            return a.convert("RGBA").tobytes() == b.convert("RGBA").tobytes()

    def equal_full_body_overlap(self, other: RecoveryViewport, shift: int) -> bool:
        """Certify formal content at a known displacement using every native RGBA channel.

        Position estimation may tolerate isolated animation. Publication must also
        verify the full calibrated width, including text outside the landmark column.
        """
        from PIL import Image
        left, a_top, right, a_bottom = self.pane_box
        other_left, b_top, other_right, b_bottom = other.pane_box
        if (left, right) != (other_left, other_right) or any(abs(a-b) > 3 for a,b in zip(self.size, other.size)):
            return False
        with Image.open(BytesIO(self.native_png)) as first, Image.open(BytesIO(other.native_png)) as second:
            a, b = first.convert("RGBA"), second.convert("RGBA")
            divider = _fixed_header_end(a, b, self.pane_box, other.pane_box)
            if divider is not None:
                a_top = b_top = divider
            start = max(a_top, b_top - shift)
            end = min(a_bottom, b_bottom - shift)
            if end - start < 64:
                return False
            before = a.crop((left, start, right, end))
            after = b.crop((left, start + shift, right, end + shift))
            return before.tobytes() == after.tobytes()

    @classmethod
    def read(cls, png: Path, record: dict, columns: tuple[int, int]) -> RecoveryViewport:
        try:
            from PIL import Image
        except ImportError as exc:
            raise ValueError("saved screenshot recovery requires Pillow in the capture Python environment") from exc

        region = record["content_region"]
        expected = record["window"]["capture_size_pixels"]
        native_png = png.read_bytes()
        with Image.open(BytesIO(native_png)) as image:
            width, height = image.size
            left, right = columns
            top = ceil((1 - region["y"] - region["height"] * .95) * height)
            bottom = floor((1 - region["y"]) * height)
            if ((width, height) != (expected["width"], expected["height"])
                    or not (region["x"] * width <= left < right <= (region["x"] + region["width"]) * width)
                    or not 0 <= top < bottom <= height):
                raise ValueError(f"recovery PNG does not match its calibrated pane: {png}")
            pane_box = (max(0, floor(region["x"] * width)),
                        max(0, floor((1 - region["y"] - region["height"]) * height)),
                        min(width, ceil((region["x"] + region["width"]) * width)),
                        min(height, ceil((1 - region["y"]) * height)))
            pixels = image.crop((left, top, right, bottom)).convert("L")
        unique = {}
        regions = []
        first = last = None
        dense_rows = 0
        quarter = max(1, pixels.width // 4)
        text_start = pixels.width // 11  # Exclude the avatar gutter when choosing text landmarks.
        band_gap = max(8, pixels.height // 64)
        raster = pixels.tobytes()
        for offset in range(0, len(raster), pixels.width):
            row = raster[offset:offset + pixels.width]
            body = row[text_start:]
            if max(body) - min(body) < 32 or len(set(body)) < 7:
                continue
            y = top + offset // pixels.width
            unique[row] = -1 if row in unique else y
            if last is None or y - last > band_gap:
                if last is not None and last - first >= 5:
                    regions.append(range(first, last + 1))
                first = y
            last = y
            if (max(row[:quarter]) - min(row[:quarter]) >= 32 and
                    max(row[-quarter:]) - min(row[-quarter:]) >= 32):
                dense_rows += 1
        if last is not None and last - first >= 5:
            regions.append(range(first, last + 1))
        # A textured scene clipped on all sides can be registered by its separated
        # samples. A single bounded object floating on a blank viewport cannot.
        full_bleed = (dense_rows >= pixels.height // 2 and regions
                      and regions[0].start <= top + 2 and regions[-1].stop >= bottom - 2)
        wide_rows = set()
        if full_bleed:
            # A repeating full-pane wallpaper plus one moving sticker is still
            # only one landmark. Require independently unique rows at both sides.
            unique_lanes = []
            for x in (0, pixels.width - quarter):
                lane = {}
                for offset in range(0, len(raster), pixels.width):
                    key = raster[offset+x:offset+x+quarter]
                    if max(key) - min(key) >= 32 and len(set(key)) >= 7:
                        lane[key] = -1 if key in lane else top + offset // pixels.width
                unique_lanes.append({y for y in lane.values() if y >= 0})
            wide_rows = unique_lanes[0] & unique_lanes[1]
        return cls(pixels, top, (width, height), {row: y for row, y in unique.items() if y >= 0},
                   frozenset(row for row, y in unique.items() if y < 0),
                   native_png, pane_box, tuple(regions), frozenset(wide_rows), _distributed_edges(_edges(pixels)))

    def _independent_landmarks(self, ys: list[int], offset: int = 0) -> bool:
        if self.wide_rows and sum(y + offset in self.wide_rows for y in ys) >= 12:
            return True
        # A partial avatar cap at the edge of a second message is not an
        # independent source of evidence for a repeated sticker in the first.
        return sum(sum(y + offset in region for y in ys) >= 8 for region in self.landmarks) >= 2

    def _has_exclusive_rows_outside(self, other: RecoveryViewport, start: int, end: int, required: int) -> bool:
        count = 0
        for row, y in self.rows.items():
            if (y < start or y >= end) and row not in other.rows and row not in other.repeated_rows:
                count += 1
                if count >= required:
                    return True
        return False

    def _crosses_viewport_edges(self, other: RecoveryViewport, shift: int) -> bool:
        # A complete isolated object animated inside an otherwise fixed view can produce
        # many exact matching rows, even in multiple separated bands. A genuine scroll
        # can additionally expose new detail and retire old detail at the two edges.
        start = max(self.top, other.top - shift)
        end = min(self.top + self.pixels.height, other.top + other.pixels.height - shift)
        needed = min(4, abs(shift))
        return (self._has_exclusive_rows_outside(other, start, end, needed)
                and other._has_exclusive_rows_outside(self, start + shift, end + shift, needed))

    def shifts_to(self, other: RecoveryViewport, *, minimum_span: int = 36) -> set[int]:
        """Return every displacement with independent landmarks and compatible shared detail."""
        if (not self.distributed_body or not other.distributed_body
                or any(abs(a - b) > 3 for a, b in zip(self.size, other.size))):
            return set()
        votes = defaultdict(list)
        for row, y in self.rows.items():
            if row in other.rows:
                votes[other.rows[row] - y].append(y)
        accepted = set()
        for shift, ys in votes.items():
            if len(ys) < 12 or max(ys) - min(ys) < minimum_span:
                continue
            if (self._independent_landmarks(ys) and other._independent_landmarks(ys, shift)
                    and (shift == 0 or self._crosses_viewport_edges(other, shift))
                    and self.overlap_agrees(other, shift)):
                accepted.add(shift)
        return accepted

    def overlap_agrees(self, other: RecoveryViewport, shift: int) -> bool:
        """Verify the proposed shift over the entire shared body, giving blank pixels no vote."""
        from PIL import ImageChops
        if self.pixels.width != other.pixels.width or any(abs(a - b) > 3 for a, b in zip(self.size, other.size)):
            return False
        start = max(self.top, other.top - shift)
        end = min(self.top + self.pixels.height, other.top + other.pixels.height - shift)
        if end - start < 64:
            return False
        a = self.pixels.crop((0, start - self.top, self.pixels.width, end - self.top))
        b = other.pixels.crop((0, start + shift - other.top, other.pixels.width, end + shift - other.top))
        # A featureless dark background is no more informative than a white one.
        mask = ImageChops.lighter(_edges(a), _edges(b))
        difference = ImageChops.difference(a, b)
        errors = difference.histogram(mask=mask)
        support = sum(errors)
        if support < 256:
            return False
        agreed = sum(errors[:9])
        stable = ImageChops.multiply(mask, difference.point([255 if v <= 8 else 0 for v in range(256)]))
        if not _distributed_edges(stable):
            return False
        if agreed >= .90 * support:
            return True
        # A local repaint can dominate ink counts on QQ's mostly white background.
        # Verify its spatial extent AND independent, distributed ink outside it.
        residual = ImageChops.subtract(mask, stable)
        return _agrees_except_local_repaint(stable, residual, support, support - agreed)


def _fixed_header_end(a: Bitmap, b: Bitmap, a_box, b_box) -> int | None:
    """Recognize QQ's fixed date strip before comparing moving message pixels.

    The strip has a subtle, opaque, one-pixel divider spanning the full pane and
    lies within its top tenth. Both the divider and the entire strip above it
    must be identical *without* translation. Never exclude a changed header
    prefix, an arbitrary changing patch, or any pixel below the divider.
    """
    left, a_top, right, a_bottom = a_box
    _, b_top, _, b_bottom = b_box
    width = right - left
    top = min(a_top, b_top)
    # The upper hairline can lie at the very start of the calibrated pane.
    # Bound the *lower* hairline to the date-label band; its two preceding
    # background rows distinguish the rule from the return to normal background.
    first_row = max(a_top + max(2, (a_bottom-a_top)//40), b_top + max(2, (b_bottom-b_top)//40))
    limit = min(a_top + (a_bottom-a_top)//10, b_top + (b_bottom-b_top)//10, a_bottom-1, b_bottom-1)
    if first_row >= limit:
        return None
    prefix = a.crop((left, top, right, limit+1)).tobytes()
    stride = width * 4
    candidates = []
    for y in range(first_row, limit):
        i = (y-top)*stride
        line = prefix[i:i+4]
        background = prefix[i-stride:i-stride+4]
        if (line == background or line[3] != 255 or background[3] != 255
                or max(abs(v-w) for v,w in zip(line[:3],background[:3])) > 24):
            continue
        if prefix[i:i+stride] != line*width or prefix[i-2*stride:i] != background*(2*width):
            continue
        following = prefix[i+stride:i+2*stride]
        if sum(following[j:j+4] == background for j in range(0, stride, 4)) < width//2:
            continue
        end = y + 1
        # The calibrated sticky date strip remains at a fixed screen location.
        if b.crop((left, top, right, end)).tobytes() == prefix[:(end-top)*stride]:
            candidates.append(end)
    return candidates[0] if len(candidates) == 1 else None


def _edges(image: Bitmap) -> Bitmap:
    from PIL import ImageChops
    horizontal = ImageChops.difference(image, ImageChops.offset(image, 1, 0))
    vertical = ImageChops.difference(image, ImageChops.offset(image, 0, 1))
    horizontal.paste(0, (0, 0, 1, image.height))
    vertical.paste(0, (0, 0, image.width, 1))
    return ImageChops.lighter(horizontal, vertical).point([255 if v >= 16 else 0 for v in range(256)])


def _distributed_edges(stable: Bitmap) -> bool:
    """Remove the most informative half-height stripe; enough structure must remain.

    The stripe spans the entire width so a horizontally wide sticker (including
    separate texture islands inside it) cannot manufacture independent witnesses.
    Apply the same test to each complete view as well as the aligned overlap:
    clipping the overlap must not turn a lone object into a full-frame landmark.
    """
    width = stable.width
    data = stable.tobytes()
    weights = [data[i:i+width].count(255) for i in range(0, len(data), width)]
    reach = (len(weights) + 1) // 2
    window = peak = sum(weights[:reach])
    for i in range(reach, len(weights)):
        window += weights[i] - weights[i-reach]
        peak = max(peak, window)
    total = sum(weights)
    return total - peak >= max(128, .05 * total)


def _agrees_except_local_repaint(stable: Bitmap, residual: Bitmap, support: int, changed: int) -> bool:
    """Remove at most one compact region, never an arbitrary set of dissenting pixels.

    The removed rectangle is at most 1/3 of overlap width × 1/2 height.
    It must explain 90% of the disagreement; the remaining edges must pass the
    original 90% agreement threshold and have its own distributed support.
    """
    cols, bands = 12, 12
    xs = [i * stable.width // cols for i in range(cols + 1)]
    ys = [i * stable.height // bands for i in range(bands + 1)]
    counts = []
    for y in range(bands):
        counts.append([residual.crop((xs[x], ys[y], xs[x + 1], ys[y + 1])).histogram()[255] for x in range(cols)])
    # A tiny amount of variation elsewhere (antialiasing, a fixed header edge)
    # need not enlarge the region. Pick the rectangle that contains most dissent.
    rw, rh = cols // 3, bands // 2
    removed, x, y = max((sum(sum(row[x:x + rw]) for row in counts[y:y + rh]), x, y)
                        for x in range(cols - rw + 1) for y in range(bands - rh + 1))
    if removed < .90 * changed:
        return False
    rect = (xs[x], ys[y], xs[x + rw], ys[y + rh])
    # Keep the actual bounding box of the disagreement in that region. Blank
    # grid padding must not discard otherwise independent matching landmarks.
    x0, y0, x1, y1 = residual.crop(rect).getbbox()
    rect = (rect[0] + x0, rect[1] + y0, rect[0] + x1, rect[1] + y1)
    excluded_agreed = stable.crop(rect).histogram()[255]
    outside_support = support - excluded_agreed - removed
    outside_agreed = outside_support - (changed - removed)
    if outside_support < 256 or outside_agreed < .90 * outside_support:
        return False
    outside = stable.copy()
    outside.paste(0, rect)
    return _distributed_edges(outside)


@dataclass(frozen=True)
class RecoveryPosition:
    page: int
    # Pixel displacement of the observed features from their positions in this saved page.
    offset: int


class SavedPagePositions:
    """Solve the measured overlaps, anchored locally to the observations being checked.

    Stored pages have nonnegative IDs; negative IDs label fresh observations. An
    edge with shift d means the second scroll position equals the first minus d.
    No path to the *last* saved page is required to identify an earlier anchor:
    returning from the anchor to that last page is a separate verified operation.
    """

    def __init__(self, frames: dict[int, RecoveryViewport]):
        self.frames = frames
        self.saved_edges = []
        for i in sorted(frames):
            if i+1 in frames:
                shifts = frames[i].shifts_to(frames[i+1])
                if len(shifts) == 1:
                    shift, = shifts
                    if shift < 0:
                        self.saved_edges.append((i, i+1, shift))

    @staticmethod
    def columns(record: dict) -> tuple[int, int]:
        region = record["content_region"]
        width = record["window"]["capture_size_pixels"]["width"]
        return (ceil((region["x"] + region["width"] * .008) * width),
                floor((region["x"] + region["width"] * .51) * width))

    def _register(self, probes: tuple[RecoveryViewport, ...]):
        edges = list(self.saved_edges)
        hits = []
        for n, probe in enumerate(probes, 1):
            measured = {}
            for i, frame in self.frames.items():
                shifts = frame.shifts_to(probe)
                if len(shifts) > 1:
                    return None
                if shifts:
                    shift, = shifts
                    edges.append((i, -n, shift))
                    measured[i] = shift
            if not measured:
                return None
            hits.append(measured)

        neighbors = defaultdict(list)
        for a, b, shift in edges:
            neighbors[a].append((b, -shift))
            neighbors[b].append((a, shift))
        positions = {-1: 0}
        todo = [-1]
        while todo:
            a = todo.pop()
            for b, delta in neighbors[a]:
                predicted = positions[a] + delta
                if b in positions:
                    if positions[b] != predicted:
                        return None
                else:
                    positions[b] = predicted
                    todo.append(b)

        # A missing run of saved pages or non-monotone coordinates can represent
        # a repeated object elsewhere in the chat. Do not pick the closest alias.
        pages = sorted(i for i in positions if i >= 0)
        for a, b in zip(pages, pages[1:]):
            shared_height = min(self.frames[a].pixels.height, self.frames[b].pixels.height)
            if b != a+1 or not 0 < positions[b]-positions[a] <= shared_height-64:
                return None
        matches = []
        for n, probe in enumerate(probes, 1):
            if -n not in positions:
                return None
            distances = {i: abs(positions[i] - positions[-n]) for i in pages}
            closest = min(distances.values())
            nearest = [i for i, distance in distances.items() if distance == closest]
            if len(nearest) != 1 or nearest[0] not in hits[n-1]:
                return None
            i = nearest[0]
            shift = hits[n-1][i]
            if self.frames[i].shifts_to(probe, minimum_span=100) != {shift}:
                return None
            matches.append(RecoveryPosition(i, shift))
        return matches, positions

    def locate(self, probe: RecoveryViewport) -> RecoveryPosition | None:
        result = self._register((probe,))
        return result[0][0] if result else None

    def rewind_pair(self, first: RecoveryViewport, second: RecoveryViewport) -> RecoveryPosition | None:
        if first.identical_pixels(second):
            return None
        result = self._register((first, second))
        if result is None:
            return None
        (a, b), positions = result
        shift = positions[-1] - positions[-2]
        direct = first.shifts_to(second)
        overlap = min(first.top + first.pixels.height, second.top + second.pixels.height - shift) - max(first.top, second.top - shift)
        if (a.page != b.page+1 or shift <= 0 or overlap < 64
                or (direct and direct != {shift})):
            return None
        # A path through a probe can locate it, but cannot independently establish
        # that the next wheel moved. Use the two real images or a saved edge.
        left, right = sorted((a.page, b.page))
        if not direct and not any((i, j) == (left, right) for i, j, _ in self.saved_edges):
            return None
        return b
