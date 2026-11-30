"""Resolve a date to its default or explicitly selected complete capture."""

from datetime import date
import hashlib
import json
from pathlib import Path
import re


def history_day_source(runtime: Path, day: date) -> tuple[Path, str]:
    standard = runtime / "history-days" / day.isoformat()
    selection = standard / "selected-source.json"
    if not selection.exists():
        return standard, f"history-{day:%Y%m%d}-full"

    data = json.loads(selection.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("date") != day.isoformat():
        raise ValueError(f"{day}: invalid history-day selection")
    relative = data.get("capture_runtime")
    if not isinstance(relative, str):
        raise ValueError(f"{day}: selected runtime missing")
    path = Path(relative)
    allowed = (runtime / "experiments/history-one-line").resolve()
    source = (runtime / path).resolve()
    batch = f"history-{day:%Y%m%d}-one-line"
    if (len(path.parts) != 3 or path.parts[:2] != ("experiments", "history-one-line")
            or source.parent != allowed or data.get("batch_id") != batch):
        raise ValueError(f"{day}: invalid selected runtime or batch")
    digest = data.get("messages_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"{day}: selected message hash missing")
    with (source / "messages/messages.jsonl").open("rb") as handle:
        actual = hashlib.file_digest(handle, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f"{day}: selected messages changed")
    state = json.loads((source / "state/batch-state.json").read_text(encoding="utf-8"))
    if (state.get("batch_id") != batch or state.get("status") not in {"completed", "analyzed"}
            or state.get("pending_capture") is not None):
        raise ValueError(f"{day}: selected runtime is incomplete")
    return source, batch
