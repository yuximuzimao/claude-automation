"""SQLite 案例库的审计、异地归档、人工恢复与无损导出。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from .case_repository import CaseRepositoryError, default_case_path
from .case_validation import audit_case_file, validate_case_payload, _single_error
from .file_lock import exclusive_file_lock
from .instance_lock import SingleInstanceGuard, instance_lock_path_for_case
from .order_identity import same_order_signature_key
from .package_plan import SCHEMA_VERSION, SourceSnapshot
from .sqlite_case_repository import (
    SqliteCaseRepository, _clone, _connect, _digest, _import_chunk, _SCHEMA, _sync,
)

ERRORS = (OSError, ValueError, TypeError, IndexError, AttributeError, KeyError, sqlite3.Error, RuntimeError)


def database_payload(path):
    """全量核对物理数据库、SQL 查询索引、原始业务字段及版本边。只用于独立维护进程。"""
    cases, assignments, stats = [], [], {}
    with _connect(path.resolve()) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise CaseRepositoryError("SQLite 完整性或外键检查失败")
        for key, sig, snap, version, raw in db.execute("SELECT id,signature,snapshot,version,payload FROM cases ORDER BY rowid"):
            value = json.loads(raw)
            source = SourceSnapshot.from_dict(value["sourceSnapshot"])
            if (key, sig, snap, version) != (value["caseId"], same_order_signature_key(source),
                                             source.snapshot_id, value.get("orderVersion", 1)):
                raise CaseRepositoryError("案例查询索引与持久化字段不一致")
            cases.append(value)
        for key, sig, version, ref, raw in db.execute("SELECT id,signature,version,case_id,payload FROM assignments ORDER BY rowid"):
            value = json.loads(raw)
            if (key, sig, version, ref) != (value["assignmentId"], value["sameOrderSignature"],
                                             value.get("version", 1), value["caseId"]):
                raise CaseRepositoryError("订单索引与持久化字段不一致")
            assignments.append(value)
        for key, raw in db.execute("SELECT id,payload FROM stats ORDER BY rowid"):
            stats[key] = json.loads(raw)
    return {"schemaVersion": SCHEMA_VERSION, "cases": cases, "orderAssignments": assignments, "ruleStats": stats}


def checked_payload(path):
    payload = database_payload(path)
    report = validate_case_payload(payload, path=str(path))
    if not report.valid:
        raise CaseRepositoryError("案例业务校验失败：" + ",".join(i.code for i in report.errors))
    return payload


@contextmanager
def pinned_database(repo):
    if not repo.path.is_file():
        raise FileNotFoundError(repo.path)
    with tempfile.TemporaryDirectory(prefix="order-review-read-") as tmp:
        copy = Path(tmp) / "read.sqlite"
        with exclusive_file_lock(repo.lock_path, timeout=repo.lock_timeout):
            filename, digest = repo._manifest()["current"]
            _clone(repo.directory / filename, copy)
        if _digest(copy) != digest:
            raise CaseRepositoryError("现役库整库指纹不一致")
        yield copy


def audit_path(path):
    path = Path(path)
    try:
        if path.name == "CURRENT.json":
            with pinned_database(SqliteCaseRepository(path.parent)) as copy:
                return validate_case_payload(database_payload(copy), path=str(path))
        if path.suffix == ".sqlite":
            return validate_case_payload(database_payload(path), path=str(path))
        return audit_case_file(path)
    except ERRORS as exc:
        return _single_error(str(path), "sqlite_invalid", str(exc))


def export_json(repo, path):
    with pinned_database(repo) as copy:
        payload = checked_payload(copy)
    # 旧代码、人工回退包和离线复测均可按此顺序逐字读取原业务字段。
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as dest:
        try:
            json.dump(payload, dest, ensure_ascii=False, separators=(",", ":"))
            dest.flush()
            os.fsync(dest.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    if json.loads(path.read_bytes()) != payload:
        raise CaseRepositoryError("导出 JSON 独立读回不一致")


def _entries(repo):
    """恢复点的独立指纹收据不依赖现役清单可读。"""
    entries = []
    for receipt in repo.directory.glob("*.sqlite.sha256"):
        if not re.fullmatch(r"[0-9a-f]{32}\.sqlite\.sha256", receipt.name):
            continue
        try:
            digest = receipt.read_text(encoding="ascii").strip()
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                entries.append((receipt.stat().st_mtime_ns, receipt.name[:-7], digest))
        except (OSError, UnicodeError):
            continue
    return [(name, digest) for _, name, digest in sorted(entries, reverse=True)]


def _pin_backups(repo, dest):
    for name, digest in _entries(repo):
        try:
            _clone(repo.directory / name, dest / name)
            shutil.copy2(repo.directory / (name + ".sha256"), dest / (name + ".sha256"))
        except OSError:
            (dest / name).unlink(missing_ok=True)
            (dest / (name + ".sha256")).unlink(missing_ok=True)


def _valid_entries(repo, limit=None):
    found = []
    for name, digest in _entries(repo):
        try:
            checked_payload(repo._authenticated([name, digest]))
        except ERRORS:
            continue
        found.append([name, digest])
        if limit is not None and len(found) >= limit:
            break
    return found


def list_backups(repo, limit=None):
    if not repo.directory.is_dir():
        return []
    with tempfile.TemporaryDirectory(prefix="order-review-backups-") as tmp:
        dest = Path(tmp)
        with exclusive_file_lock(repo.lock_path, timeout=repo.lock_timeout):
            _pin_backups(repo, dest)
        return [repo.directory / name for name, _ in _valid_entries(SqliteCaseRepository(dest), limit)]


def archive(repo, dest, limit):
    dest.mkdir(parents=True, exist_ok=True)
    bundle = dest / "sqlite"
    bundle.mkdir(mode=0o700)
    current = None
    problem = "MISSING"
    if repo.directory.is_dir():
        with exclusive_file_lock(repo.lock_path, timeout=repo.lock_timeout):
            if repo.path.is_file():
                shutil.copyfile(repo.path, bundle / "source-manifest")
                try:
                    current = repo._manifest()["current"]
                    _clone(repo.directory / current[0], bundle / current[0])
                except FileNotFoundError:
                    current = None
                except ERRORS:
                    problem = "INVALID"
                    current = None
            _pin_backups(repo, bundle)
    snapshot = SqliteCaseRepository(bundle)
    backups = _valid_entries(snapshot, limit)
    keep = {name for name, _ in backups}
    for name, _ in _entries(snapshot):
        if name not in keep:
            (bundle / name).unlink(missing_ok=True)
            (bundle / (name + ".sha256")).unlink(missing_ok=True)
    if current:
        try:
            checked_payload(snapshot._authenticated(current))
        except ERRORS:
            problem = "INVALID"
            evidence = bundle / "quarantine"
            evidence.mkdir(exist_ok=True)
            (bundle / current[0]).rename(evidence / current[0])
        else:
            snapshot._publish({"current": current, "backups": backups})
            (bundle / "source-manifest").unlink()
            return 0
    if (bundle / "source-manifest").exists():
        (bundle / "quarantine").mkdir(exist_ok=True)
        (bundle / "source-manifest").rename(bundle / "quarantine" / "CURRENT.invalid.json")
    (bundle / "RECOVERY.json").write_text(json.dumps({"backups": backups}) + "\n")
    (dest / f"ORDER_REVIEW_CASES_{problem}.txt").write_text(
        f"现役 SQLite 案例库缺失或损坏，已隔离可用故障材料。有效 SQLite 恢复点：{len(backups)}\n")
    return 3


def _source_digest(source):
    receipt = source.with_suffix(".sqlite.sha256")
    if receipt.is_file():
        digest = receipt.read_text(encoding="ascii").strip()
    else:
        owner = SqliteCaseRepository(source.parent)
        manifest = owner._manifest()
        digest = next((h for name, h in [manifest["current"], *manifest["backups"]] if name == source.name), None)
    if not digest or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise CaseRepositoryError("指定恢复源没有可信指纹收据或归档清单")
    return digest


def restore(repo, source):
    """先校验独立候选，再保护旧版本、发布及读回。恢复失败保留故障材料。"""
    source = source.resolve()
    with SingleInstanceGuard(instance_lock_path_for_case(repo.path)), exclusive_file_lock(repo.lock_path, timeout=repo.lock_timeout):
        original_manifest = repo.path.read_bytes() if repo.path.exists() else None
        before = None
        try:
            before = repo._manifest()
        except ERRORS:
            pass
        candidate = repo._new_file()
        try:
            if source.suffix == ".sqlite":
                expected = _source_digest(source)
                _clone(source, candidate)
                if _digest(candidate) != expected:
                    raise CaseRepositoryError("指定 SQLite 恢复源指纹不符")
            elif source.suffix == ".json" and source.name != "CURRENT.json":
                payload = json.loads(source.read_bytes())
                candidate.touch(mode=0o600)
                with _connect(candidate, writable=True) as db, db:
                    db.executescript(_SCHEMA)
                    _import_chunk(db, payload)
                if checked_payload(candidate) != payload_with_defaults(payload):
                    raise CaseRepositoryError("历史 JSON 转入 SQLite 后字段不一致")
                expected = _digest(candidate)
            else:
                raise CaseRepositoryError("请指定有指纹的 SQLite 文件或明确的历史案例 JSON")
            checked_payload(candidate)
            _sync(candidate)
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        old_ok = False
        if before:
            try:
                old = repo._authenticated(before["current"])
                checked_payload(old)
                old_ok = True
            except ERRORS:
                pass
        if old_ok:
            repo._checkpoint(old, before["current"][1], repo._new_file())
        if original_manifest is not None and not old_ok:
            evidence = repo.directory / ("quarantine-" + candidate.stem)
            evidence.mkdir(mode=0o700)
            (evidence / "CURRENT.json").write_bytes(original_manifest)
            if before and (repo.directory / before["current"][0]).is_file():
                _clone(repo.directory / before["current"][0], evidence / before["current"][0])
        # 只有全量校验有效的旧版本可以进入可恢复清单。
        backups = _valid_entries(repo, repo.backup_keep)
        new = {"current": [candidate.name, expected], "backups": backups}
        try:
            repo._publish(new)
            if repo._manifest() != new:
                raise CaseRepositoryError("恢复后的清单读回不一致")
            checked_payload(repo._authenticated(new["current"]))
        except Exception:
            if before is not None and old_ok:
                repo._publish(before)
                repo._authenticated(before["current"])
            else:
                if original_manifest is None:
                    repo.path.unlink(missing_ok=True)
                else:
                    with tempfile.NamedTemporaryFile(dir=repo.directory, delete=False) as tmp:
                        tmp.write(original_manifest)
                        tmp.flush()
                        os.fsync(tmp.fileno())
                    os.replace(tmp.name, repo.path)
                _sync(repo.directory)
            candidate.rename(candidate.with_suffix(".failed.sqlite"))
            raise
        if old_ok and old != source:
            old.unlink(missing_ok=True)
        for name, _ in _entries(repo):
            if repo.directory / name != source and name not in {entry[0] for entry in backups}:
                (repo.directory / name).unlink(missing_ok=True)
                (repo.directory / (name + ".sha256")).unlink(missing_ok=True)


def payload_with_defaults(payload):
    return {"orderAssignments": [], "ruleStats": {}, **payload}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    ar = sub.add_parser("archive")
    ar.add_argument("--destination", required=True, type=Path)
    ar.add_argument("--limit", default=3, type=int)
    ex = sub.add_parser("export")
    ex.add_argument("--output", type=Path, required=True)
    for p in (ar, ex):
        p.add_argument("--target", type=Path, default=default_case_path())
    args = parser.parse_args()
    if args.target.name != "CURRENT.json":
        parser.error("--target 须指向 SQLite 的 CURRENT.json")
    repo = SqliteCaseRepository(args.target.parent)
    if args.command == "archive":
        if args.limit < 1:
            parser.error("--limit 必须大于零")
        return archive(repo, args.destination, args.limit)
    export_json(repo, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
