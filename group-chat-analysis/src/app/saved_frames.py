"""Durable, private screenshot receipts used before offline OCR."""
from __future__ import annotations

from contextlib import contextmanager
from collections import Counter
import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import select
import subprocess
import struct
from datetime import datetime
from math import ceil, floor
from pathlib import Path

from src.app.runtime_deadline import Deadline


@contextmanager
def capture_owner(runtime: Path):
    runtime.mkdir(parents=True, exist_ok=True)
    with (runtime / ".capture.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError("another capture process owns this runtime") from exc
        yield


def has_page(raw: Path) -> bool:
    return raw.exists() or raw.with_suffix(".frame").exists()


def read_receipt(raw: Path, batch: str, group: str, index: int, title: str | None = None) -> dict:
    frame = raw.with_suffix(".frame")
    meta = json.loads((frame / "meta.json").read_text())
    if (meta["batchID"], meta["groupKey"], meta["pageIndex"]) != (batch, group, index):
        raise ValueError(f"screenshot identity mismatch: {frame}")
    if not meta["window"]["title"] or (title and meta["window"]["title"] != title):
        raise ValueError(f"screenshot window mismatch: {frame}")
    datetime.fromisoformat(meta["capturedAt"].replace("Z", "+00:00"))
    with (frame / "frame.png").open("rb") as image:
        header = image.read(24)
        size = meta["window"]["capture_size_pixels"]
        if (header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR"
                or struct.unpack(">II", header[16:24]) != (size["width"], size["height"])):
            raise ValueError(f"invalid screenshot dimensions: {frame}")
        image.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: image.read(262144), b""):
            digest.update(chunk)
    if digest.hexdigest() != meta["pngSHA256"]:
        raise ValueError(f"screenshot checksum mismatch: {frame}")
    _bound_seam(frame, meta)
    return meta


def one_line_bottom_is_complete(previous: Path, following: Path, region: dict,
                                 last_line_y: float, next_header_y: float, expected_shift: int) -> bool:
    """Confirm an ambiguous bottom message using the matching pixels and the following blank gap."""
    from PIL import Image
    from src.app.pending_scroll_recovery import _fixed_header_end

    with Image.open(previous / "frame.png") as first, Image.open(following / "frame.png") as second:
        a, b = first.convert("RGBA"), second.convert("RGBA")
    if a.size != b.size:
        return False
    width, height = a.size
    pane = (floor(region["x"] * width), floor((1 - region["y"] - region["height"]) * height),
            ceil((region["x"] + region["width"]) * width), floor((1 - region["y"]) * height))
    top = _fixed_header_end(a, b, pane, pane)
    if top is None:
        return False
    left, right = pane[0] + ceil((pane[2] - pane[0]) * .014), pane[2] - 3
    bottom = pane[3]
    last = ceil((1 - last_line_y) * height)
    header = floor((1 - next_header_y) * height)
    if not top < header <= top + (bottom - top)//5 or last > bottom - 2:
        return False

    # A repeated or blank strip is insufficient even if it equals the expected image.
    body = b.crop((left, top, right, bottom))
    stride = body.width * 4
    raster = body.tobytes()
    rows = Counter(raster[i:i+stride] for i in range(0, len(raster), stride))
    matches = 0
    for shift in range(expected_shift - 2, expected_shift + 3):
        height_shared = bottom - (top + shift)
        tail = last - shift
        if not 0 < shift or height_shared < 20 or not top + 3 <= tail < min(top + height_shared, header - 4):
            continue
        reference = a.crop((left, top + shift, right, bottom))
        shared = b.crop((left, top, right, top + height_shared))
        if reference.tobytes() != shared.tobytes():
            continue
        anchors = 0
        for row in range(top, tail):
            start = (row - top)*stride
            packed = raster[start:start+stride]
            if rows[packed] == 1 and max(packed[::4]) - min(packed[::4]) >= 48:
                anchors += 1
        if anchors < 4:
            continue
        low, high = b.crop((left, tail + 2, right, header - 1)).convert("L").getextrema()
        if high - low <= 18:
            matches += 1
    return matches == 1


def _sync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def candidate_attempt(raw: Path):
    """A native success is still provisional until the actual seam is proved."""
    root = raw.parent / ".scroll-candidates"
    root.mkdir(mode=0o700, exist_ok=True)
    attempt = Path(tempfile.mkdtemp(prefix=f"{raw.stem}-", dir=root))
    candidate = attempt / raw.with_suffix(".frame").name
    interrupted = False
    try:
        yield candidate
    except BaseException:
        interrupted = True
        raise
    finally:
        # Native uncertainty produces the regular diagnosis pair beside native output.
        # Preserve that existing public diagnostic path and its one-page repair receipts.
        local = attempt / "scroll-failures"
        if local.is_dir():
            failures = raw.parent / "scroll-failures"
            failures.mkdir(mode=0o700, exist_ok=True)
            for report in local.glob(f"{raw.stem}-*"):
                report.rename(failures / report.name)
                print(f"SCROLL_FAILURE_EVIDENCE {failures / report.name}", flush=True)
            _sync_dir(failures)
        if interrupted or candidate.exists():
            print(f"SCROLL_CANDIDATE_RETAINED {attempt}", flush=True)
        else:
            shutil.rmtree(attempt)
            if not any(root.iterdir()):
                root.rmdir()


