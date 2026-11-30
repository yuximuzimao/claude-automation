"""Run consecutive history-day captures in a single bounded local time window."""
from __future__ import annotations

import argparse
import hashlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import fcntl
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

from src.store.history_day_source import history_day_source

from .runtime_deadline import ChildProcessFailure, Deadline, DeadlineExceeded, run_bounded
from . import run_capture
from .pending_scroll_recovery import RecoveryViewport, SavedPagePositions
from .saved_frames import has_page, read_receipt, read_retained_seam

ROOT = Path(__file__).resolve().parents[2]
DAYS = ROOT / "runtime/history-days"
GROUP = "wow-infinite-time"
cancel_signal = None


def check_cancelled():
    if cancel_signal is not None:
        raise InterruptedError(f"window received signal {cancel_signal}")


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as stream:
        stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def state_for(day):
    bundle, _ = history_day_source(DAYS.parent, day)
    p = bundle / "state/batch-state.json"
    return read(p) if p.is_file() else {}


def verify_day(day, state):
    bundle, batch = history_day_source(DAYS.parent, day)
    n = state["next_page_index"]
    group = state["groups"][GROUP]
    if (state["status"] not in ("completed", "analyzed") or state["batch_id"] != batch
            or state["pending_capture"] is not None or not group["capture_complete"]
            or n < 1 or group["last_page_index"] != n - 1):
        raise ValueError(f"{day}: inconsistent completed state")
    raw = bundle / "raw" / batch / GROUP
    if sorted(p.name for p in raw.glob("page-*.json")) != [f"page-{i:06d}.json" for i in range(n)]:
        raise ValueError(f"{day}: missing or unexpected page")
    previous = None
    for path in sorted((raw / "seams").glob("page-*.json")):
        index = int(path.stem.removeprefix("page-"))
        if not 0 < index < n or path.name != f"page-{index:06d}.json":
            raise ValueError(f"{day}: retained seam outside saved range")
        proof = read_retained_seam(path, batch, GROUP, index)
        if "fromRawSHA256" in proof:
            source = raw / f"page-{index-1:06d}.json"
            if hashlib.sha256(source.read_bytes()).hexdigest() != proof["fromRawSHA256"]:
                raise ValueError(f"{day}: retained seam predecessor OCR changed")
        elif previous and previous["toPage"] == index-1 and previous["toPNG"] != proof["fromPNG"]:
            raise ValueError(f"{day}: retained image seam hashes do not join at page {index}")
        previous = proof
    count = 0
    with (bundle / "messages/messages.jsonl").open() as records:
        for line in records:
            r = json.loads(line)
            if (r["batch_id"] != batch or r["group_key"] != GROUP or r["sequence"] != count
                    or r.get("message_date") not in (None, str(day))):
                raise ValueError(f"{day}: message identity, date or sequence mismatch")
            count += 1
    with (bundle / "inbox/current.md").open() as inbox:
        header = [inbox.readline().strip() for _ in range(4)]
    if (count == 0 or f"message_count: {count}" not in header or f"batch_id: {batch}" not in header
            or any(bundle.rglob("*.png"))):
        raise ValueError(f"{day}: inbox or PNG cleanup incomplete")
    return n, count


def queue_busy():
    with urllib.request.urlopen("http://127.0.0.1:3457/api/op-queue", timeout=2) as r:
        q = json.load(r)
    return bool(q["running"] or q["queued"])


