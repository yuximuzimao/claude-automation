"""Durable, private screenshot receipts used before offline OCR."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import select
import subprocess
import struct
from datetime import datetime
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
    return meta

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
