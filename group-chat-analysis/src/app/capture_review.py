"""Evidence-bound handoff from the capture runner to its supervising agent."""

from __future__ import annotations

from datetime import datetime, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zoneinfo import ZoneInfo

from .saved_frames import _sync_dir


REVIEW_EXIT = 22
VERDICTS = ("end", "continue", "uncertain")


def _digest(path: Path) -> str:
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def _write(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            output.close()
            tmp.replace(path)
            _sync_dir(path.parent)
        finally:
            tmp.unlink(missing_ok=True)


def request_path(runtime: Path, batch: str, day: str, pending: dict) -> Path:
    identity = json.dumps([batch, day, pending], sort_keys=True).encode()
    return runtime / "diagnostics/endpoint-review" / hashlib.sha256(identity).hexdigest() / "request.json"


def open_review(path: Path, *, batch: str, day: str, pending: dict, origin_verified: bool,
                reason: str, files: dict[str, Path]) -> None:
    if path.exists():
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    evidence = {}
    for name, source in files.items():
        captured = path.parent / name
        shutil.copyfile(source, captured)
        captured.chmod(0o600)
        with captured.open("rb") as handle:
            os.fsync(handle.fileno())
        evidence[name] = _digest(captured)
    _write(path, {"version": 1, "id": path.parent.name, "batch": batch, "date": day,
                  "pending": pending, "origin_verified": origin_verified, "reason": reason,
                  "evidence": evidence})


def read_review(path: Path, *, batch: str, day: str, pending: dict) -> dict:
    review = json.loads(path.read_text())
    if (review.get("version"), review.get("id"), review.get("batch"), review.get("date"), review.get("pending")) != (
            1, path.parent.name, batch, day, pending):
        raise ValueError("capture review does not match the active pending scroll")
    for name, digest in review["evidence"].items():
        if Path(name).name != name or _digest(path.parent / name) != digest:
            raise ValueError("capture review evidence changed")
    return review


def record_verdict(path: Path, verdict: str, reason: str, at: str) -> None:
    _write(path.parent / f"verdict-{verdict}.json",
           {"id": path.parent.name, "verdict": verdict, "reason": reason, "at": at})


def _receipt_uid(output: str, title: str, due: datetime) -> str | None:
    lines = re.sub(r"\r?\n[ \t]", "", output).splitlines()
    for block in "\n".join(lines).split("BEGIN:VTODO")[1:]:
        values = {}
        for line in block.split("END:VTODO", 1)[0].splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                values[key] = value
        if values.get("SUMMARY", "").replace(r"\,", ",").replace(r"\;", ";") != title:
            continue
        times = {key: value for key, value in values.items() if key.split(";", 1)[0] == "DUE"}
        if not times:
            times = {key: value for key, value in values.items() if key.split(";", 1)[0] == "DTSTART"}
        for key, value in times.items():
            if value == due.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M00Z"):
                return values.get("UID")
            if f"TZID={due.tzinfo.key}" in key.split(";")[1:] and value == due.strftime("%Y%m%dT%H%M00"):
                return values.get("UID")
    return None


def remind_user(path: Path, review: dict) -> dict:
    """Attempt one Mac reminder per batch page, including after an ambiguous send."""
    page = review["pending"]["page_index"]
    receipt = path.parent.parent / f"reminder-page-{page:06d}.json"
    if receipt.exists():
        return json.loads(receipt.read_text())

    due = (datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(minutes=2)).replace(second=0, microsecond=0)
    title = f"群聊补采 {review['date']} 待判断是否到尾（已存 {page} 屏） {path}"
    title = title.replace("｜", "|").replace("\n", " ").replace("\r", " ")
    shared = Path.home() / "WorkBuddy/小爪/data/input.txt"
    payload = f"{title}｜{due:%Y-%m-%d %H:%M}\n"
    result = {"status": "sending", "title": title, "due": due.isoformat()}
    _write(receipt, result)
    try:
        with shared.with_name(".reminder-input.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            shared.write_text(payload, encoding="utf-8")
            if shared.read_text(encoding="utf-8") != payload:
                raise OSError("shared reminder input changed before send")
            sent = subprocess.run(["shortcuts", "run", "创建提醒"], capture_output=True, text=True, timeout=30)
        uid = _receipt_uid(sent.stdout, title, due) if sent.returncode == 0 else None
        result.update(status=("verified" if uid else "unverified" if sent.returncode == 0 else "failed"),
                      uid=uid, exit_code=sent.returncode, stdout=sent.stdout, stderr=sent.stderr)
    except (OSError, subprocess.SubprocessError) as exc:
        result.update(status="failed", error=str(exc))
    _write(receipt, result)
    return result
