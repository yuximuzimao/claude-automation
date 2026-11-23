from __future__ import annotations

import argparse
from pathlib import Path

from .case_backup import (

    list_valid_backups,

)
from .case_repository import default_case_path
from .sqlite_case_repository import SqliteCaseRepository
from .sqlite_maintenance import ERRORS, list_backups, restore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="人工恢复审单案例备份")
    parser.add_argument(
        "--target",
        type=Path,
        default=default_case_path(),
        help="要恢复的正式案例文件",
    )
    parser.add_argument("--list", action="store_true", help="列出可用有效备份")
    parser.add_argument(
        "--backup-dir",
        type=Path,
        help="列出备份时使用的目录；默认使用正式案例旁的 backups",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="列出备份时最多显示的数量",
    )
    parser.add_argument(
        "--paths-only",
        action="store_true",
        help="列出备份时只输出路径；没有有效备份时不输出提示",
    )
    parser.add_argument("--from", dest="source", type=Path, help="恢复来源备份")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="明确确认执行恢复；未提供时只显示计划",
    )
    args = parser.parse_args(argv)

    if args.list:
        if args.limit is not None and args.limit < 1:
            parser.error("--limit 必须大于 0")
        if args.target.name == "CURRENT.json":
            if args.backup_dir is not None:
                parser.error("SQLite 恢复点由目标库的独立指纹收据定位")
            backups = list_backups(SqliteCaseRepository(args.target.parent), args.limit)
        else:
            # 可显式查询保留的历史 JSON 备份，恢复写入只允许 SQLite。
            backups = list_valid_backups(args.target, backup_dir=args.backup_dir)
        if args.limit is not None:
            backups = backups[: args.limit]
        if not backups:
            if not args.paths_only:
                print("没有找到可读取且校验有效的案例备份。")
            return 0
        for path in backups:
            print(path)
        return 0

    if args.source is None:
        parser.error("恢复时必须提供 --from，或使用 --list 查看备份")
    if not args.yes:
        print(f"准备从以下备份恢复：{args.source}")
        print(f"目标文件：{args.target}")
        print("未执行。确认路径无误后追加 --yes。")
        return 2
    if args.target.name != "CURRENT.json":
        parser.error("恢复目标须为 SQLite CURRENT.json；原 JSON 保留作为回退材料")
    try:
        restore(SqliteCaseRepository(args.target.parent), args.source)
    except ERRORS as exc:
        print(f"恢复失败：{exc}")
        return 1
    print(f"恢复并独立校验完成：{args.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
