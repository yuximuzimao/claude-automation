"""Resolve a date to its default or explicitly selected complete capture."""

from datetime import date
import hashlib
import json
from pathlib import Path
import re


LEGACY_HISTORY_GROUP = "wow-infinite-time"


def history_group_root(directory: Path, group_key: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", group_key):
        raise ValueError("invalid history group key")
    return directory if group_key == LEGACY_HISTORY_GROUP else directory / group_key


def history_batch_id(day: date, group_key: str, *, one_line: bool) -> str:
    group_part = "" if group_key == LEGACY_HISTORY_GROUP else f"-{group_key}"
    mode = "one-line" if one_line else "full"
    return f"history-{day:%Y%m%d}{group_part}-{mode}"


def history_day_source(runtime: Path, day: date, *, group_key: str = LEGACY_HISTORY_GROUP) -> tuple[Path, str]:
    standard = history_group_root(runtime / "history-days", group_key) / day.isoformat()
    selection = standard / "selected-source.json"
    if not selection.exists():
        return standard, history_batch_id(day, group_key, one_line=False)

    data = json.loads(selection.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("date") != day.isoformat():
        raise ValueError(f"{day}: invalid history-day selection")
    relative = data.get("capture_runtime")
    if not isinstance(relative, str):
        raise ValueError(f"{day}: selected runtime missing")
    path = Path(relative)
    group_root = history_group_root(Path("experiments/history-one-line"), group_key)
    allowed = (runtime / group_root).resolve()
    source = (runtime / path).resolve()
    batch = history_batch_id(day, group_key, one_line=True)
    if (path.parent != group_root or path.name == ".."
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
    groups = state.get("groups")
    if (state.get("batch_id") != batch or state.get("status") not in {"completed", "analyzed"}
            or state.get("pending_capture") is not None
            or not isinstance(groups, dict) or set(groups) != {group_key}):
        raise ValueError(f"{day}: selected runtime is incomplete or belongs to another group")
    return source, batch
