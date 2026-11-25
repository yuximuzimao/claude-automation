"""按单保存、整库指纹校验的审单 SQLite 仓库。"""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import ctypes
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from uuid import uuid4

from .case_repository import (
    CaseRepositoryError, ConfirmedCase, Decision, JsonCaseRepository,
    OrderAssignment, RepositorySnapshot,
)
from .case_validation import validate_case_payload
from .file_lock import exclusive_file_lock
from .order_identity import same_order_signature_key
from .package_plan import PackagePlan, SCHEMA_VERSION, SourceSnapshot

_SCHEMA = """
CREATE TABLE cases (
    id TEXT PRIMARY KEY, signature TEXT, snapshot TEXT NOT NULL,
    version INTEGER NOT NULL, payload BLOB NOT NULL, UNIQUE(signature, version)
);
CREATE INDEX cases_snapshot ON cases(snapshot);
CREATE TABLE assignments (
    id TEXT PRIMARY KEY, signature TEXT NOT NULL, version INTEGER NOT NULL,
    case_id TEXT NOT NULL REFERENCES cases(id), payload BLOB NOT NULL,
    UNIQUE(signature, version)
);
CREATE TABLE stats (id TEXT PRIMARY KEY, payload BLOB NOT NULL);
"""
logger = logging.getLogger(__name__)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _clone(source, dest):
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.clonefile(os.fsencode(source), os.fsencode(dest), 0) == 0:
            return
        error = ctypes.get_errno()
        if error not in (errno.ENOTSUP, errno.EXDEV, errno.ENOSYS):
            raise OSError(error, os.strerror(error))
    shutil.copyfile(source, dest)
    if _digest(dest) != _digest(source):
        raise CaseRepositoryError("数据库文件复制后指纹不一致")


def _connect(path, *, writable=False):
    mode = "rw" if writable else "ro"
    db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if writable:
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise CaseRepositoryError("副本必须使用独立的回滚日志")
            db.execute("PRAGMA synchronous=EXTRA")
            db.execute("PRAGMA fullfsync=ON")
    except BaseException:
        db.close()
        raise
    return closing(db)


def _validate(payload):
    report = validate_case_payload(payload)
    if not report.valid:
        raise CaseRepositoryError("案例校验失败：" + "；".join(i.code for i in report.errors))


def _insert_case(db, raw, signature):
    db.execute("INSERT INTO cases VALUES(?,?,?,?,?)", (
        raw["caseId"], signature, raw["sourceSnapshot"]["snapshotId"],
        raw.get("orderVersion", 1), _encode(raw),
    ))


def _insert_assignment(db, raw):
    db.execute("INSERT INTO assignments VALUES(?,?,?,?,?)", (
        raw["assignmentId"], raw["sameOrderSignature"], raw.get("version", 1),
        raw["caseId"], _encode(raw),
    ))


def _import_chunk(db, payload):
    _validate(payload)
    for raw in payload["cases"]:
        signature = same_order_signature_key(SourceSnapshot.from_dict(raw["sourceSnapshot"]))
        _insert_case(db, raw, signature)
    for raw in payload.get("orderAssignments", []):
        _insert_assignment(db, raw)
    for key, value in payload.get("ruleStats", {}).items():
        db.execute("INSERT INTO stats VALUES(?,?)", (key, _encode(value)))


def _verify_import(db, payload):
    # 逐项读回源记录，也核对历史中的未知字段。
    for table, key_field, rows in (
        ("cases", "caseId", payload["cases"]),
        ("assignments", "assignmentId", payload.get("orderAssignments", [])),
    ):
        for raw in rows:
            row = db.execute(f"SELECT payload FROM {table} WHERE id=?", (raw[key_field],)).fetchone()
            if row != (_encode(raw),):
                raise CaseRepositoryError("导入案例或索引读回不一致")
    for key, value in payload.get("ruleStats", {}).items():
        if db.execute("SELECT payload FROM stats WHERE id=?", (key,)).fetchone() != (_encode(value),):
            raise CaseRepositoryError("导入的规则统计读回不一致")


