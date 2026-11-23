"""受保护的一次性 JSON → SQLite 迁移与切换对账。"""
import argparse
import json
import os
from pathlib import Path
import tempfile

from .case_repository import CaseRepositoryError, default_case_path
from .case_validation import validate_case_payload
from .file_lock import exclusive_file_lock
from .instance_lock import SingleInstanceGuard, instance_lock_path_for_case
from .sqlite_case_repository import SqliteCaseRepository, _digest, _sync
from .sqlite_maintenance import checked_payload, payload_with_defaults, pinned_database


def reconcile(repo, original):
    expected = payload_with_defaults(json.loads(original.read_bytes()))
    if not validate_case_payload(expected).valid:
        raise CaseRepositoryError("迁移源未通过业务校验")
    with pinned_database(repo) as copy:
        actual = checked_payload(copy)
    if actual != expected:
        raise CaseRepositoryError("源 JSON 与 SQLite 的案例、索引或统计逐字段对账失败")
    return {
        "cases": len(actual["cases"]),
        "assignments": len(actual["orderAssignments"]),
        "ruleStats": len(actual["ruleStats"]),
        "caseVersionLinks": sum(bool(r.get("previousCaseId")) for r in actual["cases"]),
        "assignmentVersionLinks": sum(bool(r.get("previousAssignmentId")) for r in actual["orderAssignments"]),
    }


def migrate_locked(source, backup, directory):
    if directory.exists():
        raise FileExistsError("目标目录已存在，拒绝覆盖现役库")
    if source.samefile(backup):
        raise ValueError("回退备份须是独立文件")
    expected = _digest(backup)
    if _digest(source) != expected:
        raise CaseRepositoryError("实时 JSON 已变化，需重新建立并校验备份")
    with tempfile.TemporaryDirectory(prefix=".case-import-", dir=directory.parent) as tmp:
        staging = Path(tmp) / "sqlite"
        repo = SqliteCaseRepository.import_copy(staging, [json.loads(backup.read_bytes())])
        manifest = repo._manifest()
        current = repo._authenticated(manifest["current"])
        checkpoint = repo._checkpoint(current, manifest["current"][1], repo._new_file())
        repo._publish({"current": manifest["current"], "backups": [checkpoint]})
        expected_counts = reconcile(repo, source)
        if _digest(source) != expected or directory.exists():
            raise CaseRepositoryError("切换前源或目标状态变动")
        os.rename(staging, directory)
        try:
            _sync(directory.parent)
            counts = reconcile(SqliteCaseRepository(directory), source)
            if counts != expected_counts:
                raise CaseRepositoryError("切换后对账失败")
        except BaseException:
            directory.rename(directory.with_name(".failed-import-" + current.stem))
            _sync(directory.parent)
            raise
        return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--target", default=default_case_path(), type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.target.name != "CURRENT.json":
        parser.error("目标须为 CURRENT.json")
    repo = SqliteCaseRepository(args.target.parent)
    if args.verify_only:
        print(json.dumps(reconcile(repo, args.source)))
        return
    if args.backup is None:
        parser.error("须提供独立且已验证的 JSON 备份")
    with SingleInstanceGuard(instance_lock_path_for_case(repo.path)), exclusive_file_lock(args.source.with_suffix(".json.lock")):
        print(json.dumps(migrate_locked(args.source, args.backup, repo.directory)))


if __name__ == "__main__":
    main()
