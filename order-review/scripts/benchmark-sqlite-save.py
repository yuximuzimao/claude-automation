"""在隔离的真实 Tk 浮窗测量点击到放行。PYTHONPATH=src python3.13 scripts/benchmark-sqlite-save.py"""
import argparse
from itertools import count
import json
import math
from pathlib import Path
import sqlite3
import statistics
import tempfile
import threading
import time
import tkinter as tk
from unittest.mock import patch

from order_review.sqlite_case_repository import SqliteCaseRepository, _digest
from order_review.sqlite_trial import TrialWindow, prepare_trial, sample_order


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


def button(window, label):
    return next(w for w in children(window.content_frame)
                if isinstance(w, tk.Button) and w.cget("text") == label)


def click(window):
    target = button(window, "保存方案")
    canvas = window.canvas
    window.root.update_idletasks()
    y = target.winfo_rooty() - canvas.winfo_rooty() + canvas.canvasy(0)
    canvas.yview_moveto(max(0, (y - canvas.winfo_height() * .65) / canvas.bbox("all")[3]))
    window.root.update()
    assert target.winfo_viewable()
    x, y = target.winfo_width() // 2, target.winfo_height() // 2
    target.event_generate("<Enter>", x=x, y=y)
    target.event_generate("<ButtonPress-1>", x=x, y=y)
    start = time.perf_counter()
    target.event_generate("<ButtonRelease-1>", x=x, y=y, state=0x100)
    assert window.switch_blocked
    return start


def pump(root, ready, timeout=60):
    deadline = time.monotonic() + timeout
    while not ready():
        if time.monotonic() > deadline:
            raise TimeoutError("等待界面状态超时")
        root.update()
        time.sleep(.001)
    root.update_idletasks()


def successful_save(window):
    start = click(window)
    pump(window.root, lambda: window.save_thread is None)
    assert not window.switch_blocked, window._package_feedback
    assert window.refresh_button.cget("state") == "normal"
    elapsed = 1000 * (time.perf_counter() - start)
    assert window.package_workflow.confirmed_case is not None
    assert any(isinstance(w, tk.Text) and w.winfo_viewable()
               and "已保存" in w.get("1.0", "end-1c") for w in children(window.content_frame))
    return elapsed


def next_order(window):
    old = window.current_snapshot.system_order_id
    window.refresh_button.invoke()
    window.root.update()
    assert window.current_snapshot.system_order_id != old


def failure_and_retry(window, repo):
    old = repo._manifest()
    wf = window.package_workflow
    orig_order = window.current_snapshot
    button(window, "拆分包裹").invoke()
    # 保存会自动填充空包，失败后应仍是点击前有余量的原草稿。
    draft = wf.draft
    window.refresh_button.invoke()
    window.refresh()
    assert window.switch_blocked and window.current_snapshot is orig_order and wf.draft is draft
    assert wf.remaining_quantity == 3
    at_readback, release = threading.Event(), threading.Event()
    verify = repo._verify_order
    calls = 0

    def interrupt(path, case, assignment):
        nonlocal calls
        calls += 1
        if calls == 2:
            at_readback.set()
            if not release.wait(15):
                raise TimeoutError("读回故障探针超时")
            raise OSError("验收注入读回失败")
        return verify(path, case, assignment)

    with patch.object(repo, "_verify_order", interrupt):
        click(window)
        try:
            pump(window.root, at_readback.is_set)
            assert window.refresh_button.cget("state") == "disabled"
            window.refresh_button.invoke()
            window.refresh(automatic=True, expected_system_order_id="different")
            window.refresh()
            window._save_package_plan()
            window.close()
            assert window.current_snapshot is orig_order and wf.draft is draft and calls == 2
        finally:
            release.set()
        pump(window.root, lambda: window.save_thread is None)
    assert window.save_failed and window.switch_blocked and wf.draft is draft and wf.remaining_quantity == 3
    window.refresh()
    assert window.current_snapshot is orig_order and repo._manifest() == old
    assert _digest(repo.directory / old["current"][0]) == old["current"][1]
    assert len(list(repo.directory.glob("*.failed.sqlite"))) >= 1
    successful_save(window)
    assert window.package_workflow.draft is None
    next_order(window)


def run(window, repo, repeats):
    root = window.root
    # 每次保存后通过真实刷新入口读取下一笔合成订单。
    window.refresh()
    root.update()
    starting_manifest = repo._manifest()
    initial = starting_manifest["current"]
    initial_size = (repo.directory / initial[0]).stat().st_size
    with sqlite3.connect(f"{(repo.directory / initial[0]).as_uri()}?mode=ro", uri=True) as reader:
        cases, indexes = [reader.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                          for table in ("cases", "assignments")]
    reader.close()
    failure_and_retry(window, repo)
    times = []
    for i in range(repeats):
        button(window, "单包方案").invoke()
        root.update()
        times.append(successful_save(window))
        next_order(window)
        if (i + 1) % 5 == 0:
            print("完成保存", i + 1, "最近一次 ms", round(times[-1], 1), flush=True)
    final = repo._manifest()
    db = repo._authenticated(final["current"])
    with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as reader:
        for table, previous in (("cases", cases), ("assignments", indexes)):
            assert reader.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == previous + repeats + 1
    reader.close()
    assert len(final["backups"]) == min(len(starting_manifest["backups"]) + repeats + 1, repo.backup_keep)
    repo._authenticated(final["backups"][0])
    p95 = sorted(times)[math.ceil(.95 * repeats) - 1]
    print(json.dumps(dict(cases=cases, assignments=indexes, bytes=initial_size, runs=repeats,
                          median_ms=statistics.median(times), p95_ms=p95, min_ms=min(times),
                          max_ms=max(times), raw_ms=times), ensure_ascii=False), flush=True)
    return p95


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=[1, 10], type=int, default=1)
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs 必须是正整数")
    with tempfile.TemporaryDirectory(prefix="order-review-save-benchmark-") as tmp:
        repo = prepare_trial(Path(tmp), scale=args.scale)
        p95 = benchmark(repo, args.runs, 1)
        limit = 500 if args.scale == 1 else 3000
        if p95 > limit:
            raise SystemExit(f"P95 为 {p95:.1f} ms，超过 {limit} ms 验收线")


def benchmark(repo, repeats, number):
    root = tk.Tk()
    window = None
    try:
        seq = count(number)
        window = TrialWindow(root, repo, lambda: sample_order(next(seq)))
        p95 = run(window, repo, repeats)
    finally:
        if window is not None:
            if window.save_thread is not None and window.save_thread.ident is not None:
                window.save_thread.join()
            window.package_workflow.close()
        for job in root.tk.call("after", "info"):
            root.after_cancel(job)
        root.destroy()
    assert not any(t.name == "order-review-sqlite-save" for t in threading.enumerate())
    return p95


if __name__ == "__main__":
    main()