def _order_history(db, source, previous_id=None):
    """取本单以及版本链所依赖的案例、采用关系，供同一业务校验器检查。"""
    cases, assignments = {}, {}
    signatures, ids = set(), set()
    signature = same_order_signature_key(source)
    pending_signatures = [signature] if signature else []
    pending_ids = [previous_id] if previous_id else []
    if not signature:
        pending_ids.extend(row[0] for row in db.execute(
            "SELECT id FROM cases WHERE snapshot=?", (source.snapshot_id,)))
    while pending_signatures or pending_ids:
        while pending_signatures:
            key = pending_signatures.pop()
            if key in signatures:
                continue
            signatures.add(key)
            pending_ids.extend(r[0] for r in db.execute("SELECT id FROM cases WHERE signature=?", (key,)))
            for ident, ref, payload in db.execute(
                "SELECT id,case_id,payload FROM assignments WHERE signature=?", (key,)
            ):
                assignments[ident] = json.loads(payload)
                pending_ids.append(ref)
        while pending_ids:
            key = pending_ids.pop()
            if key in ids:
                continue
            ids.add(key)
            row = db.execute("SELECT signature,payload FROM cases WHERE id=?", (key,)).fetchone()
            if row is None:
                raise CaseRepositoryError("关联案例不存在")
            sig, raw = row[0], json.loads(row[1])
            cases[key] = raw
            if sig and sig not in signatures:
                pending_signatures.append(sig)
            if raw.get("previousCaseId"):
                pending_ids.append(raw["previousCaseId"])
    return {"schemaVersion": SCHEMA_VERSION, "cases": list(cases.values()),
            "orderAssignments": list(assignments.values()), "ruleStats": {}}


def _superseded_cases(db, own_cases, own_assignment_ids):
    """保留仍被其他订单的历史记录引用的旧案例及其前序。"""
    if not own_cases:
        return set()
    ids = set(own_cases)
    markers = ",".join("?" for _ in ids)
    retained = {
        case_id for assignment_id, case_id in db.execute(
            f"SELECT id, case_id FROM assignments WHERE case_id IN ({markers})", tuple(ids),
        ) if assignment_id not in own_assignment_ids
    }
    retained.update(
        previous_id for case_id, previous_id in db.execute(
            f"""SELECT id, json_extract(payload, '$.previousCaseId') FROM cases
                WHERE json_extract(payload, '$.previousCaseId') IN ({markers})""", tuple(ids),
        ) if case_id not in ids
    )
    for case_id in tuple(retained):
        previous = own_cases[case_id].previous_case_id
        while previous in ids and previous not in retained:
            retained.add(previous)
            previous = own_cases[previous].previous_case_id
    return ids - retained


