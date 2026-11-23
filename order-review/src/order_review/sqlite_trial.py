"""离线浮窗试用。从正式仓库读取隔离副本，仅在临时目录运行。"""
from __future__ import annotations

import argparse
from itertools import count
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk

from .case_repository import default_case_path
from .case_validation import audit_case_file_isolated
from .erp_reader import SequenceOneIdentityProbe
from .instance_lock import SingleInstanceGuard, instance_lock_path_for_case
from .models import OrderSnapshot, Product
from .sqlite_case_repository import SqliteCaseRepository, _digest
from .ui import VerifiedSaveWindow, WINDOW_HEIGHT, WINDOW_WIDTH


def sample_order(number):
    ident = f"LOCAL-SAVE-{number:05d}"
    return OrderSnapshot(
        is_expanded=True, system_order_id=ident, order_numbers=(ident,),
        products=[Product(title="验收样品（样品）", standard_name="验收样品", short_name="样品",
                          merchant_code=f"LOCAL-SAVE-SKU-{number}", quantity=3, platform_order_number=ident)],
        raw_payload={"offline": True, "evidence": "x" * 66000},
    )


class TrialWindow(VerifiedSaveWindow):
    def __init__(self, root, repository, reader):
        super().__init__(
            root, repository=repository, reader=reader, passive_reader=reader,
            auto_refresh_reader=lambda expected: reader(),
            order_identity_reader=lambda: SequenceOneIdentityProbe("", 0, 0, 0),
            audit_executor=self._offline_only, split_executor=self._offline_only,
        )
        for name in ("_follow_browser_job", "_companion_visibility_job"):
            root.after_cancel(getattr(self, name))
            setattr(self, name, None)
        root.title("审单 · SQLite 离线副本")

    @staticmethod
    def _offline_only(*args, **kwargs):
        raise RuntimeError("离线副本仅支持本地方案保存")

    def _initial_geometry(self):
        return f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}+20+100"

    def _start_single_order_audit(self, plan):
        self.status.set("离线副本仅支持本地方案保存。")

    def _start_mixed_order_split(self, plan):
        self.status.set("离线副本仅支持本地方案保存。")



def prepare_trial(root, source=None, scale=1):
    """目录已由调用方私有创建。导入进程退出后才创建 Tk。"""
    source = source or default_case_path()
    snapshot = root / "source.json"
    if snapshot.exists():
        raise FileExistsError(snapshot)
    if source.name == "CURRENT.json":
        from .sqlite_maintenance import export_json
        export_json(SqliteCaseRepository(source.parent), snapshot)
    else:
        shutil.copyfile(source, snapshot)
        if _digest(source) != _digest(snapshot):
            raise RuntimeError("源文件在复制期间发生变化")
    subprocess.run([sys.executable, "-m", "order_review.sqlite_trial",
                    "--import-copy", str(snapshot), "--scale", str(scale)], check=True)
    return SqliteCaseRepository(root / "store")


def main():
    parser = argparse.ArgumentParser(description="审单 SQLite 临时副本浮窗")
    parser.add_argument("--import-copy", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--scale", type=int, choices=(1, 10), default=1, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.import_copy:
        path = args.import_copy.resolve()
        if path.is_relative_to(default_case_path().parent.parent.resolve()):
            parser.error("导入必须使用隔离的源文件副本")
        if not audit_case_file_isolated(path).valid:
            raise ValueError("源文件未通过完整业务校验")
        from .sqlite_trial_data import trial_chunks
        SqliteCaseRepository.import_copy(path.parent / "store", trial_chunks(path, args.scale))
        return
    with tempfile.TemporaryDirectory(prefix="order-review-sqlite-") as directory:
        repository = prepare_trial(Path(directory))
        with SingleInstanceGuard(instance_lock_path_for_case(repository.path)):
            root = tk.Tk()
            orders = count(1)
            TrialWindow(root, repository, lambda: sample_order(next(orders)))
            root.mainloop()


if __name__ == "__main__":
    main()
