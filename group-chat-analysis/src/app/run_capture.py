"""Single formal runtime entry for resumable QQ capture and history backfill."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import argparse
import hashlib
import json
from math import ceil, floor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable

from src.app.saved_frames import (FrameSession, _sync_dir, candidate_attempt, capture_owner, has_page, one_line_bottom_is_complete,
                                  publish_candidate, read_receipt, remove_processed_candidates, retain_seam)
from src.app.runtime_deadline import Deadline, check_environment_deadline
from src.app.capture_review import (
    REVIEW_EXIT, VERDICTS, open_review, read_review, record_verdict, remind_user, request_path,
)

from src.app.pending_scroll_recovery import (
    RecoveryViewport, SavedPagePositions, fingerprint_distance, raw_pages_same_view, unique_rewind_anchor,
    SAME_VIEW_MAX_DISTANCE, _fixed_header_end,
)
from src.app.swift_sources import CAPTURE_STEP_SOURCES
from src.normalize.assemble import AssembledBatch, assemble_capture_pages
from src.normalize.incremental import find_anchor_end, reindex_new_records_after_anchor
from src.normalize.page_reconstruct import page_text_signature, validate_capture_page, visible_history_date
from src.store import BatchStateStore, MessageStore, StateError
from src.store.finalize import finalize_batch, finalize_incremental_batch
from src.store.history_day_source import history_day_source


class CaptureRunError(RuntimeError):
    """Raised when the formal runner cannot safely continue."""


class RecoveryRequired(CaptureRunError):
    """Raised when viewport state is uncertain and automatic scrolling must stop."""


COVERAGE_UNRESOLVED_EXIT = 21


class CoverageUnresolved(RecoveryRequired):
    """The target is safe but the available observations cannot establish a continuous path."""


class SameViewUnresolved(CoverageUnresolved):
    """The original page was verified, but the wheel result is still uncertain."""


class CaptureReviewPending(CaptureRunError):
    def __init__(self, path: Path, reminder: str | None = None):
        self.path = path
        self.reminder = reminder
        super().__init__(str(path))


@dataclass(frozen=True)
class EndpointVerdict:
    review_id: str
    verdict: str
    reason: str


class CaptureNoChange(CaptureRunError):
    """Raised when a verified scroll attempt produced no viewport change."""


class NeedFullBoundaryWheel(CaptureNoChange):
    """A shortened wheel was quiet; end-of-day needs independent normal-size attempts."""


class PostScrollUncertain(CaptureRunError):
    """The worker posted the wheel but could not establish its final position."""


class UnprovenPageOverlap(PostScrollUncertain):
    """A post-wheel candidate could not prove continuous forward coverage."""

    def __init__(self, message: str, attempted_pixels: int):
        super().__init__(message)
        self.attempted_pixels = attempted_pixels


class CaptureRangeExtended(CaptureNoChange):
    """The durable viewport stayed still while QQ extended the history range."""


class CapturePreScrollRejected(CaptureRunError):
    """Raised when capture-step rejected a scroll before any scroll side effect."""


@dataclass(frozen=True)
class CaptureRunConfig:
    batch_id: str
    group_key: str
    expected_title: str
    page_count: int | None
    window_x: float
    window_y: float
    window_width: float
    window_height: float
    scroll_pixels: int = 630
    runtime_root: Path = Path("runtime")
    batch_group_keys: tuple[str, ...] = ()
    boundary_confirmations: int = 2
    max_new_pages: int | None = None
    batch_kind: str = "capture"
    expected_message_date: str | None = None
    defer_ocr: bool = False
    short_step_page: int | None = None
    short_step_pixels: int | None = None
    one_line: bool = False
    endpoint_verdict: EndpointVerdict | None = None
    capture_only: bool = False
    process_only: bool = False


ONE_LINE_OVERLAP_POINTS = 40


@dataclass(frozen=True)
class CaptureRunResult:
    batch_id: str
    status: str
    pages: int
    messages: int
    current_path: Path
    new_pages: int | None = None
    resume_normal_step: bool = False


StepExecutor = Callable[[CaptureRunConfig, str, int, Path, Path | None], None]
Now = Callable[[], str]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class CaptureRunner:
    def __init__(
        self,
        project_root: Path,
        config: CaptureRunConfig,
        *,
        step_executor: StepExecutor | None = None,
        now: Now = utc_now,
        reselect_origin: Callable[[], None] | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.config = config
        self.batch_group_keys = config.batch_group_keys or (config.group_key,)
        self.runtime_root = (
            config.runtime_root
            if config.runtime_root.is_absolute()
            else self.project_root / config.runtime_root
        )
        self.state_store = BatchStateStore(self.runtime_root / "state" / "batch-state.json")
        self.message_store = MessageStore(self.runtime_root / "messages" / "messages.jsonl")
        self.current_path = self.runtime_root / "inbox" / "current.md"
        self.raw_dir = (
            self.runtime_root
            / "raw"
            / self.config.batch_id
            / self.config.group_key
        )
        self.step_executor = step_executor or self._execute_swift_step
        self.now = now
        self._capture_step_binary: Path | None = None
        self._frame_session: FrameSession | None = None
        self._reselect_origin = reselect_origin
        self._confirm_end_page = None

    def _release_desktop(self) -> None:
        if self._frame_session is not None:
            self._frame_session.close()
            self._frame_session = None

    def _finish_desktop_capture(self) -> None:
        self._release_desktop()
        if self.config.defer_ocr and not self.config.process_only:
            print("DESKTOP_RELEASED", flush=True)

    def run(self) -> CaptureRunResult:
        try:
            return self._run()
        finally:
            self._release_desktop()

    def _run(self) -> CaptureRunResult:
        self._validate_config()
        self._confirm_end_page = None
        state = self.state_store.load()
        if self.config.process_only and (
                not state or state["batch_id"] != self.config.batch_id
                or set(state["groups"]) != set(self.batch_group_keys) or state["pending_capture"] is not None
                or not all(group["capture_complete"] for group in state["groups"].values())):
            raise RecoveryRequired("processing-only requires all screenshot pages to be captured through the boundary")
        approved_continue = False
        if self.config.one_line:
            state, approved_continue = self._apply_endpoint_verdict(state)

        if (
            state is not None
            and state["batch_id"] == self.config.batch_id
            and state["status"] in {"completed", "analyzed"}
        ):
            if self.config.capture_only:
                raise CaptureRunError("this batch already has a completed day package")
            return self._rebuild_completed(state)

        state = self.state_store.start_batch(
            self.config.batch_id,
            started_at=self.now(),
            group_keys=list(self.batch_group_keys),
            batch_kind=self.config.batch_kind,
        )
        if state["groups"][self.config.group_key]["capture_complete"]:
            return self._finish_or_report_incomplete(state)

        state = self._reconcile_pending(state)
        self._reject_stray_next_raw(state)
        state, anchor_found = self._mark_incremental_anchor_if_found(state)
        if anchor_found:
            return self._finish_or_report_incomplete(state)
        no_change_streak = 0
        range_extensions = 0
        new_pages = 0
        last_recovered_page: int | None = None
        same_view_retries = 0
        retry_stride = None

        while True:
            check_environment_deadline()
            if (
                self.config.page_count is not None
                and self._captured_pages(state) >= self.config.page_count
            ):
                state = self.state_store.mark_group_capture_complete(
                    self.config.batch_id,
                    self.config.group_key,
                    completed_at=self.now(),
                )
                break
            if (
                self.config.max_new_pages is not None
                and new_pages >= self.config.max_new_pages
            ):
                messages = 0
                if self.config.one_line:
                    self._finish_desktop_capture()
                if self.config.one_line and not self.config.capture_only:
                    self._process_saved_frames()
                    records, _ = self._assemble_all_groups(state)
                    self._write_one_line_report(self.runtime_root / "one-line-preview.json", {
                        "batch_id": self.config.batch_id,
                        "pages": self._captured_pages(state),
                        "messages": records,
                    })
                    messages = len(records)
                return CaptureRunResult(
                    batch_id=self.config.batch_id,
                    status="incomplete",
                    pages=self._captured_pages(state),
                    messages=messages,
                    current_path=self.current_path,
                    new_pages=new_pages,
                )

            pending = state["pending_capture"]
            if pending is None:
                page_index = state["next_page_index"]
                mode = (
                    "current"
                    if state["groups"][self.config.group_key]["last_page_index"] is None
                    else "scroll"
                )
                state = self.state_store.begin_capture(
                    self.config.batch_id,
                    self.config.group_key,
                    page_index,
                    mode=mode,
                    started_at=self.now(),
                )
                pending = state["pending_capture"]
            else:
                page_index = pending["page_index"]
                mode = pending["mode"]
                if pending["group_key"] != self.config.group_key:
                    raise RecoveryRequired("pending capture belongs to another group")
                if mode == "scroll":
                    if self.config.capture_only:
                        state, accepted_page = self._recover_screenshot_scroll(pending, allow_retry=same_view_retries == 0)
                        new_pages += int(accepted_page)
                        same_view_retries = 0 if accepted_page else 1
                        no_change_streak = range_extensions = 0
                        continue
                    if approved_continue:
                        saved_state = self._save_reviewed_view(pending)
                        if saved_state is not None:
                            state = saved_state
                            new_pages += 1
                            approved_continue = False
                            continue
                    allow_rewind = last_recovered_page != page_index
                    if not allow_rewind and not self.config.one_line:
                        raise CoverageUnresolved(
                            f"page {page_index} is still uncertain after recovery and re-read; pending scroll preserved"
                        )
                    # A terminal frame worker cannot take another request. Keep the batch lock
                    # while the existing re-anchor routine probes and verifies the saved origin.
                    self._release_desktop()
                    print(f"SCROLL_RECOVERY_START page={page_index}", flush=True)
                    state, stayed_at_origin = self._recover_pending_scroll(
                        allow_rewind=allow_rewind,
                        allow_same_view_retry=same_view_retries == 0 or approved_continue,
                        allow_review=self.config.one_line and not approved_continue,
                    )
                    approved_continue = False
                    if stayed_at_origin:
                        same_view_retries += 1
                    else:
                        last_recovered_page = page_index
                    self._confirm_end_page = None
                    no_change_streak = 0
                    range_extensions = 0
                    print(f"SCROLL_RECOVERY_VERIFIED reread_page={page_index}", flush=True)
                    continue

            output = self._page_path(page_index)
            previous = self._previous_page_path(state, page_index, mode)
            short_step = mode == "scroll" and page_index == self.config.short_step_page
            step_config = self.config
            if short_step:
                step_config = replace(self.config, scroll_pixels=self.config.short_step_pixels)
            elif last_recovered_page == page_index and retry_stride is not None:
                step_config = replace(self.config, scroll_pixels=retry_stride)
                retry_stride = None  # This adaptive wheel is authorized once for this missing page.
            try:
                self.step_executor(step_config, mode, page_index, output, previous)
            except PostScrollUncertain as exc:
                if isinstance(exc, UnprovenPageOverlap):
                    retry_stride = max(1, exc.attempted_pixels // 2)
                if short_step:
                    raise CoverageUnresolved(f"one-page short step remains uncertain at {page_index}; pending preserved")
                if mode != "scroll" or self.config.expected_message_date is None:
                    raise
                print(f"PENDING_SCROLL page={page_index} source=capture_loop", flush=True)
                # The durable pending intent still names this page. The next loop iteration
                # must recover it (or stop) before another formal wheel can be posted.
                continue
            except CapturePreScrollRejected:
                if mode != "scroll":
                    raise CaptureRunError("pre-scroll rejection is only valid for scroll capture")
                self.state_store.abort_pending_capture(
                    self.config.batch_id,
                    self.config.group_key,
                    page_index,
                    updated_at=self.now(),
                )
                raise RecoveryRequired(
                    "scroll was rejected before any scroll side effect; pending_capture was safely cleared, retry after the viewport is stable"
                )
            except CaptureNoChange as unchanged:
                if mode != "scroll":
                    raise CaptureRunError("no-change is only valid for scroll capture")
                state = self.state_store.record_no_change(
                    self.config.batch_id,
                    self.config.group_key,
                    page_index,
                    updated_at=self.now(),
                )
                if short_step:
                    # The single repair wheel was spent. Neither a verified range
                    # extension nor a quiet short wheel is an end-of-day confirmation.
                    print(f"RESTORE_NORMAL_STEP page={page_index} extended={isinstance(unchanged, CaptureRangeExtended)}", flush=True)
                    return CaptureRunResult(self.config.batch_id, "incomplete", self._captured_pages(state),
                                            0, self.current_path, new_pages=0, resume_normal_step=True)
                if isinstance(unchanged, NeedFullBoundaryWheel):
                    self._confirm_end_page = page_index
                    no_change_streak = 0
                    continue
                if isinstance(unchanged, CaptureRangeExtended):
                    self._confirm_end_page = None
                    no_change_streak = 0
                    range_extensions += 1
                    if range_extensions > 3:
                        raise RecoveryRequired("repeated range extensions without a new page; saved viewport retained")
                    continue
                no_change_streak += 1
                if no_change_streak >= self.config.boundary_confirmations:
                    if self.config.batch_kind == "incremental":
                        raise RecoveryRequired(
                            "history boundary was reached before the previous completed anchor; refusing to complete incremental capture"
                        )
                    state = self.state_store.mark_group_capture_complete(
                        self.config.batch_id,
                        self.config.group_key,
                        completed_at=self.now(),
                    )
                    break
                continue

            captured_at = self._capture_time(output, page_index)
            state = self.state_store.record_page(
                self.config.batch_id,
                self.config.group_key,
                page_index,
                updated_at=captured_at,
            )
            new_pages += 1
            self._confirm_end_page = None
            same_view_retries = 0
            range_extensions = 0
            no_change_streak = 0
            state, anchor_found = self._mark_incremental_anchor_if_found(state)
            if anchor_found:
                break

        return self._finish_or_report_incomplete(state)

    def recover_pending_scroll_by_reanchor(self) -> dict:
        return self._recover_pending_scroll(allow_rewind=True, allow_same_view_retry=True, allow_review=False)[0]

    def _recover_pending_scroll(
        self, *, allow_rewind: bool, allow_same_view_retry: bool, allow_review: bool,
    ) -> tuple[dict, bool]:
        """Re-anchor an unknown post-scroll viewport without trusting its position.

        Recovery never promotes the failed target page. A one-line capture can
        continue from a verified stationary origin. Otherwise, rewind until two
        probes uniquely match two consecutive already-durable pages, then replay
        forward while verifying every durable page until the last known page is
        reached.  Only then is the original pending scroll cleared so the normal
        runner can re-read the missing target page from a known-safe viewport.
        """

        self._validate_config()
        state = self.state_store.load()
        if state is None:
            raise RecoveryRequired("no batch state exists for pending-scroll recovery")
        if state["batch_id"] != self.config.batch_id or state["status"] != "incomplete":
            raise RecoveryRequired("pending-scroll recovery requires the active incomplete batch")
        if set(state["groups"]) != set(self.batch_group_keys):
            raise RecoveryRequired("pending-scroll recovery group set does not match the active batch")

        pending = state["pending_capture"]
        if pending is None or pending["mode"] != "scroll":
            raise RecoveryRequired("there is no pending scroll capture to recover")
        if pending["group_key"] != self.config.group_key:
            raise RecoveryRequired("pending capture belongs to another group")

        pending_index = int(pending["page_index"])
        progress = state["groups"][self.config.group_key]
        last_page_index = progress["last_page_index"]
        if last_page_index is None or pending_index != int(last_page_index) + 1:
            raise RecoveryRequired("pending scroll is not immediately after the last durable page")
        last_page_index = int(last_page_index)
        origin = self._reselect_origin
        self._reselect_origin = None
        if origin:
            if self.config.batch_id != "history-" + (self.config.expected_message_date or "").replace("-", "") + "-full":
                raise RecoveryRequired("date-origin replay requires the canonical batch for the selected date")
            # A replay from the date selector is useful only if the whole saved prefix
            # can be checked. Inspect its identities before disturbing the current window.
            for i in range(last_page_index + 1):
                read_receipt(self._page_path(i), self.config.batch_id, self.config.group_key, i, self.config.expected_title)
        if last_page_index < 1 and origin is None and not self.config.one_line:
            raise CoverageUnresolved("pending-scroll re-anchor needs at least two durable pages")
        if has_page(self._page_path(pending_index)):
            raise RecoveryRequired("pending target raw already exists; use normal pending reconciliation")

        lookback_start = max(0, last_page_index - 12)
        self._process_saved_frames(range(0 if origin else lookback_start, last_page_index + 1))
        durable_pages = {
            index: self._load_expected_raw(self._page_path(index), index)
            for index in range(lookback_start, last_page_index + 1)
        }
        probe_dir = (
            self.runtime_root
            / "diagnostics"
            / ("date-origin-recovery" if origin else "pending-scroll-recovery")
            / self.config.batch_id
            / self.config.group_key
        )
        prior_pair = []
        if origin is None and self.config.defer_ocr and (probe_dir / f"probe-current-{pending_index:06d}.json").is_file():
            rewinds = sorted(probe_dir.glob("probe-rewind-*.json"))
            history = [probe_dir / f"probe-current-{pending_index:06d}.json", *rewinds]
            if len(history) >= 2:
                for path in history[-2:]:
                    if not path.with_suffix(".png").is_file():
                        break
                    try:
                        probe = self._load_recovery_probe(path, int(path.stem.rsplit("-", 1)[1]))
                        columns = SavedPagePositions.columns(durable_pages[last_page_index])
                        image = RecoveryViewport.read(path.with_suffix(".png"), probe, columns)
                    except (OSError, ValueError, CaptureRunError):
                        # Prior probes only add evidence; a partial old diagnostic must never
                        # supersede the new live probe or prevent the normal bounded rewind.
                        prior_pair.clear()
                        break
                    prior_pair.append((probe, image))
        shutil.rmtree(probe_dir, ignore_errors=True)
        probe_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

        recovered = False
        try:
            have_images = self.config.defer_ocr and all(self._page_path(i).with_suffix(".frame").is_dir()
                for i in range(max(0, last_page_index-1), last_page_index+1))
            if origin and not have_images:
                raise CoverageUnresolved("date-origin search requires verified saved tail images")
            if have_images:
                stayed_at_origin = self._recover_from_saved_images(
                    durable_pages, probe_dir, pending_index, prior_pair, origin,
                    allow_rewind=allow_rewind, allow_same_view_retry=allow_same_view_retry, allow_review=allow_review,
                )
            else:
                if not allow_rewind or last_page_index < 1:
                    raise CoverageUnresolved(f"no verified recovery position for page {pending_index}; pending preserved")
                self._recover_from_raw_pages(durable_pages, probe_dir, pending_index)
                stayed_at_origin = False
            state = self.state_store.abort_pending_capture(
                self.config.batch_id,
                self.config.group_key,
                pending_index,
                updated_at=self.now(),
            )
            recovered = True
            if origin:
                local = self.runtime_root / "diagnostics/pending-scroll-recovery" / self.config.batch_id / self.config.group_key
                shutil.rmtree(local, ignore_errors=True)
            return state, stayed_at_origin
        except (CoverageUnresolved, PostScrollUncertain) as exc:
            if allow_review and (probe_dir / f"probe-current-{pending_index:06d}.png").is_file():
                self._request_endpoint_review(pending, probe_dir, exc)
            if isinstance(exc, PostScrollUncertain):
                raise CoverageUnresolved("recovery wheel could not establish its position; pending preserved") from exc
            raise
        finally:
            if recovered or not self.config.defer_ocr:
                shutil.rmtree(probe_dir, ignore_errors=True)
                for parent in (probe_dir.parent, probe_dir.parent.parent):
                    try:
                        parent.rmdir()
                    except OSError:
                        pass
            else:
                print(f"RECOVERY_EVIDENCE {probe_dir}", flush=True)

    def _request_endpoint_review(self, pending: dict, probe_dir: Path, error: Exception) -> None:
        files = {file.name: file for file in sorted(probe_dir.glob("*.png"))
                 if file.stem.startswith(("probe-current-", "same-view-", "extension-confirm-", "probe-rewind-"))}
        self._hold_endpoint_review(pending, error, files)

    def _latest_wheel_report(self, pending: dict) -> Path | None:
        index = pending["page_index"]
        started = datetime.fromisoformat(pending["started_at"])
        wheel_artifacts = []
        for file in (self.raw_dir / "scroll-failures").glob(f"page-{index:06d}-*/comparison.json"):
            observed = datetime.fromisoformat(json.loads(file.read_text())["observedAt"])
            if observed >= started.replace(microsecond=0) and file.stat().st_mtime >= started.timestamp():
                wheel_artifacts.append((observed, file))
        return max(wheel_artifacts)[1] if wheel_artifacts else None

    def _hold_endpoint_review(self, pending: dict, error: Exception, files: dict[str, Path]) -> None:
        index = pending["page_index"]
        last = self._page_path(index - 1).with_suffix(".frame")
        read_receipt(last, self.config.batch_id, self.config.group_key, index - 1, self.config.expected_title)
        path = request_path(self.runtime_root, self.config.batch_id, self.config.expected_message_date, pending)
        files = {"saved.png": last / "frame.png", **files}
        latest = self._latest_wheel_report(pending)
        if latest:
            files.update({f"wheel-{name}": latest.parent / name for name in ("comparison.json", "before.png", "after.png")})
        open_review(path, batch=self.config.batch_id, day=self.config.expected_message_date, pending=pending,
                    origin_verified=isinstance(error, SameViewUnresolved), reason=str(error), files=files)
        raise CaptureReviewPending(path) from error

    def _recover_screenshot_scroll(self, pending: dict, *, allow_retry: bool) -> tuple[dict, bool]:
        """Use verified screenshot receipts and the fixed date strip before body OCR is allowed."""
        from PIL import Image

        self._release_desktop()
        index = pending["page_index"]
        group, batch, title = self.config.group_key, self.config.batch_id, self.config.expected_title
        last = self._page_path(index - 1).with_suffix(".frame")
        receipt = read_receipt(last, batch, group, index - 1, title)
        record = {"window": receipt["window"], "content_region": receipt["region"]}
        columns = SavedPagePositions.columns(record)
        saved_png = last / "frame.png"
        original = RecoveryViewport.read(saved_png, record, columns)
        with Image.open(saved_png) as source:
            original_image = source.convert("RGBA")

        def same_day(path, layout):
            view = RecoveryViewport.read(path, layout, columns)
            if view.size != original.size:
                raise ValueError("screenshot geometry differs")
            with Image.open(path) as source:
                if _fixed_header_end(original_image, source.convert("RGBA"), original.pane_box, view.pane_box) is None:
                    raise ValueError("fixed date strip cannot be verified")
            return view

        with tempfile.TemporaryDirectory(dir=self.runtime_root) as temporary:
            probes = {}
            try:
                observations = []
                for name in ("probe-current", "same-view"):
                    frame = Path(temporary) / f"{name}-{index:06d}.frame"
                    self.step_executor(self.config, "current", index, frame, None)
                    meta = read_receipt(frame, batch, group, index, title)
                    png = frame / "frame.png"
                    probes[f"{frame.stem}.png"] = png
                    observations.append(same_day(png, {"window": meta["window"], "content_region": meta["region"]}))
                first, current = observations
                if first.shifts_to(current, minimum_span=100) != {0}:
                    raise ValueError("passive frames could not be aligned")
                shifts = original.shifts_to(current, minimum_span=100)
                if shifts == {0} and original.shifts_to(first, minimum_span=100) == {0}:
                    if allow_retry:
                        print(f"SAME_VIEW_RETRY page={index} saved_page={index-1} evidence=screenshots", flush=True)
                        return self.state_store.abort_pending_capture(batch, group, index, updated_at=self.now()), False
                    problem = SameViewUnresolved("post-wheel position remains unchanged across independent screenshots")
                else:
                    wheel_report = self._latest_wheel_report(pending)
                    if len(shifts) == 1 and wheel_report:
                        shift, = shifts
                        before = same_day(wheel_report.parent / "before.png", record)
                        after = same_day(wheel_report.parent / "after.png", record)
                        wheel = self._one_line_wheel(last, index)
                        scale = original.size[1] / receipt["window"]["frame_points"]["height"]
                        if (0 < -shift <= round(wheel * scale) + 3 and original.shifts_to(before, minimum_span=100) == {0}
                                and after.shifts_to(current, minimum_span=100) == {0}
                                and original.equal_full_body_overlap(after, shift)
                                and original.equal_full_body_overlap(current, shift)):
                            output = self._page_path(index)
                            self._write_one_line_report(frame / "seam.json", {
                                "fromPage": index-1, "toPage": index, "fromPNG": receipt["pngSHA256"],
                                "toPNG": meta["pngSHA256"], "shifts": [shift], "scrollPixels": wheel,
                                "fullWidthOverlapRGBAEqual": True,
                            })
                            publish_candidate(frame, output)
                            print(f"REVIEWED_FRAME page={index} shift={shift}", flush=True)
                            return self.state_store.record_page(
                                batch, group, index, updated_at=meta["capturedAt"],
                            ), True
                    problem = CoverageUnresolved("post-wheel screenshot does not establish continuous coverage")
            except ValueError as exc:
                problem = CoverageUnresolved(str(exc))
            self._finish_desktop_capture()
            self._hold_endpoint_review(pending, problem, probes)
        raise AssertionError("endpoint review must suspend capture")

    def _apply_endpoint_verdict(self, state: dict | None) -> tuple[dict | None, bool]:
        decision = self.config.endpoint_verdict
        pending = state.get("pending_capture") if state else None
        path = (request_path(self.runtime_root, self.config.batch_id, self.config.expected_message_date, pending)
                if pending and pending["mode"] == "scroll" else None)
        if path is None or not path.is_file():
            if decision:
                raise RecoveryRequired("there is no active endpoint review for this verdict")
            return state, False
        if not decision:
            raise CaptureReviewPending(path)
        if (decision.review_id != path.parent.name or decision.verdict not in VERDICTS or not decision.reason.strip()
                or state["batch_id"] != self.config.batch_id or pending["group_key"] != self.config.group_key
                or has_page(self._page_path(pending["page_index"]))):
            raise RecoveryRequired("endpoint verdict does not match the active missing page")
        review = read_review(path, batch=self.config.batch_id, day=self.config.expected_message_date, pending=pending)
        last = self._page_path(pending["page_index"] - 1)
        receipt = read_receipt(last, self.config.batch_id, self.config.group_key, pending["page_index"] - 1,
                               self.config.expected_title)
        if review["evidence"]["saved.png"] != receipt["pngSHA256"]:
            raise RecoveryRequired("endpoint review no longer matches the last saved screenshot")
        if decision.verdict == "end":
            if "wheel-after.png" not in review["evidence"] or not (
                    review["origin_verified"] or (
                        not self.config.capture_only and self._verify_review_origin(path, review))):
                raise RecoveryRequired("endpoint completion requires a verified original page and post-wheel evidence")
        record_verdict(path, decision.verdict, decision.reason, self.now())
        print(f"CAPTURE_REVIEW_RESOLVED verdict={decision.verdict} request={path}", flush=True)
        if decision.verdict == "uncertain":
            reminder = remind_user(path, review)
            raise CaptureReviewPending(path, reminder["status"])
        if decision.verdict == "continue":
            return state, True
        return self.state_store.mark_group_capture_complete(
            self.config.batch_id, self.config.group_key, completed_at=self.now(), reviewed_pending=pending,
        ), False

    def _verify_review_origin(self, path: Path, review: dict) -> bool:
        evidence = review["evidence"]
        names = sorted(name for name in evidence if name.startswith("extension-confirm-"))
        names.extend(name for name in evidence if name.startswith("same-view-"))
        if len(names) < 2:
            return False
        last = review["pending"]["page_index"] - 1
        durable = self._load_expected_raw(self._page_path(last), last)
        columns = SavedPagePositions.columns(durable)
        frames = {}
        for index in range(last, max(-1, last - 13), -1):
            raw = self._page_path(index)
            png = raw.with_suffix(".frame") / "frame.png"
            if not png.is_file():
                break
            frames[index] = RecoveryViewport.read(png, self._load_expected_raw(raw, index), columns)
        track = SavedPagePositions(frames)
        for name in [*names[-2:], "wheel-after.png"]:
            try:
                view = RecoveryViewport.read(path.parent / name, durable, columns)
            except ValueError:
                return False
            match = track.locate(view)
            if match is None or (match.page, match.offset) != (last, 0):
                return False
        return True

    def _save_reviewed_view(self, pending: dict) -> dict | None:
        """Admit an already-visible next page before issuing any additional wheel."""
        index = pending["page_index"]
        path = request_path(self.runtime_root, self.config.batch_id, self.config.expected_message_date, pending)
        review = read_review(path, batch=self.config.batch_id, day=self.config.expected_message_date, pending=pending)
        if review["origin_verified"] or not {"wheel-before.png", "wheel-after.png"} <= review["evidence"].keys():
            return None

        previous = self._page_path(index - 1)
        durable = self._load_expected_raw(previous, index - 1)
        columns = SavedPagePositions.columns(durable)
        saved = RecoveryViewport.read(path.parent / "saved.png", durable, columns)
        before = RecoveryViewport.read(path.parent / "wheel-before.png", durable, columns)
        if saved.shifts_to(before, minimum_span=100) != {0}:
            return None
        after = RecoveryViewport.read(path.parent / "wheel-after.png", durable, columns)
        shifts = saved.shifts_to(after)
        if len(shifts) != 1:
            return None
        shift, = shifts
        previous_frame = previous.with_suffix(".frame")
        wheel = self._one_line_wheel(previous_frame, index)
        window = durable["window"]
        scale = window["capture_size_pixels"]["height"] / window["frame_points"]["height"]
        if not 0 < -shift <= round(wheel * scale) + 3 or not saved.equal_full_body_overlap(after, shift):
            return None

        with tempfile.TemporaryDirectory(dir=path.parent) as temporary:
            trial = Path(temporary) / f"page-{index:06d}.json"
            self.step_executor(self.config, "current", index, trial, None)
            record = self._load_recovery_probe(trial, index)
            png = trial.with_suffix(".png")
            current = RecoveryViewport.read(png, record, columns)
            if after.shifts_to(current, minimum_span=100) != {0} or not saved.equal_full_body_overlap(current, shift):
                return None
            output = self._page_path(index)
            with candidate_attempt(output) as candidate:
                candidate.mkdir(mode=0o700)
                frame = candidate / "frame.png"
                shutil.copyfile(png, frame)
                with frame.open("rb") as pixels:
                    digest = hashlib.file_digest(pixels, "sha256").hexdigest()
                    os.fsync(pixels.fileno())
                self._write_one_line_report(candidate / "meta.json", {
                    "batchID": self.config.batch_id, "groupKey": self.config.group_key, "pageIndex": index,
                    "capturedAt": record["captured_at"], "window": record["window"], "region": record["content_region"],
                    "fingerprint": record["visual_fingerprint"], "pngSHA256": digest,
                })
                saved_receipt = read_receipt(previous_frame, self.config.batch_id, self.config.group_key, index - 1)
                self._write_one_line_report(candidate / "seam.json", {
                    "fromPage": index-1, "toPage": index, "fromPNG": saved_receipt["pngSHA256"], "toPNG": digest,
                    "shifts": [shift], "scrollPixels": wheel, "fullWidthOverlapRGBAEqual": True,
                })
                publish_candidate(candidate, output)
        state = self.state_store.record_page(
            self.config.batch_id, self.config.group_key, index, updated_at=record["captured_at"],
        )
        print(f"REVIEWED_FRAME page={index} shift={shift}", flush=True)
        return state

    def _load_recovery_probe(self, path: Path, index: int) -> dict:
        raw = self._load_expected_raw(path, index)
        if raw["window"]["title"] != self.config.expected_title:
            raise RecoveryRequired("probe window title does not match the target; pending preserved")
        expected = self.config.expected_message_date
        if expected and str(visible_history_date(raw)) != expected:
            raise RecoveryRequired("live probe could not verify the selected history date; pending preserved")
        return raw

    def _confirm_extension_before_rewind(self, first: Path, index: int) -> bool:
        pending = self.state_store.load()["pending_capture"]
        started_at = datetime.fromisoformat(pending["started_at"])
        failure = None
        for path in (self.raw_dir / "scroll-failures").glob(f"page-{index:06d}-*/comparison.json"):
            evidence = json.loads(path.read_text(encoding="utf-8"))
            observed_at = datetime.fromisoformat(evidence["observedAt"])
            if observed_at >= started_at and (failure is None or observed_at > failure[0]):
                failure = (observed_at, path.parent / "before.png")
        if failure is None or not failure[1].is_file():
            return False
        saved = self._page_path(index - 1).with_suffix(".frame")
        command = [str(self._capture_step_binary or self._build_capture_step()), "--confirm-history-extension",
                   str(saved), str(failure[1])]
        previous = first
        for attempt in range(1, 4):
            check_environment_deadline()
            time.sleep(.3)
            sample = first.parent / f"extension-confirm-{attempt}-{index:06d}.json"
            self.step_executor(self.config, "current", index, sample, None)
            self._load_recovery_probe(sample, index)
            bound = Deadline.from_environment()
            result = subprocess.run(
                [*command, str(previous.with_suffix(".png")), str(sample.with_suffix(".png"))],
                cwd=self.project_root, check=True, capture_output=True, text=True,
                timeout=bound.remaining() if bound else None,
            )
            if result.stdout.strip() == "HISTORY_EXTENDED":
                return True
            previous = sample
        return False

    def _recover_from_saved_images(
        self, durable_pages: dict, probe_dir: Path, pending_index: int, prior_pair=(), origin=None,
        *, allow_rewind: bool, allow_same_view_retry: bool, allow_review: bool,
    ) -> bool:
        last = pending_index - 1
        columns = SavedPagePositions.columns(durable_pages[last])
        frames = {}
        for i in sorted(durable_pages, reverse=True):
            png = self._page_path(i).with_suffix(".frame") / "frame.png"
            if not png.is_file():
                break
            frames[i] = RecoveryViewport.read(png, durable_pages[i], columns)
        track = SavedPagePositions(frames)

        def read_probe(path: Path, index: int):
            raw = self._load_recovery_probe(path, index)
            return RecoveryViewport.read(path.with_suffix(".png"), raw, columns)

        def exact_page(observed, record, target):
            matches = []
            for idx, frame in frames.items():
                distance = fingerprint_distance(record, durable_pages[idx])
                if (distance is not None and distance <= SAME_VIEW_MAX_DISTANCE
                        and frame.shifts_to(observed, minimum_span=100) == {0}):
                    matches.append(idx)
            return matches == [target]

        def saved_page(i):
            if i in frames:
                return frames[i], durable_pages[i]["visual_fingerprint"]
            # The origin path streams the older prefix rather than treating a tail-bank
            # match as globally unique or keeping an entire day's images in memory.
            meta = read_receipt(self._page_path(i), self.config.batch_id, self.config.group_key, i, self.config.expected_title)
            frame = self._admission_view(self._page_path(i).with_suffix(".frame"), meta, columns)
            return frame, meta["fingerprint"]

        def bound_to(observation, record, reference, fingerprint):
            distance = fingerprint_distance(record, {"visual_fingerprint": fingerprint})
            return (distance is not None and distance <= SAME_VIEW_MAX_DISTANCE
                    and reference.shifts_to(observation, minimum_span=100) == {0})

        index = pending_index
        if origin:
            # A new date snapshot may have changed. Check the old date and then the
            # previously saved first viewport after the selector verifies its fields.
            for i in (0, last):
                source = self._load_expected_raw(self._page_path(i), i)
                if (str(visible_history_date(source)) != self.config.expected_message_date
                        or source["window"]["title"] != self.config.expected_title):
                    raise RecoveryRequired("saved prefix does not identify the selected group and date")
            origin()
        path = probe_dir / f"probe-current-{index:06d}.json"
        self.step_executor(self.config, "current", index, path, None)
        view = read_probe(path, index)
        raw = self._load_recovery_probe(path, index)
        if origin is None and self.config.one_line:
            if self._confirm_extension_before_rewind(path, pending_index):
                if not allow_same_view_retry:
                    raise CoverageUnresolved(f"delayed history extension at page {pending_index}; pending preserved")
                print(f"DELAYED_HISTORY_EXTENSION_AT_RECOVERY page={pending_index}", flush=True)
                return True
            samples = sorted(probe_dir.glob(f"extension-confirm-*-{index:06d}.json"))
            if samples:
                path = samples[-1]
                raw = self._load_recovery_probe(path, index)
                view = read_probe(path, index)
            if exact_page(view, raw, last):
                final = probe_dir / f"same-view-{index:06d}.json"
                self.step_executor(self.config, "current", index, final, None)
                final_raw = self._load_recovery_probe(final, index)
                confirmed = read_probe(final, index)
                if exact_page(confirmed, final_raw, last) and view.shifts_to(confirmed, minimum_span=100) == {0}:
                    if not allow_same_view_retry:
                        raise SameViewUnresolved(f"same-view retry limit reached at page {pending_index}; pending preserved")
                    print(f"SAME_VIEW_RETRY page={pending_index} saved_page={last}", flush=True)
                    return True
                path, view, raw = final, confirmed, final_raw
            if allow_review:
                raise CoverageUnresolved("current viewport is not verified as the last saved page")
        if origin is None and (not allow_rewind or last < 1):
            raise CoverageUnresolved(f"page {pending_index} is still uncertain; pending scroll preserved")
        anchor = None
        if origin:
            if not bound_to(view, raw, *saved_page(0)):
                raise CoverageUnresolved("reselected day does not match saved page 0; pending preserved")
            anchor = 0
            print("DATE_ORIGIN_VERIFIED page=0", flush=True)
        elif len(prior_pair) == 2:
            (a, va), (b, vb) = prior_pair
            if (a["page_index"] == b["page_index"]+1 and raw_pages_same_view(raw, b)
                    and vb.shifts_to(view, minimum_span=100) == {0}):
                match = track.rewind_pair(va, view)
                anchor = match.page if match is not None else None
        for n in range(1, min(6, pending_index)+1):
            if anchor is not None:
                break
            check_environment_deadline()
            next_path = probe_dir / f"probe-rewind-{n:02d}-{index-1:06d}.json"
            try:
                self.step_executor(self.config, "rewind", index-1, next_path, path)
            except CaptureNoChange:
                break
            next_view = read_probe(next_path, index-1)
            position = track.rewind_pair(view, next_view)
            anchor = position.page if position is not None else None
            index, path, view = index-1, next_path, next_view
        if anchor is None:
            raise CoverageUnresolved("could not uniquely register two consecutive recovery views; pending preserved")
        if not origin:
            print(f"REANCHOR_PAIR page={anchor}", flush=True)

        for target in range(anchor, last+1):
            ref, fingerprint = saved_page(target)
            raw = self._load_recovery_probe(path, index)
            net_forward = 0
            at_target = bound_to(view, raw, ref, fingerprint)
            if target > anchor and at_target:
                raise CoverageUnresolved(f"two adjacent saved pages look like the same position at {target}; pending preserved")
            if at_target and not origin:
                at_target = exact_page(view, raw, target)
            for attempt in range(6 if origin else 3):
                if at_target:
                    break
                shifts = ref.shifts_to(view, minimum_span=100)
                if len(shifts) > 1 or (not shifts and target == anchor) or shifts == {0}:
                    raise CoverageUnresolved(f"ambiguous location relative to saved page {target}; pending preserved")
                # If the old seam has too few shared landmarks, a source replay
                # approaches inside the already stored interval in smaller verified steps.
                cap = self.config.scroll_pixels
                delta = max(1, cap//2) if origin else cap
                if shifts:
                    delta, = shifts
                mode = "scroll" if delta > 0 else "rewind"
                next_index = index + (1 if delta > 0 else -1)
                if next_index < 0:
                    index = pending_index
                    path = probe_dir / f"reference-{target:06d}-{attempt}.json"
                    self.step_executor(self.config, "current", index, path, None)
                    refreshed = read_probe(path, index)
                    if view.shifts_to(refreshed, minimum_span=100) != {0}:
                        raise CoverageUnresolved("recovery reference moved before correction")
                    view = refreshed
                    next_index = index-1
                # Live frames are native pixels, Quartz wheel geometry is in points.
                scale = raw["window"]["frame_points"]["height"] / raw["window"]["capture_size_pixels"]["height"]
                amount = min(cap, max(1, round(abs(delta)*scale)))
                next_path = probe_dir / f"align-{target:06d}-{attempt}-{next_index:06d}.json"
                check_environment_deadline()
                try:
                    self.step_executor(replace(self.config, scroll_pixels=amount), mode, next_index, next_path, path)
                except (CaptureNoChange, PostScrollUncertain):
                    self.step_executor(self.config, "current", next_index, next_path, None)
                observed = read_probe(next_path, next_index)
                next_raw = self._load_recovery_probe(next_path, next_index)
                offsets = ref.shifts_to(observed, minimum_span=100)
                if len(offsets) > 1 or (shifts and (not offsets or abs(next(iter(offsets))) >= abs(delta))):
                    raise CoverageUnresolved(f"recovery did not verify progress to saved page {target}; pending preserved")
                if origin:
                    # Every relocalization from date start crosses a witnessed interval.
                    # Prior pages can never be skipped merely by encountering a repeated tail.
                    measured = view.shifts_to(observed)
                    derived = {b-a for a in shifts for b in offsets}
                    motion = measured or derived
                    if len(motion) != 1 or (measured and derived and measured != derived):
                        raise CoverageUnresolved(f"origin replay cannot prove movement to saved page {target}; pending preserved")
                    image_shift, = motion
                    if image_shift * delta >= 0:
                        raise CoverageUnresolved(f"origin replay did not move in the intended direction at {target}")
                    net_forward -= image_shift
                    if net_forward > ref.pixels.height - 64:
                        raise CoverageUnresolved(f"origin replay exceeded the possible shared interval at page {target}")
                elif not offsets:
                    raise CoverageUnresolved(f"recovery did not uniquely identify saved page {target}; pending preserved")
                # Only the latest two movements are useful diagnostics during a long
                # non-committing origin traversal; original formal PNGs are untouched.
                if origin and path.name.startswith("align-"):
                    path.unlink(missing_ok=True)
                    path.with_suffix(".png").unlink(missing_ok=True)
                index, path, view, raw = next_index, next_path, observed, next_raw
                at_target = bound_to(view, raw, ref, fingerprint) if origin else exact_page(view, raw, target)
            if not at_target or (origin and target > anchor and net_forward <= 0):
                raise CoverageUnresolved(f"recovery did not align with saved page {target}; pending preserved")
            if origin:
                source_raw = self._load_expected_raw(self._page_path(target), target)
                if page_text_signature(raw) != page_text_signature(source_raw):
                    raise RecoveryRequired(f"reselected date has different visible text at saved page {target}; prefix preserved")
            print(f"REPLAY_VERIFIED page={target} offset_px=0", flush=True)

        final = probe_dir / f"final-{last:06d}.json"
        self.step_executor(self.config, "current", last, final, None)
        final_raw = self._load_recovery_probe(final, last)
        if origin and page_text_signature(final_raw) != page_text_signature(durable_pages[last]):
            raise RecoveryRequired("final date-origin probe has different visible text; prefix preserved")
        if not exact_page(read_probe(final, last), final_raw, last):
            raise CoverageUnresolved("final probe does not verify the original saved scroll origin; pending preserved")
        return False

    def _recover_from_raw_pages(self, durable_pages: dict, probe_dir: Path, pending_index: int) -> None:
        last_page_index = pending_index - 1
        probes: list[tuple[int, dict, Path]] = []
        current_path = probe_dir / f"probe-current-{pending_index:06d}.json"
        self.step_executor(self.config, "current", pending_index, current_path, None)
        current_probe = self._load_recovery_probe(current_path, pending_index)
        probes.append((pending_index, current_probe, current_path))

        anchor_index: int | None = None
        for rewind_number in range(1, 7):
            probe_index = pending_index - rewind_number
            if probe_index < 0:
                break
            previous_probe_path = probes[-1][2]
            output = probe_dir / f"probe-rewind-{rewind_number:02d}-{probe_index:06d}.json"
            try:
                self.step_executor(
                    self.config,
                    "rewind",
                    probe_index,
                    output,
                    previous_probe_path,
                )
            except CaptureNoChange:
                break
            probe = self._load_recovery_probe(output, probe_index)
            probes.append((probe_index, probe, output))
            if len(probes) >= 2:
                anchor_index = unique_rewind_anchor(
                    probes[-2][1],
                    probes[-1][1],
                    durable_pages,
                )
                if anchor_index is not None:
                    break

        if anchor_index is None:
            raise CoverageUnresolved(
                "could not re-anchor on two consecutive durable pages after rewinding; pending scroll preserved"
            )

        current_probe = probes[-1][1]
        if not raw_pages_same_view(current_probe, durable_pages[anchor_index]):
            raise RecoveryRequired("re-anchor sequence did not end on the claimed durable page")

        for target_index in range(anchor_index + 1, last_page_index + 1):
            previous_durable = self._page_path(target_index - 1)
            output = probe_dir / f"replay-{target_index:06d}.json"
            try:
                self.step_executor(
                    self.config,
                    "scroll",
                    target_index,
                    output,
                    previous_durable,
                )
            except CaptureNoChange as exc:
                raise RecoveryRequired(
                    f"re-anchor replay stopped before durable page {target_index}"
                ) from exc
            replay = self._load_recovery_probe(output, target_index)
            if not raw_pages_same_view(replay, durable_pages[target_index]):
                raise RecoveryRequired(
                    f"re-anchor replay did not match durable page {target_index}; pending scroll preserved"
                )

        final_probe_path = probe_dir / f"final-{last_page_index:06d}.json"
        self.step_executor(
            self.config,
            "current",
            last_page_index,
            final_probe_path,
            None,
        )
        final_probe = self._load_recovery_probe(final_probe_path, last_page_index)
        if not raw_pages_same_view(final_probe, durable_pages[last_page_index]):
            raise RecoveryRequired(
                "final recovery viewport does not match the last durable page; pending scroll preserved"
            )

    def _mark_incremental_anchor_if_found(self, state: dict) -> tuple[dict, bool]:
        if self.config.batch_kind != "incremental":
            return state, False
        progress = state["groups"][self.config.group_key]
        if progress["capture_complete"]:
            return state, True
        if progress["last_page_index"] is None:
            return state, False
        anchors = progress["start_anchor"]
        pages = self._load_recorded_pages(state, group_key=self.config.group_key)
        assembled = assemble_capture_pages(pages)
        if find_anchor_end(assembled.records, anchors) is None:
            return state, False
        completed = self.state_store.mark_group_capture_complete(
            self.config.batch_id,
            self.config.group_key,
            completed_at=self.now(),
        )
        return completed, True

    def _finish_or_report_incomplete(self, state: dict) -> CaptureRunResult:
        if not all(
            progress["capture_complete"] for progress in state["groups"].values()
        ):
            return CaptureRunResult(
                batch_id=self.config.batch_id,
                status="incomplete",
                pages=self._captured_pages(state),
                messages=0,
                current_path=self.current_path,
            )

        self._finish_desktop_capture()
        if self.config.capture_only:
            return CaptureRunResult(
                self.config.batch_id, "captured", self._captured_pages(state), 0, self.current_path,
            )
        self._process_saved_frames()
        records, page_count = self._assemble_all_groups(state)
        self._validate_expected_message_date(records)
        finalizer = (
            finalize_incremental_batch
            if self.config.batch_kind == "incremental"
            else finalize_batch
        )
        finalizer(
            state_store=self.state_store,
            message_store=self.message_store,
            batch_id=self.config.batch_id,
            records=records,
            completed_at=self.now(),
            current_destination=self.current_path,
        )
        self._clean_processed_frames()
        return CaptureRunResult(
            batch_id=self.config.batch_id,
            status="completed",
            pages=page_count,
            messages=len(records),
            current_path=self.current_path,
        )

    def _rebuild_completed(self, state: dict) -> CaptureRunResult:
        if state.get("batch_kind") != self.config.batch_kind:
            raise CaptureRunError("completed state batch_kind does not match runner mode")
        if set(state["groups"]) != set(self.batch_group_keys):
            raise CaptureRunError("completed state groups do not match runner groups")
        records, page_count = self._assemble_all_groups(state)
        self._validate_expected_message_date(records)
        finalizer = (
            finalize_incremental_batch
            if self.config.batch_kind == "incremental"
            else finalize_batch
        )
        finalizer(
            state_store=self.state_store,
            message_store=self.message_store,
            batch_id=self.config.batch_id,
            records=records,
            completed_at=self.now(),
            current_destination=self.current_path,
        )
        self._clean_processed_frames()
        return CaptureRunResult(
            batch_id=self.config.batch_id,
            status=str(state["status"]),
            pages=page_count,
            messages=len(records),
            current_path=self.current_path,
        )

    def _validate_expected_message_date(self, records: list[dict[str, object]]) -> None:
        expected = self.config.expected_message_date
        if expected is None:
            return
        if not records:
            raise RecoveryRequired("history-date capture produced no canonical messages")
        observed = {str(record["message_date"]) for record in records if record.get("message_date") is not None}
        if expected not in observed:
            raise RecoveryRequired(
                f"history-date capture did not contain the selected date: expected={expected} observed={sorted(observed)}"
            )
        unexpected = sorted(value for value in observed if value != expected)
        if unexpected:
            raise RecoveryRequired(
                f"history-date capture contains messages from other dates: expected={expected} unexpected={unexpected}"
            )
        for record in records:
            timestamp = record.get("timestamp")
            if timestamp is None:
                continue
            if str(timestamp)[:10] != expected:
                raise RecoveryRequired(
                    f"history-date capture contains an out-of-day timestamp: expected={expected} timestamp={timestamp}"
                )

    def _assemble_all_groups(self, state: dict) -> tuple[list[dict[str, object]], int]:
        records: list[dict[str, object]] = []
        page_count = 0
        for group_key in self.batch_group_keys:
            pages = self._load_recorded_pages(state, group_key=group_key)
            assembled = (self._assemble_one_line_pages(pages, group_key, state["status"])
                         if self.config.one_line else assemble_capture_pages(pages))
            expected = self.config.expected_message_date
            if expected:
                # A date-only image page produces no canonical record to audit.
                for raw, view in zip(pages, assembled.page_reconstructions):
                    if view.body_height is not None or view.ending_date is None:
                        continue
                    if view.ending_date.isoformat() != expected:
                        raise RecoveryRequired(
                            f"history-date page {raw['page_index']} shows {view.ending_date}, expected {expected}"
                        )
            group_records = list(assembled.records)
            if self.config.batch_kind == "incremental":
                group_records = reindex_new_records_after_anchor(
                    group_records,
                    state["groups"][group_key]["start_anchor"],
                )
            records.extend(group_records)
            if self.config.one_line:
                self._write_one_line_report(self._raw_dir(group_key) / "unresolved-fragments.json", {
                    "batch_id": assembled.batch_id,
                    "group_key": group_key,
                    "fragments": [asdict(fragment) for fragment in assembled.unresolved_fragments],
                })
            page_count += len(pages)
        return records, page_count

    def _assemble_one_line_pages(self, pages: list[dict], group_key: str, status: str) -> AssembledBatch:
        proof_path = self._raw_dir(group_key) / "confirmed-bottom-edges.json"
        proofs = {}
        if proof_path.exists():
            saved = json.loads(proof_path.read_text(encoding="utf-8"))
            if saved.get("batch_id") != self.config.batch_id or saved.get("group_key") != group_key:
                raise RecoveryRequired("bottom-edge proof belongs to another batch or group")
            proofs = saved["raw_sha256_pairs"]
        original_count = len(proofs)

        def confirm_bottom(bottom, following):
            index = bottom.page_index
            first = self._page_path(index)
            second = self._page_path(following.page_index)
            key = str(index)
            frames = (first.with_suffix(".frame"), second.with_suffix(".frame"))
            if key not in proofs and (status != "incomplete" or not all(f.is_dir() for f in frames)):
                return False
            hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (first, second)]
            if key in proofs:
                if proofs[key] != hashes:
                    raise RecoveryRequired(f"bottom-edge proof no longer matches raw pages at {index}")
                return True
            meta = read_receipt(first, self.config.batch_id, group_key, index, self.config.expected_title)
            read_receipt(second, self.config.batch_id, group_key, following.page_index, self.config.expected_title)
            window = meta["window"]
            native_scale = window["capture_size_pixels"]["height"] / window["frame_points"]["height"]
            shift = round(self._one_line_wheel(frames[0], following.page_index) * native_scale)
            if not one_line_bottom_is_complete(*frames, meta["region"], bottom.bbox.y, following.bbox.max_y, shift):
                return False
            proofs[key] = hashes
            return True

        result = assemble_capture_pages(pages, one_line=True, confirm_bottom=confirm_bottom)
        if len(proofs) != original_count:
            self._write_one_line_report(proof_path, {
                "batch_id": self.config.batch_id,
                "group_key": group_key,
                "raw_sha256_pairs": proofs,
            })
        return result

    @staticmethod
    def _write_one_line_report(path: Path, report: dict) -> None:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump(report, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
                output.close()
                temporary.replace(path)
                _sync_dir(path.parent)
            finally:
                temporary.unlink(missing_ok=True)

    def _capture_time(self, raw: Path, index: int) -> str:
        if raw.with_suffix(".frame").is_dir():
            meta = read_receipt(raw, self.config.batch_id, self.config.group_key, index, self.config.expected_title)
            if raw.exists():
                self._verify_converted(raw, index, self.config.group_key, meta)
            return meta["capturedAt"]
        return str(self._load_expected_raw(raw, index)["captured_at"])

    def _process_saved_frames(self, recovery_indices: range | None = None) -> None:
        if self.config.capture_only:
            raise CaptureRunError("capture-only cannot run saved-frame OCR")
        groups = (self.config.group_key,) if recovery_indices is not None else self.batch_group_keys
        state = self.state_store.load()
        frames = []
        for key in groups:
            for frame in sorted(self._raw_dir(key).glob("page-*.frame")):
                index = self._index_from_path(frame)
                last = state["groups"][key]["last_page_index"] if state else None
                if last is None or not 0 <= index <= last:
                    raise RecoveryRequired(f"unrecorded screenshot in batch: {frame}")
                if recovery_indices is None or index in recovery_indices:
                    frames.append((frame, key, index))
        if not frames:
            return
        if recovery_indices is None:
            slots = []
            for key in groups:
                last = state["groups"][key]["last_page_index"]
                if last is not None:
                    paths = self._raw_paths_up_to(last, group_key=key, include_frames=True)
                    slots.extend(self._index_from_path(path) for path in paths)
            if sorted(slots) != list(range(state["next_page_index"])):
                raise RecoveryRequired("screenshot batch has missing or overlapping page slots")
        print(f"OFFLINE_OCR frames={len(frames)} recovery={recovery_indices is not None}", flush=True)
        started = time.monotonic()
        jobs = []
        for frame, key, index in frames:
            raw = frame.with_suffix(".json")
            meta = read_receipt(raw, self.config.batch_id, key, index,
                                self.config.expected_title if key == self.config.group_key else None)
            if raw.exists():
                self._verify_converted(raw, index, key, meta)
            else:
                jobs.append(str(frame))
        if jobs:
            binary = self._capture_step_binary or self._build_capture_step()
            check_environment_deadline()
            bound = Deadline.from_environment()
            subprocess.run([str(binary), "--ocr-frames"], cwd=self.project_root,
                           input=json.dumps(jobs), text=True, check=True, timeout=bound.remaining() if bound else None)
        for frame, key, index in frames:
            raw = frame.with_suffix(".json")
            self._verify_converted(raw, index, key, json.loads((frame / "meta.json").read_text()))
        print(f"OCR_READY seconds={time.monotonic()-started:.3f}", flush=True)

    def _verify_converted(self, raw: Path, index: int, key: str, meta: dict) -> None:
        page = self._load_expected_raw(raw, index, group_key=key)
        if (page["captured_at"], page["visual_fingerprint"], page["window"]) != (
                meta["capturedAt"], meta["fingerprint"], meta["window"]):
            raise CaptureRunError(f"OCR result does not match saved frame: {raw}")

    def _clean_processed_frames(self) -> None:
        for key in self.batch_group_keys:
            directory = self._raw_dir(key)
            for retired in directory.glob(".page-*.frame.processed"):
                shutil.rmtree(retired)
            for partial in directory.glob(".frame-*.tmp"):
                shutil.rmtree(partial)
            for frame in directory.glob("page-*.frame"):
                meta = json.loads((frame / "meta.json").read_text())
                self._verify_converted(frame.with_suffix(".json"), self._index_from_path(frame), key, meta)
                retain_seam(frame, meta)
                # One atomic rename removes the pair from recovery enumeration.
                retired = frame.with_name("." + frame.name + ".processed")
                frame.rename(retired)
                shutil.rmtree(retired)
            remove_processed_candidates(directory)
            for kind in ("pending-scroll-recovery", "date-origin-recovery"):
                diagnostic = self.runtime_root / "diagnostics" / kind / self.config.batch_id / key
                if diagnostic.is_dir() and not diagnostic.is_symlink():
                    shutil.rmtree(diagnostic)
            failures = directory / "scroll-failures"
            if failures.is_symlink():
                continue
            for attempt in failures.glob("page-*-*"):
                if attempt.is_symlink() or not attempt.is_dir():
                    continue
                for name in ("before.png", "after.png"):
                    (attempt / name).unlink(missing_ok=True)
            for partial in failures.glob(".attempt-*.tmp"):
                shutil.rmtree(partial)

    def _reconcile_pending(self, state: dict) -> dict:
        pending = state["pending_capture"]
        if pending is None:
            return state
        if pending["group_key"] != self.config.group_key:
            raise RecoveryRequired("pending capture belongs to another group")

        page_index = int(pending["page_index"])
        raw_path = self._page_path(page_index)
        if has_page(raw_path):
            captured_at = self._capture_time(raw_path, page_index)
            return self.state_store.record_page(
                self.config.batch_id,
                self.config.group_key,
                page_index,
                updated_at=captured_at,
            )

        if pending["mode"] == "scroll" and self.config.expected_message_date is None:
            raise RecoveryRequired(
                "a scroll capture was started but its target raw page is missing; the current viewport may already have moved"
            )
        return state

    def _reject_stray_next_raw(self, state: dict) -> None:
        if state["pending_capture"] is not None or not self.raw_dir.exists():
            return
        next_page_index = int(state["next_page_index"])
        stray = sorted(
            path
            for path in self.raw_dir.glob("page-*")
            if path.suffix in {".json", ".frame"} and self._index_from_path(path) >= next_page_index
        )
        if stray:
            raise RecoveryRequired(
                "unrecorded raw page exists at or after next_page_index without pending_capture; refusing to infer how it was produced"
            )

    def _captured_pages(self, state: dict, *, group_key: str | None = None) -> int:
        key = group_key or self.config.group_key
        last = state["groups"][key]["last_page_index"]
        if last is None:
            return 0
        return len(self._raw_paths_up_to(int(last), group_key=key, include_frames=True))

    def _load_recorded_pages(
        self,
        state: dict,
        *,
        group_key: str | None = None,
    ) -> list[dict]:
        key = group_key or self.config.group_key
        last = state["groups"][key]["last_page_index"]
        if last is None:
            raise CaptureRunError(f"group {key} has no recorded pages")
        paths = self._raw_paths_up_to(int(last), group_key=key)
        pages = [
            self._load_expected_raw(path, self._index_from_path(path), group_key=key)
            for path in paths
        ]
        if not pages:
            raise CaptureRunError(f"group {key} has no durable raw pages")
        return pages

    def _raw_paths_up_to(
        self,
        last_page_index: int,
        *,
        group_key: str | None = None,
        include_frames: bool = False,
    ) -> list[Path]:
        key = group_key or self.config.group_key
        raw_dir = self._raw_dir(key)
        if not raw_dir.exists():
            raise CaptureRunError(f"raw directory is missing for group {key}")
        paths = set(raw_dir.glob("page-*.json"))
        if include_frames:
            paths.update(path.with_suffix(".json") for path in raw_dir.glob("page-*.frame"))
        expected = [
            path
            for path in sorted(paths)
            if self._index_from_path(path) <= last_page_index
        ]
        indices = [self._index_from_path(path) for path in expected]
        if indices:
            start = indices[0]
            if indices != list(range(start, last_page_index + 1)):
                raise CaptureRunError("durable raw pages are not contiguous through state last_page_index")
        return expected

    def _load_expected_raw(
        self,
        path: Path,
        page_index: int,
        *,
        group_key: str | None = None,
    ) -> dict:
        key = group_key or self.config.group_key
        try:
            page = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureRunError(f"raw page is unreadable: {path}") from exc
        validate_capture_page(page)
        if page["batch_id"] != self.config.batch_id:
            raise CaptureRunError("raw page batch_id does not match active batch")
        if page["group_key"] != key:
            raise CaptureRunError("raw page group_key does not match expected group")
        if page["page_index"] != page_index:
            raise CaptureRunError("raw page_index does not match its durable slot")
        return page

    def _previous_page_path(self, state: dict, page_index: int, mode: str) -> Path | None:
        if mode == "current":
            return None
        group_last = state["groups"][self.config.group_key]["last_page_index"]
        if group_last is None or int(group_last) != page_index - 1:
            raise RecoveryRequired("scroll capture has no immediately previous durable page")
        previous = self._page_path(page_index - 1)
        if self.config.defer_ocr and previous.with_suffix(".frame").is_dir():
            read_receipt(previous, self.config.batch_id, self.config.group_key, page_index-1, self.config.expected_title)
            return previous.with_suffix(".frame")
        self._capture_time(previous, page_index - 1)
        return previous

    def _raw_dir(self, group_key: str) -> Path:
        return self.runtime_root / "raw" / self.config.batch_id / group_key

    def _page_path(self, page_index: int) -> Path:
        return self._raw_dir(self.config.group_key) / f"page-{page_index:06d}.json"

    @staticmethod
    def _index_from_path(path: Path) -> int:
        try:
            return int(path.stem.split("-")[-1])
        except ValueError as exc:
            raise CaptureRunError(f"invalid raw page filename: {path.name}") from exc

    def _validate_config(self) -> None:
        if not self.config.batch_id or not self.config.group_key or not self.config.expected_title:
            raise CaptureRunError("batch_id, group_key, and expected_title are required")
        if self.config.batch_kind not in {"capture", "incremental"}:
            raise CaptureRunError("batch_kind must be capture or incremental")
        if self.config.batch_kind == "incremental" and self.config.page_count is not None:
            raise CaptureRunError("incremental capture cannot use a fixed page_count")
        if self.config.group_key not in self.batch_group_keys:
            raise CaptureRunError("group_key must be part of batch_group_keys")
        if len(set(self.batch_group_keys)) != len(self.batch_group_keys):
            raise CaptureRunError("batch_group_keys must be unique")
        if self.config.page_count is not None and self.config.page_count < 1:
            raise CaptureRunError("page_count must be at least one when provided")
        if self.config.boundary_confirmations < 2:
            raise CaptureRunError("boundary_confirmations must be at least two")
        if self.config.max_new_pages is not None and self.config.max_new_pages < 1:
            raise CaptureRunError("max_new_pages must be at least one when provided")
        if self.config.scroll_pixels <= 0:
            raise CaptureRunError("scroll_pixels must be positive")
        if self.config.one_line and (
            not self.config.expected_message_date or not self.config.defer_ocr or
            self.config.batch_kind != "capture" or self.config.short_step_page is not None
        ):
            raise CaptureRunError("one-line mode requires an independent single-day screenshot capture")

    def _one_line_wheel(self, previous: Path | None, index: int) -> int:
        from PIL import Image

        if previous is None or previous.suffix != ".frame":
            raise CapturePreScrollRejected("one-line rolling requires the previous screenshot")
        meta = read_receipt(previous, self.config.batch_id, self.config.group_key, index - 1, self.config.expected_title)
        region = meta["region"]
        window = meta["window"]
        width = window["capture_size_pixels"]["width"]
        height = window["capture_size_pixels"]["height"]
        # Measure the readable pane, excluding the fixed date strip and the OCR bottom inset.
        pane = (
            floor(region["x"] * width),
            floor((1 - region["y"] - region["height"]) * height),
            ceil((region["x"] + region["width"]) * width),
            floor((1 - region["y"]) * height),
        )
        with Image.open(previous / "frame.png") as source:
            image = source.convert("RGBA")
            top = _fixed_header_end(image, image, pane, pane)
        if top is None:
            top = pane[1] + ceil((pane[3] - pane[1]) / 10)
        points_per_pixel = window["frame_points"]["height"] / height
        step = floor((pane[3] - top) * points_per_pixel) - ONE_LINE_OVERLAP_POINTS
        if step < 1:
            raise CapturePreScrollRejected("the readable pane is too short for a one-line scroll")
        return step

    @staticmethod
    def _admission_view(path: Path, meta: dict, columns: tuple[int, int]) -> RecoveryViewport:
        record = {"content_region": meta["region"], "window": meta["window"]}
        return RecoveryViewport.read(path / "frame.png", record, columns)

    @staticmethod
    def _supported_scroll_pixels(view: RecoveryViewport, window: dict, requested: int) -> int:
        # Forecast the still-visible rows. Self-registration against a crop selects
        # the wheel size; only independent observations can certify the actual seam.
        scale = view.size[1] / window["frame_points"]["height"]
        amount = requested
        while amount > 1:
            movement = round(amount * scale)
            remaining = view.pixels.height - movement
            if remaining >= 64:
                top = view.top + movement
                tail = replace(view, pixels=view.pixels.crop((0, movement, view.pixels.width, view.pixels.height)),
                               top=top, rows={row: y for row, y in view.rows.items() if y >= top})
                if view.shifts_to(tail) == {0}:
                    return amount
            amount //= 2
        # With no landmarks, retain more of the previous pane on this observation.
        # Even an entirely unchanged result must pass a normal-size end check.
        return max(1, requested // 2)

    def _bind_raw_baseline(self, session: FrameSession, args: list[str], previous: Path,
                           source: Path, config: CaptureRunConfig, index: int) -> None:
        # Some older data has only OCR. Capture and bind a read-only baseline
        # to that durable record before posting any wheel.
        opts = dict(zip(args[::2], args[1::2]))
        opts.update({"--mode": "current", "--page-index": str(index), "--output": str(source)})
        opts.pop("--previous-raw", None)
        code, detail = session.request([v for pair in opts.items() for v in pair])
        if code:
            raise CapturePreScrollRejected(f"could not capture a baseline for the prior OCR page: {detail}")
        read_receipt(source, config.batch_id, config.group_key, index, config.expected_title)
        bound = Deadline.from_environment()
        check_environment_deadline()
        subprocess.run([str(self._capture_step_binary), "--ocr-frames"], cwd=self.project_root,
                       input=json.dumps([str(source)]), text=True, check=True,
                       timeout=bound.remaining() if bound else None)
        observed = self._load_expected_raw(source.with_suffix(".json"), index)
        if (observed["window"]["title"] != config.expected_title
                or str(visible_history_date(observed)) != config.expected_message_date):
            raise CapturePreScrollRejected("current baseline cannot verify the prior OCR group/date")
        durable = self._load_expected_raw(previous, index)
        stored_date = visible_history_date(durable)
        if (durable["window"]["title"] != config.expected_title
                or (stored_date is not None and str(stored_date) != config.expected_message_date)
                or not raw_pages_same_view(observed, durable)
                or page_text_signature(observed) != page_text_signature(durable)):
            raise CapturePreScrollRejected("current baseline does not match the prior durable OCR page")

    def _capture_admitted_frame(self, command: list[str], config: CaptureRunConfig, index: int,
                                raw: Path, previous: Path) -> tuple[int, str]:
        if previous is None or has_page(raw):
            raise RecoveryRequired("scroll candidate requires a known predecessor and an empty target slot")
        if self._frame_session is None:
            self._frame_session = FrameSession(self._capture_step_binary, self.project_root)
        with candidate_attempt(raw) as candidate:
            args = command[1:].copy()
            args[args.index("--output") + 1] = str(candidate)
            source = previous
            if previous.suffix != ".frame":
                source = candidate.parent / "baseline.frame"
                self._bind_raw_baseline(self._frame_session, args, previous, source, config, index-1)
                args[args.index("--previous-raw") + 1] = str(source)

            meta = read_receipt(source, config.batch_id, config.group_key, index-1, config.expected_title)
            columns = SavedPagePositions.columns({"content_region": meta["region"], "window": meta["window"]})
            prior = self._admission_view(source, meta, columns)
            amount = config.scroll_pixels
            if config.short_step_page != index and self._confirm_end_page != index:
                amount = self._supported_scroll_pixels(prior, meta["window"], amount)
            if amount != config.scroll_pixels:
                print(f"OVERLAP_STEP page={index} pixels={amount}", flush=True)
                args[args.index("--scroll-pixels") + 1] = str(amount)
            check_environment_deadline()
            code, detail = self._frame_session.request(args)
            if code == 10 and config.short_step_page != index and amount < self.config.scroll_pixels:
                print(f"VERIFY_BOUNDARY_AT_NORMAL_STEP page={index}", flush=True)
                raise NeedFullBoundaryWheel("shortened wheel stayed still")
            if code:
                return code, detail
            saved = read_receipt(candidate, config.batch_id, config.group_key, index, config.expected_title)
            a, b = meta["window"]["frame_points"], saved["window"]["frame_points"]
            if any(abs(a[k] - b[k]) > tolerance for k, tolerance in
                   (("x", 1), ("y", 1), ("width", 3), ("height", 3))):
                raise UnprovenPageOverlap(f"page {index}: window geometry changed; candidate retained", amount)
            if saved["region"] != meta["region"]:
                raise UnprovenPageOverlap(f"page {index}: calibrated pane changed; candidate retained", amount)
            current = self._admission_view(candidate, saved, columns)
            shifts = prior.shifts_to(current)
            # Bind the decision to the actual receipts before the formal slot can exist.
            seam = {"fromPage": index-1, "toPage": index, "fromPNG": meta["pngSHA256"],
                    "toPNG": saved["pngSHA256"], "shifts": sorted(shifts), "scrollPixels": amount}
            forward = len(shifts) == 1 and next(iter(shifts)) < 0
            if forward:
                seam["fullWidthOverlapRGBAEqual"] = prior.equal_full_body_overlap(current, next(iter(shifts)))
            if not shifts or shifts == {0}:
                seam["identicalNativePixels"] = prior.identical_pixels(current)
            if previous.suffix != ".frame":
                seam["fromRawSHA256"] = hashlib.sha256(previous.read_bytes()).hexdigest()
            with (candidate / "seam.json").open("x") as report:
                json.dump(seam, report, sort_keys=True, separators=(",", ":"))
                report.flush()
                os.fsync(report.fileno())
            if not forward:
                raise UnprovenPageOverlap(f"page {index}: no unique forward overlap; candidate retained", amount)
            if not seam["fullWidthOverlapRGBAEqual"]:
                raise UnprovenPageOverlap(f"page {index}: full-width content differs in the aligned overlap; candidate retained", amount)
            publish_candidate(candidate, raw)
            print(f"SEAM_VERIFIED page={index} shift={next(iter(shifts))}", flush=True)
            return 0, f"FRAME page={index}"

    def _execute_swift_step(
        self,
        config: CaptureRunConfig,
        mode: str,
        page_index: int,
        output: Path,
        previous: Path | None,
    ) -> None:
        if self._capture_step_binary is None:
            self._capture_step_binary = self._build_capture_step()
        binary = self._capture_step_binary
        output.parent.mkdir(parents=True, exist_ok=True)
        passive_photo = config.capture_only and mode == "current" and output.suffix == ".frame"
        photo = config.defer_ocr and (output == self._page_path(page_index) or passive_photo)
        command = [
            str(binary),
            "--mode", mode,
            "--group-key", config.group_key,
            "--expected-title", config.expected_title,
            "--batch-id", config.batch_id,
            "--page-index", str(page_index),
            "--output", str(output.with_suffix(".frame") if photo else output),
            "--window-x", str(config.window_x),
            "--window-y", str(config.window_y),
            "--window-width", str(config.window_width),
            "--window-height", str(config.window_height),
            "--scroll-pixels", str(config.scroll_pixels),
        ]
        if previous is not None:
            command.extend(["--previous-raw", str(previous)])
        if config.defer_ocr and not photo:
            command.extend(["--save-recovery-evidence", "true"])
        check_environment_deadline()
        if photo:
            if mode == "scroll" and config.one_line:
                pixels = self._one_line_wheel(previous, page_index)
                command[command.index("--scroll-pixels") + 1] = str(pixels)
                command.extend(["--one-line", "true"])
                print(f"ONE_LINE_SCROLL page={page_index} pixels={pixels}", flush=True)
            if mode == "scroll" and config.expected_message_date and not config.one_line:
                code, detail = self._capture_admitted_frame(command, config, page_index, output, previous)
            else:
                if self._frame_session is None:
                    self._frame_session = FrameSession(binary, self.project_root)
                code, detail = self._frame_session.request(command[1:])
            if not passive_photo:
                print(detail or f"FRAME page={page_index}", flush=True)
        else:
            bound = Deadline.from_environment()
            result = subprocess.run(command, cwd=self.project_root, check=False, timeout=bound.remaining() if bound else None)
            code = result.returncode
        if code == 10:
            raise CaptureNoChange("verified scroll produced no viewport change")
        if photo and code == 12:
            raise CaptureRangeExtended(detail)
        if code == 13 and config.defer_ocr:
            raise PostScrollUncertain(f"scroll ended at an uncertain position for page {page_index}")
        if code == 11:
            raise CapturePreScrollRejected("capture step rejected before scroll side effect")
        if code != 0:
            raise subprocess.CalledProcessError(code, command)

    def _build_capture_step(self) -> Path:
        build_dir = self.project_root / "build"
        build_dir.mkdir(parents=True, exist_ok=True)
        binary = build_dir / "capture-step"
        inputs = [self.project_root / p for p in (*CAPTURE_STEP_SOURCES, "src/app/swift_sources.py")]
        if binary.exists() and binary.stat().st_mtime_ns >= max(p.stat().st_mtime_ns for p in inputs):
            return binary
        with tempfile.TemporaryDirectory(dir=build_dir) as temporary:
            built = Path(temporary) / binary.name
            subprocess.run(["swiftc", *CAPTURE_STEP_SOURCES, "-o", str(built)], cwd=self.project_root, check=True)
            os.replace(built, binary)
        return binary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run resumable QQ group capture")
    parser.add_argument("--batch-id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true", help="capture all groups from config/local.json to history boundary")
    mode.add_argument("--incremental", action="store_true", help="capture only messages newer than the previous completed anchors")
    parser.add_argument("--config", type=Path, default=Path("config/local.json"))
    parser.add_argument("--max-new-pages", type=int)
    parser.add_argument("--reacquire-date-origin", type=int, help="bounded search from the verified history date for this missing scroll page")
    parser.add_argument("--expect-pending-page", type=int, help="bind a one-page adjusted scroll to this durable checkpoint")
    parser.add_argument("--group-key")
    parser.add_argument("--expected-title")
    parser.add_argument("--pages", type=int)
    parser.add_argument("--defer-ocr", action="store_true", help="save screenshots first in a bounded diagnostic")
    parser.add_argument("--window-x", type=float)
    parser.add_argument("--window-y", type=float)
    parser.add_argument("--window-width", type=float)
    parser.add_argument("--window-height", type=float)
    parser.add_argument("--scroll-pixels", type=int, default=630)
    parser.add_argument("--runtime-root", type=Path, default=Path("runtime"))
    parser.add_argument("--history-date", help="single-group full capture for one QQ history date (YYYY-MM-DD)")
    parser.add_argument("--one-line", action="store_true", help="use the standard one-line single-day capture")
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--capture-only", action="store_true", help="save window screenshots and defer chat OCR and assembly")
    stage.add_argument("--process-only", action="store_true", help="process a fully captured day without opening QQ")
    parser.add_argument("--endpoint-review-id", help="identifier printed by AWAITING_CAPTURE_REVIEW")
    parser.add_argument("--endpoint-verdict", choices=VERDICTS, help="submit the supervising agent's endpoint judgment")
    parser.add_argument("--endpoint-reason", help="concise observation supporting the endpoint judgment")
    parser.add_argument("--background", action="store_true", help="run history-date capture detached and return immediately")
    args = parser.parse_args()
    if (args.capture_only or args.process_only) and not args.one_line:
        parser.error("--capture-only and --process-only require --one-line")
    review_fields = (args.endpoint_review_id, args.endpoint_verdict, args.endpoint_reason)
    if any(value is not None for value in review_fields) and (
            not args.one_line or not all(value and value.strip() for value in review_fields)):
        parser.error("endpoint review requires --one-line, --endpoint-review-id, --endpoint-verdict and --endpoint-reason")
    if args.endpoint_verdict and (args.process_only or (args.capture_only and args.endpoint_verdict == "continue")):
        parser.error("this endpoint verdict may require capture recovery; use the standard one-line entry")
    if args.one_line and (
        not args.history_date or args.background or args.reacquire_date_origin is not None
        or args.expect_pending_page is not None or args.batch_id is not None
    ):
        parser.error("--one-line requires a foreground --history-date with its own batch")
    if args.one_line and args.runtime_root != Path("runtime"):
        project = Path(__file__).resolve().parents[2]
        isolated = (project / "runtime/experiments/history-one-line").resolve()
        runtime = (project / args.runtime_root).resolve()
        if runtime == isolated or not runtime.is_relative_to(isolated):
            parser.error("--one-line runtime must be inside runtime/experiments/history-one-line/")
    if args.defer_ocr and (args.full or args.incremental):
        parser.error("--defer-ocr is for bounded diagnostics; history-date already saves frames")
    if args.reacquire_date_origin is not None and (not args.history_date or args.reacquire_date_origin < 1
            or args.expect_pending_page is not None or args.background):
        parser.error("--reacquire-date-origin requires a direct history-date run without a short-step override")
    if args.background and args.expect_pending_page is not None:
        parser.error("one-page checkpoint binding must run directly under the window owner")
    if args.background and args.history_date is None:
        parser.error("--background is only valid with --history-date")
    if args.history_date is not None:
        if args.incremental:
            parser.error("--history-date cannot be combined with --incremental")
        if not args.group_key:
            parser.error("--history-date requires --group-key")
        try:
            datetime.strptime(args.history_date, "%Y-%m-%d")
        except ValueError:
            parser.error("--history-date must be YYYY-MM-DD")
        args.full = True
        one_line_batch = f"history-{args.history_date.replace('-', '')}-one-line"
        if not args.one_line and args.batch_id == one_line_batch:
            parser.error("one-line batches require --one-line")
        if args.batch_id is None:
            suffix = "one-line" if args.one_line else "full"
            args.batch_id = f"history-{args.history_date.replace('-', '')}-{suffix}"
        if args.runtime_root == Path("runtime"):
            parent = "runtime/experiments/history-one-line" if args.one_line else "runtime/history-days"
            args.runtime_root = Path(parent) / args.history_date
        if args.max_new_pages is None:
            args.max_new_pages = 20 if args.one_line else 1000
    else:
        if args.batch_id is None:
            parser.error("--batch-id is required unless --history-date is used")
        if args.max_new_pages is None:
            args.max_new_pages = 20

    if args.full or args.incremental:
        return args

    required = (
        args.group_key,
        args.expected_title,
        args.pages,
        args.window_x,
        args.window_y,
        args.window_width,
        args.window_height,
    )
    if any(value is None for value in required):
        parser.error("bounded mode requires --group-key, --expected-title, --pages and window geometry")
    return args


def history_background_paths(project_root: Path, target_date: str) -> tuple[Path, Path]:
    diagnostics = project_root / "runtime" / "diagnostics"
    log_name = f"history-{target_date.replace('-', '')}-background.log"
    return diagnostics / log_name, diagnostics / "history-background.pid"


def history_background_command(args: argparse.Namespace) -> list[str]:
    return [
        sys.executable,
        "-m",
        "src.app.run_capture",
        "--history-date", str(args.history_date),
        "--group-key", str(args.group_key),
        "--batch-id", str(args.batch_id),
        "--runtime-root", str(args.runtime_root),
        "--max-new-pages", str(args.max_new_pages),
        "--config", str(args.config),
    ]


def start_history_background(project_root: Path, args: argparse.Namespace) -> tuple[int, Path]:
    if not args.background or args.history_date is None:
        raise CaptureRunError("background launch requires --history-date --background")
    log_path, pid_path = history_background_paths(project_root, args.history_date)
    if pid_path.exists():
        try:
            existing_pid = int(pid_path.read_text(encoding="utf-8").strip())
            os.kill(existing_pid, 0)
        except (OSError, ValueError):
            pass
        else:
            raise CaptureRunError(
                f"history-date background capture is already running for {args.history_date} (pid={existing_pid})"
            )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab", buffering=0) as log_file:
        process = subprocess.Popen(
            history_background_command(args),
            cwd=project_root,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_path.write_text(str(process.pid), encoding="utf-8")
    return process.pid, log_path


def main() -> None:
    check_environment_deadline()
    project_root = Path(__file__).resolve().parents[2]
    args = parse_args()
    try:
        if args.history_date and not args.one_line:
            day = datetime.fromisoformat(args.history_date).date()
            standard = project_root / "runtime/history-days" / args.history_date
            if (project_root / args.runtime_root).resolve() == standard.resolve():
                source, batch = history_day_source(project_root / "runtime", day)
                if source != standard:
                    raise CaptureRunError(f"{day} already has a selected completed capture at {source} ({batch})")
        if args.background:
            pid, log_path = start_history_background(project_root, args)
            print(f"STARTED history_date={args.history_date} pid={pid} log={log_path}")
            return
        with capture_owner(project_root / args.runtime_root):
            bound_page = args.expect_pending_page if args.reacquire_date_origin is None else args.reacquire_date_origin
            if bound_page is not None:
                if args.expect_pending_page is not None and (args.history_date is None or args.max_new_pages != 1 or args.expect_pending_page < 1):
                    raise ValueError("--expect-pending-page requires a one-page history-date recovery")
                root = project_root / args.runtime_root
                state = BatchStateStore(root / "state/batch-state.json").load() or {}
                idx = bound_page
                pending = state.get("pending_capture") or {}
                path = root / "raw" / args.batch_id / args.group_key / f"page-{idx:06d}.json"
                if (state.get("status") != "incomplete" or state.get("batch_id") != args.batch_id
                        or state.get("next_page_index") != idx or has_page(path)
                        or (args.reacquire_date_origin is not None and args.batch_id != "history-"+args.history_date.replace("-", "")+"-full")
                        or pending.get("mode") != "scroll" or pending.get("page_index") != idx
                        or pending.get("group_key") != args.group_key):
                    raise RecoveryRequired("requested recovery no longer matches the missing pending scroll")
            if args.full or args.incremental:
                from .full_capture import FullCaptureRunner, load_local_full_capture_config

                config_path = args.config if args.config.is_absolute() else project_root / args.config
                config = load_local_full_capture_config(
                    config_path,
                    batch_id=args.batch_id,
                    runtime_root=args.runtime_root,
                    max_new_pages_per_run=args.max_new_pages,
                    group_key=args.group_key,
                    history_date=args.history_date,
                )
                if args.expect_pending_page is not None:
                    default_config = load_local_full_capture_config(
                        project_root / "config/local.json", batch_id=args.batch_id, runtime_root=args.runtime_root,
                        max_new_pages_per_run=1, group_key=args.group_key, history_date=args.history_date)
                    if (config != replace(default_config, scroll_pixels=config.scroll_pixels)
                            or not 0 < config.scroll_pixels < default_config.scroll_pixels):
                        raise ValueError("bound short step may only reduce scroll distance")
                    config = replace(default_config, short_step_page=args.expect_pending_page, short_step_pixels=config.scroll_pixels)
                if args.reacquire_date_origin is not None:
                    config = replace(config, origin_pending_page=args.reacquire_date_origin)
                if args.one_line:
                    decision = (EndpointVerdict(args.endpoint_review_id, args.endpoint_verdict, args.endpoint_reason)
                                if args.endpoint_review_id else None)
                    config = replace(config, one_line=True, endpoint_verdict=decision,
                                     capture_only=args.capture_only, process_only=args.process_only)
                if args.incremental:
                    from .incremental_capture import IncrementalCaptureRunner

                    result = IncrementalCaptureRunner(project_root, config).run()
                else:
                    result = FullCaptureRunner(project_root, config).run()
            else:
                config = CaptureRunConfig(
                    batch_id=args.batch_id,
                    group_key=args.group_key,
                    expected_title=args.expected_title,
                    page_count=args.pages,
                    defer_ocr=args.defer_ocr,
                    boundary_confirmations=5 if args.defer_ocr else 2,
                    window_x=args.window_x,
                    window_y=args.window_y,
                    window_width=args.window_width,
                    window_height=args.window_height,
                    scroll_pixels=args.scroll_pixels,
                    runtime_root=args.runtime_root,
                )
                result = CaptureRunner(project_root, config).run()
    except CaptureReviewPending as exc:
        print(f"AWAITING_CAPTURE_REVIEW {json.dumps({'id': exc.path.parent.name, 'request': str(exc.path), 'reminder': exc.reminder})}",
              flush=True)
        raise SystemExit(REVIEW_EXIT) from exc
    except CoverageUnresolved as exc:
        print(f"COVERAGE_UNRESOLVED {exc}", file=sys.stderr, flush=True)
        raise SystemExit(COVERAGE_UNRESOLVED_EXIT) from exc
    except (
        CaptureRunError,
        RecoveryRequired,
        StateError,
        ValueError,
        OSError,
        subprocess.CalledProcessError,
    ) as exc:
        raise SystemExit(f"ERROR {exc}") from exc
    print(
        f"DONE batch={result.batch_id} status={result.status} "
        f"pages={result.pages} messages={result.messages} current={result.current_path}"
        + (f" new_pages={result.new_pages}" if result.new_pages is not None else "")
        + (" resume_normal_step=true" if result.resume_normal_step else "")
    )


if __name__ == "__main__":
    # The full-capture orchestrator imports this module by package name. Use the
    # same exception classes in the CLI so an expected recovery stop is reported cleanly.
    from src.app.run_capture import main as capture_main

    capture_main()