def remove_processed_candidates(raw_directory: Path) -> None:
    root = raw_directory / ".scroll-candidates"
    if root.is_dir() and not root.is_symlink():
        shutil.rmtree(root)


def _json_bytes(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _checked_proof(data: bytes, meta: dict) -> dict:
    if hashlib.sha256(data).hexdigest() != meta["seamSHA256"]:
        raise ValueError(f"seam checksum mismatch for page {meta['pageIndex']}")
    seam = json.loads(data)
    index = meta["pageIndex"]
    fields = {"fromPage", "toPage", "fromPNG", "toPNG", "shifts", "scrollPixels", "fromRawSHA256", "fullWidthOverlapRGBAEqual"}
    digests = [seam.get("fromPNG"), seam.get("toPNG")]
    if "fromRawSHA256" in seam:
        digests.append(seam["fromRawSHA256"])
    if (not set(seam) <= fields or seam.get("fromPage") != index - 1 or seam.get("toPage") != index
            or seam.get("toPNG") != meta["pngSHA256"]
            or ("fullWidthOverlapRGBAEqual" in seam and seam["fullWidthOverlapRGBAEqual"] is not True)
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in digests)
            or len(seam.get("shifts", [])) != 1
            or type(seam["shifts"][0]) is not int or seam["shifts"][0] >= 0
            or type(seam.get("scrollPixels")) is not int or seam["scrollPixels"] <= 0):
        raise ValueError(f"invalid certified seam for page {index}")
    return seam


def _bound_seam(frame: Path, meta: dict) -> dict | None:
    if "seamSHA256" not in meta:
        return None  # Legacy receipts and first pages carry no admission certificate.
    try:
        data = (frame / "seam.json").read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"missing certified seam: {frame}") from exc
    return _checked_proof(data, meta)


def read_retained_seam(path: Path, batch: str, group: str, index: int) -> dict:
    record = json.loads(path.read_bytes())
    if (record["batchID"], record["groupKey"], record["pageIndex"]) != (batch, group, index):
        raise ValueError(f"retained seam belongs to a different page: {path}")
    seam = record["seam"]
    return _checked_proof(_json_bytes(seam), {"seamSHA256": record["seamSHA256"],
                                             "pageIndex": index, "pngSHA256": seam["toPNG"]})


def retain_seam(frame: Path, meta: dict) -> None:
    """Create the compact audit record before removing the private screenshot."""
    seam = _bound_seam(frame, meta)
    if seam is None:
        return
    root = frame.parent / "seams"
    if root.is_symlink():
        raise ValueError(f"unsafe seam archive: {root}")
    root.mkdir(mode=0o700, exist_ok=True)
    _sync_dir(frame.parent)
    dest = root / f"page-{meta['pageIndex']:06d}.json"
    if dest.is_symlink():
        raise ValueError(f"unsafe seam archive record: {dest}")
    payload = _json_bytes({"batchID": meta["batchID"], "groupKey": meta["groupKey"],
                           "pageIndex": meta["pageIndex"], "seam": seam, "seamSHA256": meta["seamSHA256"]})
    # Link rather than replace: a conflicting prior certificate must survive a retry.
    with tempfile.NamedTemporaryFile(dir=root, prefix=".seam-", suffix=".tmp") as tmp:
        tmp.write(payload)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, dest)
        except FileExistsError:
            pass
        if dest.read_bytes() != payload:
            raise ValueError(f"conflicting retained seam: {dest}")
        _sync_dir(root)


def publish_candidate(candidate: Path, raw: Path) -> None:
    # Batch lock serializes writers. Never replace a page of uncertain provenance.
    if has_page(raw):
        raise ValueError(f"capture page slot already exists: {raw}")
    receipt = candidate / "meta.json"
    meta = json.loads(receipt.read_text())
    data = (candidate / "seam.json").read_bytes()
    meta["seamSHA256"] = hashlib.sha256(data).hexdigest()
    if _checked_proof(data, meta).get("fullWidthOverlapRGBAEqual") is not True:
        raise ValueError("new capture requires a full-width native overlap proof")
    tmp = candidate / ".bound-receipt.tmp"
    with tmp.open("xb") as f:
        f.write(_json_bytes(meta))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, receipt)
    _sync_dir(candidate)
    _bound_seam(candidate, json.loads(receipt.read_text()))
    candidate.rename(raw.with_suffix(".frame"))
    _sync_dir(raw.parent)
    _sync_dir(candidate.parent)


class FrameSession:
    def __init__(self, binary: Path, cwd: Path):
        self.process = subprocess.Popen(
            [str(binary), "--frame-session"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
        )

    def request(self, args: list[str]) -> tuple[int, str]:
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write((json.dumps(args) + "\n").encode())
        bound = Deadline.from_environment()
        while True:
            if bound:
                bound.check()
                ready, _, _ = select.select([self.process.stdout], [], [], bound.remaining())
                if not ready:
                    raise TimeoutError("screenshot step reached the capture deadline")
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError(f"desktop capture worker exited ({self.process.poll()})")
            message = line.decode().rstrip()
            if message.startswith("FRAME_RESULT "):
                code, _, detail = message.removeprefix("FRAME_RESULT ").partition(" ")
                return int(code), detail
            print(message, flush=True)

    def close(self):
        p = self.process
        if p.stdin:
            p.stdin.close()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        finally:
            if p.stdout:
                p.stdout.close()
