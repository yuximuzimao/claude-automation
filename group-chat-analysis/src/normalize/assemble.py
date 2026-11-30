"""Assemble capture pages into conservative schema-shaped message records."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Iterable

from src.store import MESSAGE_SCHEMA_VERSION, MESSAGE_SOURCE, validate_message_record

from .overlap import Message, merge_capture_order_pages
from .page_reconstruct import (
    BBox,
    PageFragment,
    PageMessageCandidate,
    PageReconstruction,
    reconstruct_page,
    validate_capture_page,
)


class BatchAssemblyError(ValueError):
    """Raised when capture pages cannot form one safe ordered batch."""


@dataclass(frozen=True)
class AssembledBatch:
    batch_id: str
    group_key: str
    group_display: str | None
    records: tuple[dict[str, object], ...]
    page_reconstructions: tuple[PageReconstruction, ...]
    overlap_count: int
    unresolved_fragments: tuple[PageFragment, ...] = ()


def _fragment_content(fragment: PageFragment) -> str | None:
    lines = [line for line in fragment.text.splitlines() if line.strip()]
    if not lines:
        return None
    if fragment.sender_display is not None or fragment.timestamp_text is not None:
        if len(lines) < 2:
            return None
        return "\n".join(lines[1:]).strip() or None
    return "\n".join(lines).strip() or None


def _fragment_candidate(fragment: PageFragment) -> PageMessageCandidate | None:
    if fragment.kind == "header_only":
        return None
    content = _fragment_content(fragment)
    if not content:
        return None
    return PageMessageCandidate(
        sender_display=fragment.sender_display,
        timestamp_text=fragment.timestamp_text,
        timestamp=fragment.timestamp,
        message_date=fragment.message_date,
        message_type="text",
        content_text=content,
        ocr_confidence=None,
        observed_at=fragment.observed_at,
        page_index=fragment.page_index,
        bbox=fragment.bbox,
        fragment_kind=fragment.kind,
    )


def _page_candidates(reconstruction: PageReconstruction) -> list[PageMessageCandidate]:
    candidates = list(reconstruction.messages)
    candidates.extend(
        candidate
        for fragment in reconstruction.fragments
        if (candidate := _fragment_candidate(fragment)) is not None
    )
    # Raw QQ visual y increases upward; lower items are older. Sorting by mid-y
    # therefore produces the chronological old-to-new order required by overlap.
    candidates.sort(key=lambda item: item.bbox.mid_y)
    return candidates


def _message_from_candidate(candidate: PageMessageCandidate) -> Message:
    return Message(
        content_text=candidate.content_text,
        sender_display=candidate.sender_display,
        timestamp_text=candidate.timestamp_text,
        timestamp=candidate.timestamp,
        message_date=candidate.message_date,
        message_type=candidate.message_type,
        ocr_confidence=candidate.ocr_confidence,
        fragment_kind=candidate.fragment_kind,
    )


def _bbox_dict(bbox: BBox) -> dict[str, float]:
    return {
        "x": bbox.x,
        "y": bbox.y,
        "width": bbox.width,
        "height": bbox.height,
    }


ConfirmBottom = Callable[[PageFragment, PageMessageCandidate], bool]


def _one_line_messages(reconstructions: tuple[PageReconstruction, ...], confirm_bottom: ConfirmBottom | None) -> tuple[
    list[tuple[PageMessageCandidate, list[PageMessageCandidate | PageFragment]]],
    int,
    tuple[PageFragment, ...],
]:
    pages = [list(page.messages) for page in reconstructions]
    unresolved = {id(fragment): fragment for page in reconstructions for fragment in page.fragments}
    sources: dict[int, list[PageMessageCandidate | PageFragment]] = {}
    for index, (newer, older) in enumerate(zip(reconstructions, reconstructions[1:])):
        newer_items = (*newer.messages, *newer.fragments)
        older_items = (*older.messages, *older.fragments)
        if not newer_items or not older_items:
            continue
        bottom = min(newer_items, key=lambda item: item.bbox.mid_y)
        top = max(older_items, key=lambda item: item.bbox.mid_y)
        if (not isinstance(bottom, PageFragment) or bottom.kind not in {"bottom", "header_only"}
                or not bottom.sender_display or not bottom.timestamp_text
                or bottom.message_date != top.message_date):
            continue
        candidate = _fragment_candidate(bottom)
        prefix = candidate.content_text.splitlines() if candidate is not None else []
        if isinstance(top, PageMessageCandidate):
            same_header = (bottom.sender_display, bottom.timestamp_text) == (top.sender_display, top.timestamp_text)
            if top.message_type != "text" or not top.sender_display or not top.timestamp_text:
                continue
            if same_header and top.content_text.splitlines()[:len(prefix)] == prefix:
                sources[id(top)] = [bottom, top]
                unresolved.pop(id(bottom))
            elif not same_header and candidate is not None and confirm_bottom and confirm_bottom(bottom, top):
                completed = replace(candidate, fragment_kind=None)
                pages[index].append(completed)
                unresolved.pop(id(bottom))
            continue
        if top.kind != "top" or candidate is None:
            continue
        # Without a following header the leading text may itself continue off-screen.
        if not any(item.bbox.mid_y < top.bbox.mid_y and item.sender_display and item.timestamp_text
                   for item in older_items):
            continue
        suffix = top.text.splitlines()
        shared = next((length for length in range(min(len(prefix), len(suffix)), 0, -1)
                       if prefix[-length:] == suffix[:length]), 0)
        if not shared or (shared == 1 and len("".join(suffix[0].split())) < 4):
            continue
        completed = replace(candidate, content_text="\n".join(prefix + suffix[shared:]), fragment_kind=None)
        pages[index].append(completed)
        sources[id(completed)] = [bottom, top]
        unresolved.pop(id(bottom))
        unresolved.pop(id(top))

    messages = []
    seen: dict[tuple[str, str, str, str | None], list[PageMessageCandidate | PageFragment]] = {}
    duplicates = 0
    for page in reversed(pages):
        for item in sorted(page, key=lambda candidate: candidate.bbox.mid_y):
            refs = sources.get(id(item), [item])
            if item.message_type == "text" and item.sender_display and item.timestamp_text:
                key = (item.sender_display, item.timestamp_text, item.content_text, item.message_date)
                if key in seen:
                    seen[key].extend(refs)
                    duplicates += 1
                    continue
                seen[key] = refs
            messages.append((item, refs))
    return messages, duplicates, tuple(unresolved.values())


def assemble_capture_pages(
    pages: Iterable[object], *, one_line: bool = False, confirm_bottom: ConfirmBottom | None = None
) -> AssembledBatch:
    validated = [validate_capture_page(page) for page in pages]
    if not validated:
        raise BatchAssemblyError("at least one capture page is required")

    validated.sort(key=lambda page: page["page_index"])
    actual_indices = [page["page_index"] for page in validated]
    first_index = actual_indices[0]
    expected_indices = list(range(first_index, first_index + len(validated)))
    if actual_indices != expected_indices:
        raise BatchAssemblyError("capture page_index values for one group must be contiguous")

    batch_ids = {page["batch_id"] for page in validated}
    group_keys = {page["group_key"] for page in validated}
    group_displays = {page["group_display"] for page in validated}
    if len(batch_ids) != 1 or len(group_keys) != 1 or len(group_displays) != 1:
        raise BatchAssemblyError("all capture pages must belong to the same batch/group/display")

    batch_id = next(iter(batch_ids))
    group_key = next(iter(group_keys))
    group_display = next(iter(group_displays))
    if not isinstance(batch_id, str) or not batch_id:
        raise BatchAssemblyError("batch_id is required")
    if not isinstance(group_key, str) or not group_key:
        raise BatchAssemblyError("group_key is required")
    if group_display is not None and not isinstance(group_display, str):
        raise BatchAssemblyError("group_display must be a string or null")

    reconstructions_list: list[PageReconstruction] = []
    inherited_date = None
    for page in validated:
        reconstruction = reconstruct_page(page, inherited_date=inherited_date)
        reconstructions_list.append(reconstruction)
        inherited_date = reconstruction.ending_date
    reconstructions = tuple(reconstructions_list)
    unresolved_fragments = ()
    if one_line:
        messages, overlap_count, unresolved_fragments = _one_line_messages(reconstructions, confirm_bottom)
    else:
        message_pages: list[list[Message]] = []
        candidate_by_message_id: dict[int, PageMessageCandidate] = {}
        for reconstruction in reconstructions:
            message_page: list[Message] = []
            for candidate in _page_candidates(reconstruction):
                message = _message_from_candidate(candidate)
                message_page.append(message)
                candidate_by_message_id[id(message)] = candidate
            message_pages.append(message_page)

        merged, overlaps = merge_capture_order_pages(message_pages)
        messages = [(candidate_by_message_id[id(message)], [candidate_by_message_id[id(message)]])
                    for message in merged]
        overlap_count = sum(match.count for match in overlaps if match is not None)
    records: list[dict[str, object]] = []
    for sequence, (candidate, refs) in enumerate(messages):
        record: dict[str, object] = {
            "schema_version": MESSAGE_SCHEMA_VERSION,
            "record_id": f"{batch_id}:{group_key}:{sequence}",
            "batch_id": batch_id,
            "group_key": group_key,
            "group_display": group_display,
            "sequence": sequence,
            "sender_display": candidate.sender_display,
            "timestamp": candidate.timestamp,
            "message_date": candidate.message_date,
            "timestamp_text": candidate.timestamp_text,
            "message_type": candidate.message_type,
            "content_text": candidate.content_text,
            "ocr_confidence": candidate.ocr_confidence,
            "observed_at": candidate.observed_at,
            "source": MESSAGE_SOURCE,
            "capture_refs": [
                {
                    "page_index": part.page_index,
                    "bbox": _bbox_dict(part.bbox),
                }
                for part in refs
            ],
        }
        validate_message_record(record)
        records.append(record)

    return AssembledBatch(
        batch_id=batch_id,
        group_key=group_key,
        group_display=group_display,
        records=tuple(records),
        page_reconstructions=reconstructions,
        overlap_count=overlap_count,
        unresolved_fragments=unresolved_fragments,
    )