def desktop_child(pid):
    ids = subprocess.run(["/usr/bin/pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    if not ids:
        return False
    commands = subprocess.run(
        ["/bin/ps", "-ww", "-p", ",".join(ids), "-o", "command="], capture_output=True, text=True).stdout
    return any(marker in commands for marker in ("/open-history --", "/select-history-date --",
                                                  "/capture-step --mode", "/capture-step --frame-session"))


@contextmanager
def own_window():
    with (ROOT / "runtime/.history-window.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def write_timings(logdir, saved):
    attempts = logdir / "attempts.jsonl"
    totals = {}
    if attempts.exists():
        for line in attempts.read_text().splitlines():
            item = json.loads(line)
            t = totals.setdefault(item["date"], [0., 0., 0., 0, True])
            t[0] += item["total_s"]
            t[1] += item["desktop_s"] or 0
            t[2] += item["offline_s"]
            t[3] += 1
            if item["desktop_s"] is None and item.get("page_before") == 0 and item.get("page_after", 0) > 0:
                t[4] = False
    lines = ["# 日包用时", "", f"窗口状态：{saved.get('status','running')}。本窗口已校验完成 {len(saved['completed'])} 天。"]
    if saved.get("reason"):
        lines.append(f"停止原因：{saved['reason']}")
    if saved.get("failure_kind") == "coverage_unresolved":
        lines.append("正文覆盖仍无法确认，保留原日包和现场证据。")
    checkpoint = saved.get("last_checkpoint") or {}
    if checkpoint.get("status") == "incomplete":
        lines.append(f"首份未完成日包：{checkpoint['date']}，下一页号 {checkpoint['next_page']}。")
    lines.extend(["", "| 日期 | 已校验页数 | 消息数 | 尝试次数 | 桌面秒数（约） | 后台秒数 | 命令总秒数 |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for day, (wall, desk, offline, n, known) in sorted(totals.items()):
        result = saved["completed"].get(day, {})
        front = f"{desk:.1f}" if known else "起点未单独观测"
        lines.append(f"| {day} | {result.get('pages', '待核验')} | {result.get('messages', '—')} | {n} | {front} | {offline:.1f} | {wall:.1f} |")
    path = logdir / "每日用时.md"
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines)+"\n")
    os.replace(tmp, path)


def missing_scroll(day, state):
    """The only checkpoint eligible for a positional repair in this window."""
    index = state.get("next_page_index")
    batch = f"history-{day:%Y%m%d}-full"
    pending = state.get("pending_capture") or {}
    groups = state.get("groups") or {}
    if (type(index) is not int or index < 1 or state.get("status") != "incomplete"
            or state.get("batch_id") != batch or state.get("batch_kind", "capture") != "capture" or set(groups) != {GROUP}
            or groups[GROUP].get("last_page_index") != index - 1 or groups[GROUP].get("capture_complete") is not False
            or pending.get("mode") != "scroll" or pending.get("group_key") != GROUP
            or pending.get("page_index") != index):
        return None
    directory = DAYS / str(day) / "raw" / batch / GROUP
    if has_page(directory / f"page-{index:06d}.json") or not has_page(directory / f"page-{index-1:06d}.json"):
        return None
    return index


def origin_evidence_available(day, state, index):
    """Check the two physical endpoints before dispatch; the child rechecks under the day lock."""
    directory = DAYS / str(day) / "raw" / state["batch_id"] / GROUP
    target = next((x for x in read(ROOT/"config/local.json")["groups"] if x["group_key"] == GROUP), None)
    if target is None:
        raise ValueError(f"configured target group is missing: {GROUP}")
    for page in {0, index - 1}:
        raw = directory / f"page-{page:06d}.json"
        if not raw.with_suffix(".frame").is_dir():
            return False
        read_receipt(raw, state["batch_id"], GROUP, page, target["history_title"])
    return True


def capture_day(day, logdir, deadline, one_page_config=None, *, short_page=None, reacquire_page=None):
    initial = state_for(day)
    before = initial.get("next_page_index", 0)
    local_only = initial.get("status") in ("completed", "analyzed")
    seq = len(list(logdir.glob(f"{day}-*.log"))) + 1
    log = logdir / f"{day}-{seq:02d}.log"
    record = {"date": str(day), "start": now(), "page_before": before, "log": log.name}
    if reacquire_page is not None:
        if one_page_config or missing_scroll(day, initial) != reacquire_page:
            raise ValueError("date-origin recovery checkpoint has changed")
        record["reacquire_date_origin"] = reacquire_page
    if one_page_config:
        if short_page is None or missing_scroll(day, initial) != short_page:
            raise ValueError("one-page recovery checkpoint has changed")
        record.update(one_page_config=str(one_page_config), short_page=short_page)
    started = time.monotonic()
    last_progress = started
    last_check = 0.
    position = 0
    partial = b""
    progress = None
    desk = released = None
    raw = DAYS / str(day) / "raw" / f"history-{day:%Y%m%d}-full" / GROUP

    def observe(pid=None):
        nonlocal last_progress, last_check, position, partial, progress, desk, released
        tick = time.monotonic()
        if pid and not local_only and desk is None and desktop_child(pid):
            desk = tick
            record["desktop_start"] = now()
        if log.is_file():
            with log.open("rb") as f:
                f.seek(position)
                lines = (partial + f.read()).split(b"\n")
                partial = lines.pop()
                position = f.tell()
            for line in lines:
                last_progress = tick
                if line == b"DESKTOP_RELEASED" and released is None:
                    released = tick
                    record["desktop_end"] = now()
                if line.startswith(b"DONE "):
                    record["done"] = line.decode()
        if tick - last_check >= 10:
            current = (state_for(day).get("next_page_index", 0), len(list(raw.glob("page-*.json"))))
            if current != progress:
                last_progress = tick
                progress = current
            last_check = tick
            if pid and not local_only and released is None and queue_busy():
                raise RuntimeError("aftersales queue became active during desktop capture")
        if pid and tick - last_progress > 120:
            raise RuntimeError("120s without page, OCR or worker progress; inspect log and pending state now")

    argv = [sys.executable, "-u", "-m", "src.app.run_capture", "--history-date", str(day), "--group-key", GROUP]
    if one_page_config:
        argv += ["--config", str(one_page_config), "--max-new-pages", "1", "--expect-pending-page", str(short_page)]
    if reacquire_page is not None:
        argv += ["--reacquire-date-origin", str(reacquire_page)]
    try:
        def preflight(pid):
            check_cancelled()
            observe(pid)
        run_bounded(argv, deadline=deadline, cwd=ROOT, log=log, preflight=preflight)
        record["exit_code"] = 0
    except ChildProcessFailure as exc:
        record.update(error=str(exc), exit_code=exc.returncode)
        raise
    except Exception as exc:
        record["error"] = str(exc)
        raise
    finally:
        observe()
        end = time.monotonic()
        s = state_for(day)
        record.update(end=now(), page_after=s.get("next_page_index", 0), state=s.get("status", "not_started"),
                      pending=s.get("pending_capture"), total_s=round(end-started, 2),
                      desktop_s=round((released or end)-desk, 2) if desk is not None else None,
                      offline_s=round(end-released, 2) if released is not None else 0)
        # Append one receipt even when the child halts. Resuming this window keeps all prior attempts.
        with (logdir / "attempts.jsonl").open("a") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if s.get("status") in ("completed", "analyzed"):
        pages, messages = verify_day(day, s)
        return {"date": str(day), "pages": pages, "messages": messages}
    if (one_page_config and s.get("status") == "incomplete" and s.get("pending_capture") is None
            and record["page_after"] == before and "new_pages=0" in record.get("done", "").split()
            and "resume_normal_step=true" in record.get("done", "").split()):
        return None
    budget = 1 if one_page_config else 1000
    if (s.get("status") != "incomplete" or s.get("pending_capture") or record["page_after"]-before < budget or f"new_pages={budget}" not in record.get("done", "").split()
            or "status=incomplete" not in record.get("done", "")):
        raise RuntimeError(f"{day}: unexplained incomplete result; inspect {log}")
    return None


def repair_from_evidence(day, state, logdir):
    """One shorter *fresh* read after a verified forward displacement; never promote a diagnostic."""
    index = missing_scroll(day, state)
    if index is None or index < 2:
        return None
    root = DAYS / str(day) / "raw" / state["batch_id"] / GROUP
    evidence = list((root/"scroll-failures").glob(f"page-{index:06d}-*/comparison.json"))
    if not evidence:
        return None
    file = max(evidence, key=lambda p:p.stat().st_mtime_ns)
    m = read(file)
    exact = m.get("lastTwoSamplesExact") or {}
    if (m.get("lastTwoSamplesMAD") is None or m["lastTwoSamplesMAD"] > .12
            or not exact.get("panePixels") or exact["changedPanePixels"] > exact["panePixels"]*.001):
        return None
    prev = root/f"page-{index-1:06d}.json"
    if not prev.with_suffix(".frame").is_dir():
        return None
    config = read(ROOT/"config/local.json")
    target = next(row for row in config["groups"] if row["group_key"] == GROUP)
    receipt = read_receipt(prev, state["batch_id"], GROUP, index-1, target["history_title"])
    record = {"content_region": receipt["region"], "window": receipt["window"]}
    cols = SavedPagePositions.columns(record)
    original = RecoveryViewport.read(prev.with_suffix(".frame")/"frame.png", record, cols)
    def view(name, size):
        return RecoveryViewport.read(file.parent/name, {"content_region": m["region"],
                                     "window": {"capture_size_pixels": m[size]}}, cols)
    before, after = view("before.png", "beforeSize"), view("after.png", "afterSize")
    if original.shifts_to(before, minimum_span=100) != {0}:
        return None
    shifts = before.shifts_to(after)
    if len(shifts) != 1:
        return None
    shift, = shifts
    if shift >= 0 or config.get("scroll_pixels", 630) < 2:
        return None
    config["scroll_pixels"] = max(1, config.get("scroll_pixels", 630)//2)
    output = logdir/f"{day}-page-{index}-short.json"
    write(output, config)
    print(f"VERIFIED_SHORT_STEP {day} page={index} observed_dy={shift} next_scroll={config['scroll_pixels']}", flush=True)
    return day, index, output


def opening_now_safe(day, logdir, deadline):
    log = max(logdir.glob(f"{day}-*.log"), key=lambda p:p.stat().st_mtime_ns)
    text = log.read_text(errors="replace")
    if ("HISTORY_READY" in text or "/build/open-history" not in text
            or not any(reason in text for reason in ("Click target not exposed", "did not verify the selected target group"))):
        return False
    target = next(x for x in read(ROOT/"config/local.json")["groups"] if x["group_key"] == GROUP)
    output = log.with_suffix(".opening-check.txt")
    run_bounded([str(ROOT/"build/open-history"), "--group-key", GROUP,
                 "--conversation-prefix", target["conversation_prefix"], "--header-contains", target["header_contains"],
                 "--expected-history-title", target["history_title"], "--diagnose", "true"],
                deadline=deadline, cwd=ROOT, log=output, timeout=12)
    evidence = output.read_text()
    return "target_verified=true" in evidence and "HISTORY_CONTROL exposed=true" in evidence


def run(after, through, until, logdir, repair=None, not_before=None):
    if not_before is not None and (not_before.utcoffset() is None or not_before >= until):
        raise ValueError("invalid start of execution window")
    if not_before is not None and datetime.now(not_before.tzinfo) < not_before:
        raise ValueError("window has not opened")
    deadline = Deadline(until.isoformat())
    if not after < through or through >= datetime.now(until.tzinfo).date():
        raise ValueError("date range must end at a past, complete calendar day")
    if not logdir.is_relative_to(ROOT / "runtime/diagnostics"):
        raise ValueError("window logs must be under runtime/diagnostics")
    if repair:
        if not repair[2].is_file() or not after < repair[0] <= through:
            raise ValueError("invalid one-page repair configuration or date")
        base = read(ROOT / "config/local.json")
        override = read(repair[2])
        pixels = override.get("scroll_pixels")
        if (type(pixels) is not int or not 0 < pixels < base.get("scroll_pixels", 630)
                or override != dict(base, scroll_pixels=pixels)):
            raise ValueError("one-page configuration may only shorten the normal scroll distance")
    logdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    report_path = logdir / "window.json"
    spec = {"after": str(after), "through": str(through), "until": until.isoformat(), "not_before": not_before.isoformat() if not_before else None, "group": GROUP}
    with own_window():
        saved = read(report_path) if report_path.exists() else {"spec": spec, "completed": {}}
        if saved["spec"] != spec:
            raise ValueError("log directory belongs to a different window")
        if repair:
            target, index, config = repair
            st = state_for(target)
            if missing_scroll(target, st) != index:
                raise ValueError("repair no longer matches the missing pending scroll; use normal resume")
            key = f"{target}/{index}/{read(config)['scroll_pixels']}"
            if key in saved.get("used_repairs", []):
                raise ValueError("this one-page adjustment was already attempted")
        deadline.check()
        verify_day(after, state_for(after))
        # Rebuild completion from verified durable days on each invocation.
        # A stale receipt must not make a missing or damaged prefix look complete.
        reported_days = set(saved["completed"])
        saved.update(status="running", updated=now(), pid=os.getpid(), completed={})
        saved.pop("failure_kind", None)
        saved.pop("child_exit_code", None)
        saved.pop("reason", None)
        saved.pop("last_checkpoint", None)
        write(report_path, saved)
        try:
            day = after + timedelta(days=1)
            origin_page = None
            automatic_repair = None
            while day <= through:
                check_cancelled()
                deadline.check()
                st = state_for(day)
                saved["current"] = str(day)
                if st.get("status") in ("completed", "analyzed"):
                    bundle, _ = history_day_source(DAYS.parent, day)
                    if bundle == DAYS / str(day) and (
                        not (bundle / "inbox/current.md").is_file() or any(bundle.rglob("*.png"))
                    ):
                        capture_day(day, logdir, deadline)
                    pages, messages = verify_day(day, st)
                    if str(day) in reported_days or any(logdir.glob(f"{day}-*.log")):
                        saved["completed"][str(day)] = {"pages": pages, "messages": messages}
                    if repair and repair[0] == day:
                        repair = None
                    automatic_repair = origin_page = None
                    day += timedelta(days=1)
                    continue
                deadline.check(reserve=45)
                saved.update(current=str(day), updated=now())
                write(report_path, saved)
                if queue_busy():
                    raise RuntimeError("aftersales queue is active; inspect actual queue progress before resuming")
                cfg = None
                short_page = None
                origins = saved.setdefault("date_origin_attempts", {})
                attempt = origins.get(str(day))
                pending_page = missing_scroll(day, st)
                if origin_page is not None:
                    if attempt is not None or pending_page != origin_page:
                        raise RuntimeError(f"{day}: date-origin recovery is already spent or its checkpoint changed")
                    attempt = {"page": origin_page, "started": now(), "status": "reserved"}
                    origins[str(day)] = attempt
                    write(report_path, saved)  # Reserve before any opener can touch the desktop.
                    print(f"DATE_ORIGIN_RECOVERY {day} page={origin_page}", flush=True)
                elif pending_page is not None:
                    if attempt and pending_page == attempt["page"]:
                        saved["failure_kind"] = "coverage_unresolved"
                        raise RuntimeError(f"{day}: date-origin recovery already attempted; pending page {pending_page} and evidence retained")
                    if (not repair or repair[0] != day) and saved.get("exhausted_coverage") == [str(day), pending_page]:
                        saved["failure_kind"] = "coverage_unresolved"
                        raise RuntimeError(f"{day}: unchanged unresolved coverage at page {pending_page}; evidence retained")
                short = automatic_repair or (repair if repair and day == repair[0] else None)
                if short:
                    if short[0] != day or pending_page != short[1] or origin_page is not None:
                        raise ValueError("one-page recovery checkpoint has changed")
                    _, short_page, cfg = short
                    saved.setdefault("used_repairs", []).append(f"{day}/{short_page}/{read(cfg)['scroll_pixels']}")
                    write(report_path, saved)
                    if short is repair:
                        repair = None
                    automatic_repair = None
                using_origin = origin_page is not None
                reported_days.add(str(day))
                try:
                    if using_origin:
                        result = capture_day(day, logdir, deadline, reacquire_page=origin_page)
                        attempt["status"] = "returned"
                    elif cfg:
                        result = capture_day(day, logdir, deadline, cfg, short_page=short_page)
                    else:
                        result = capture_day(day, logdir, deadline, None)
                except ChildProcessFailure as exc:
                    if using_origin:
                        attempt.update(status="failed", exit_code=exc.returncode)
                    deadline.check(reserve=45)
                    st = state_for(day)
                    if exc.returncode == run_capture.COVERAGE_UNRESOLVED_EXIT:
                        index = missing_scroll(day, st)
                        if index is None:
                            raise
                        if using_origin and index <= origin_page:
                            saved["exhausted_coverage"] = [str(day), index]
                            raise
                        # One evidence-bound short read per page, then at most one
                        # independent date-origin acquisition per day/window.
                        prefix = f"{day}/{index}/"
                        if not cfg and not any(k.startswith(prefix) for k in saved.get("used_repairs", [])):
                            automatic_repair = repair_from_evidence(day, st, logdir)
                            if automatic_repair:
                                continue
                        if attempt is None and origin_evidence_available(day, st, index):
                            origin_page = index
                            continue
                        saved["exhausted_coverage"] = [str(day), index]
                    elif (exc.returncode == 1 and not st and str(day) not in saved.get("opening_rechecks", [])
                          and opening_now_safe(day, logdir, deadline)):
                        saved.setdefault("opening_rechecks", []).append(str(day))
                        write(report_path, saved)
                        continue
                    raise
                finally:
                    if using_origin:
                        if attempt["status"] == "reserved":
                            attempt["status"] = "interrupted"
                        attempt["ended"] = now()
                        origin_page = None
                        write(report_path, saved)
                if result:
                    saved["completed"][str(day)] = {"pages": result["pages"], "messages": result["messages"]}
                    write(report_path, saved)
                    write_timings(logdir, saved)
                    print(f"COMPLETED {day} pages={result['pages']} messages={result['messages']}", flush=True)
                    day += timedelta(days=1)
            saved["status"] = "completed"
        except DeadlineExceeded as exc:
            saved.update(status="cutoff", reason=str(exc))
        except ChildProcessFailure as exc:
            kind = "coverage_unresolved" if exc.returncode == run_capture.COVERAGE_UNRESOLVED_EXIT else "child_failure"
            saved.update(status="stopped", reason=str(exc), child_exit_code=exc.returncode, failure_kind=kind)
            raise
        except Exception as exc:
            saved.update(status="stopped", reason=str(exc))
            raise
        finally:
            # A cutoff can arrive between the child's final commit and its exit.
            current = saved.get("current")
            if current and current not in saved["completed"]:
                last_day = date.fromisoformat(current)
                st = state_for(last_day)
                saved["last_checkpoint"] = {"date": current, "status": st.get("status", "not_started"),
                                            "next_page": st.get("next_page_index"), "pending": st.get("pending_capture")}
                if st.get("status") in ("completed", "analyzed"):
                    try:
                        pages, messages = verify_day(last_day, st)
                        if current in reported_days or any(logdir.glob(f"{current}-*.log")):
                            saved["completed"][current] = {"pages": pages, "messages": messages}
                    except (KeyError, OSError, ValueError) as exc:
                        saved["verification_error"] = str(exc)
            saved["updated"] = now()
            write(report_path, saved)
            write_timings(logdir, saved)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--after", type=date.fromisoformat, required=True)
    p.add_argument("--through", type=date.fromisoformat, required=True)
    p.add_argument("--not-before", type=datetime.fromisoformat)
    p.add_argument("--until", type=datetime.fromisoformat, required=True)
    p.add_argument("--log-dir", type=Path, required=True)
    p.add_argument("--repair-page", nargs=3, metavar=("DATE", "INDEX", "CONFIG"))
    a = p.parse_args()
    if a.until.utcoffset() is None:
        p.error("--until requires a time zone")
    repair = None
    if a.repair_page:
        day, index, cfg = a.repair_page
        repair = (date.fromisoformat(day), int(index), Path(cfg).resolve())
    def cancel(signum, _frame):
        global cancel_signal
        cancel_signal = signum  # Observed only after the child process group has a cleanup owner.

    os.umask(0o077)
    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    run(a.after, a.through, a.until, a.log_dir.resolve(), repair, a.not_before)


if __name__ == "__main__":
    main()