class SqliteCaseRepository(JsonCaseRepository):
    """CURRENT 将唯一现役数据库文件与其可信指纹一起原子发布。"""

    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        super().__init__(self.directory / "CURRENT.json")
        self._generation = None

    @classmethod
    def import_copy(cls, directory, chunks):
        repo = cls(directory)
        repo.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        database = repo._new_file()
        database.touch(mode=0o600)
        counts = [0, 0, 0]
        with _connect(database, writable=True) as db:
            db.executescript(_SCHEMA)
            for chunk in chunks:
                with db:
                    _import_chunk(db, chunk)
                with _connect(database) as independent:
                    _verify_import(independent, chunk)
                for i, key in enumerate(("cases", "orderAssignments", "ruleStats")):
                    counts[i] += len(chunk.get(key, ()))
            for expected, table in zip(counts, ("cases", "assignments", "stats")):
                if db.execute(f"SELECT count(*) FROM {table}").fetchone() != (expected,):
                    raise CaseRepositoryError("导入数量不一致")
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
                raise CaseRepositoryError("导入数据库完整性检查失败")
        _sync(database)
        repo._publish({"current": [database.name, _digest(database)], "backups": []})
        return repo

    def _new_file(self):
        return self.directory / f"{uuid4().hex}.sqlite"

    def _manifest(self):
        manifest = json.loads(self.path.read_bytes())
        if not isinstance(manifest, dict) or not isinstance(manifest.get("backups"), list):
            raise CaseRepositoryError("SQLite 版本清单格式无效")
        names = set()
        for entry in [manifest.get("current"), *manifest["backups"]]:
            if not isinstance(entry, list) or len(entry) != 2 or not all(isinstance(v, str) for v in entry):
                raise CaseRepositoryError("SQLite 清单缺少版本或指纹")
            filename, digest = entry
            if filename in names or not re.fullmatch(r"[0-9a-f]{32}\.sqlite", filename) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise CaseRepositoryError("SQLite 库版本或指纹记录无效")
            names.add(filename)
        return manifest

    def _publish(self, manifest):
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(_encode(manifest))
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, self.path)
            _sync(self.directory)
        finally:
            temporary.unlink(missing_ok=True)

    def _checkpoint(self, source, digest, path):
        _clone(source, path)
        _sync(path)
        entry = [path.name, digest]
        self._authenticated(entry)
        receipt = path.with_suffix(".sqlite.sha256")
        with receipt.open("x", encoding="ascii") as fh:
            fh.write(digest + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        _sync(self.directory)
        return entry

    def _authenticated(self, entry):
        path = self.directory / entry[0]
        if _digest(path) != entry[1]:
            raise CaseRepositoryError("案例库整库指纹不一致，已停止保存")
        return path

    def read_snapshot(self):
        with exclusive_file_lock(self.lock_path, timeout=self.lock_timeout):
            entry = self._manifest()["current"]
            path = self.directory / entry[0]
            token = (tuple(entry), path.stat().st_mtime_ns)
            if token != self._generation:
                self._authenticated(entry)
                with _connect(path) as db:
                    cases = tuple(ConfirmedCase.from_dict(json.loads(r[0])) for r in db.execute("SELECT payload FROM cases"))
                    assignments = tuple(OrderAssignment.from_dict(json.loads(r[0])) for r in db.execute("SELECT payload FROM assignments"))
                    raw_stats = {k: json.loads(v) for k, v in db.execute("SELECT id,payload FROM stats")}
                    stats = self._parse_rule_stats({"ruleStats": raw_stats})
                self._cached_snapshot = RepositorySnapshot(cases, assignments, stats)
                self._generation = token
            return self._snapshot_copy(self._cached_snapshot)

    def confirmation_source(self, case_id):
        # 精确历史直接采用仍然不写库，但放行前须核对当前磁盘版本。
        with exclusive_file_lock(self.lock_path, timeout=self.lock_timeout):
            path = self._authenticated(self._manifest()["current"])
            with _connect(path) as db:
                row = db.execute("SELECT payload FROM cases WHERE id=?", (case_id,)).fetchone()
                if row is None:
                    return None
                case = ConfirmedCase.from_dict(json.loads(row[0]))
                _validate(_order_history(db, case.source_snapshot, case_id))
                return case

    def _write_order(self, path, source, plan, decision, options):
        with _connect(path, writable=True) as db, db:
            db.execute("BEGIN IMMEDIATE")
            history = _order_history(db, source, options["previous_case_id"])
            cases = [ConfirmedCase.from_dict(item) for item in history["cases"]]
            assignments = [OrderAssignment.from_dict(item) for item in history["orderAssignments"]]
            signature = same_order_signature_key(source)
            own_cases = {
                c.case_id: c for c in cases if (
                    same_order_signature_key(c.source_snapshot) == signature
                    if signature else c.source_snapshot.snapshot_id == source.snapshot_id
                )
            }
            own_assignments = [a for a in assignments if a.same_order_signature == signature]
            previous_id = options["previous_case_id"]
            if previous_id:
                if own_assignments:
                    current_id = max(own_assignments, key=lambda a: a.version).case_id
                else:
                    current = max(own_cases.values(), key=lambda c: c.order_version, default=None)
                    current_id = current.case_id if current else None
                if current_id != previous_id:
                    raise CaseRepositoryError("本单已保存其他方案，请刷新后重新修改")

            count = len(assignments)
            saved = self._append_confirmation(cases, assignments, source, plan, decision, **options)
            assignment = assignments[-1] if len(assignments) != count else None
            removed_cases, removed_assignments = set(), set()
            if saved.previous_case_id:
                removed_assignments = {a.assignment_id for a in own_assignments}
                removed_cases = _superseded_cases(db, own_cases, removed_assignments)
                # 旧版存在跨订单采用后再修改的记录。保留仍在用的版本链索引，避免断开历史订单。
                if any(c.previous_case_id and c.previous_case_id not in own_cases
                       for c in own_cases.values() if c.case_id not in removed_cases):
                    removed_assignments.clear()
                    removed_cases = _superseded_cases(db, own_cases, removed_assignments)
                db.executemany("DELETE FROM assignments WHERE id=?", ((ident,) for ident in removed_assignments))
                db.executemany("DELETE FROM cases WHERE id=?", ((ident,) for ident in removed_cases))
                latest_version = max((c.order_version for c in own_cases.values()), default=0)
                saved = replace(saved, previous_case_id=None, replaces_previous=True,
                                order_version=max(saved.order_version, latest_version + 1))
                if assignment:
                    assignment = replace(assignment, previous_assignment_id=None, replaces_previous=True)
            _insert_case(db, saved.to_dict(), signature)
            if assignment:
                _insert_assignment(db, assignment.to_dict())
            _validate(_order_history(db, source, saved.case_id))
        return saved, assignment, removed_cases, removed_assignments

    def _verify_order(self, path, saved, assignment, removed_cases, removed_assignments):
        with _connect(path) as db:
            actual = db.execute("SELECT payload FROM cases WHERE id=?", (saved.case_id,)).fetchone()
            if actual != (_encode(saved.to_dict()),):
                raise CaseRepositoryError("已写入方案与保存请求不一致")
            if assignment:
                actual = db.execute("SELECT payload FROM assignments WHERE id=?", (assignment.assignment_id,)).fetchone()
                if actual != (_encode(assignment.to_dict()),):
                    raise CaseRepositoryError("订单索引读回不一致")
            for table, removed in (("cases", removed_cases), ("assignments", removed_assignments)):
                if any(db.execute(f"SELECT 1 FROM {table} WHERE id=?", (ident,)).fetchone() for ident in removed):
                    raise CaseRepositoryError("已替换的旧方案或索引仍存在")
            _validate(_order_history(db, saved.source_snapshot, saved.case_id))

    def confirm(self, source_snapshot: SourceSnapshot, package_plan: PackagePlan, decision: Decision,
                *, confirmed_at=None, allow_same_snapshot=False, previous_case_id=None, rule_id=None):
        options = dict(confirmed_at=confirmed_at, allow_same_snapshot=allow_same_snapshot,
                       previous_case_id=previous_case_id, rule_id=rule_id)
        with exclusive_file_lock(self.lock_path, timeout=self.lock_timeout):
            before = self._manifest()
            old = self._authenticated(before["current"])
            backup, candidate = self._new_file(), self._new_file()
            publishing = False
            try:
                backup_entry = self._checkpoint(old, before["current"][1], backup)
                _clone(old, candidate)
                written = self._write_order(candidate, source_snapshot, package_plan, decision, options)
                saved, assignment, removed_cases, removed_assignments = written
                self._verify_order(candidate, *written)
                _sync(candidate)
                after = {"current": [candidate.name, _digest(candidate)],
                         "backups": [backup_entry, *before["backups"]][:self.backup_keep]}
                _sync(self.directory)
                publishing = True
                self._publish(after)
                if self._manifest() != after:
                    raise CaseRepositoryError("保存后的版本与指纹清单读回不一致")
                self._verify_order(self._authenticated(after["current"]), *written)
            except Exception:
                if publishing:
                    # 锁仍持有；旧版本及其备份均保留到恢复验证完成。
                    try:
                        self._authenticated(before["current"])
                    except (OSError, CaseRepositoryError):
                        self._authenticated(backup_entry)
                        replacement = self._new_file()
                        _clone(backup, replacement)
                        _sync(replacement)
                        if old.exists():
                            old.rename(old.with_suffix(".failed.sqlite"))
                        os.replace(replacement, old)
                    self._publish(before)
                    if self._manifest() != before:
                        raise CaseRepositoryError("回滚版本清单失败，已保留全部恢复材料")
                    self._authenticated(before["current"])
                if candidate.exists():
                    candidate.rename(candidate.with_suffix(".failed.sqlite"))
                if not publishing:
                    backup.unlink(missing_ok=True)
                    backup.with_suffix(".sqlite.sha256").unlink(missing_ok=True)
                raise

            if self._generation and self._generation[0] == tuple(before["current"]):
                snapshot = self._cached_snapshot
                self._cached_snapshot = RepositorySnapshot(
                    tuple(case for case in snapshot.cases if case.case_id not in removed_cases) + (saved,),
                    tuple(item for item in snapshot.assignments if item.assignment_id not in removed_assignments)
                    + ((assignment,) if assignment else ()),
                    snapshot.rule_stats,
                )
                self._generation = (tuple(after["current"]), candidate.stat().st_mtime_ns)
            for obsolete in [old, *(self.directory / row[0] for row in before["backups"][self.backup_keep - 1:])]:
                try:
                    obsolete.unlink()
                    obsolete.with_suffix(".sqlite.sha256").unlink(missing_ok=True)
                except OSError:
                    logger.warning("无法清理未引用的旧副本 %s", obsolete.name)
            return saved
