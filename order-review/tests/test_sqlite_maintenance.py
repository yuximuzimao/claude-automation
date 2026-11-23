import json
from pathlib import Path
import shutil

import pytest

from order_review.case_repository import CaseRepositoryError, Decision, DecisionSource, JsonCaseRepository, sidecar_directory
from order_review.instance_lock import AlreadyRunningError, SingleInstanceGuard, instance_lock_path_for_case
from order_review.package_plan import PackageDraft, SourceSnapshot
from order_review.sqlite_case_repository import SqliteCaseRepository, _digest
from order_review.sqlite_maintenance import archive, audit_path, export_json, list_backups, restore
from order_review.sqlite_migrate import migrate_locked, reconcile
from order_review.sqlite_trial import sample_order


def confirm(repo, n, **kwargs):
    source = SourceSnapshot.from_order_snapshot(sample_order(n))
    return repo.confirm(source, PackageDraft.single_package(source).confirm(source),
                        Decision(source=DecisionSource.MANUAL), **kwargs)


@pytest.fixture
def converted(tmp_path):
    original = tmp_path / "cases.json"
    json_repo = JsonCaseRepository(original)
    first = confirm(json_repo, 1)
    confirm(json_repo, 1, previous_case_id=first.case_id)
    backup = tmp_path / "original.json"
    shutil.copyfile(original, backup)
    path = tmp_path / "sqlite"
    result = migrate_locked(original, backup, path)
    assert result["caseVersionLinks"] == result["assignmentVersionLinks"] == 1
    assert result["cases"] == result["assignments"] == 2
    assert _digest(original) == _digest(backup)
    return SqliteCaseRepository(path), original


def test_reconcile_export_and_manual_restore(converted, tmp_path):
    repo, old = converted
    confirm(repo, 2)
    assert audit_path(repo.path).case_count == 3
    external = tmp_path / "export.json"
    export_json(repo, external)
    assert external.stat().st_mode & 0o077 == 0
    assert len(json.loads(external.read_bytes())["cases"]) == 3
    with pytest.raises(FileExistsError):
        export_json(repo, external)
    backup = list_backups(repo, 1)[0]
    restore(repo, backup)
    assert reconcile(repo, old)["cases"] == 2
    restore(repo, external)
    assert reconcile(repo, external)["cases"] == 3
    restore(repo, old)
    assert reconcile(repo, old)["caseVersionLinks"] == 1


def test_restore_refuses_active_app_and_invalid_source(converted):
    repo, old = converted
    assert instance_lock_path_for_case(repo.path) == instance_lock_path_for_case(old)
    assert sidecar_directory(repo.path) == old.parent
    checkpoint = list_backups(repo)[0]
    before = repo.path.read_bytes()
    with SingleInstanceGuard(instance_lock_path_for_case(old)), pytest.raises(AlreadyRunningError):
        restore(repo, checkpoint)
    checkpoint.with_suffix(".sqlite.sha256").write_text("0" * 64)
    with pytest.raises(CaseRepositoryError):
        restore(repo, checkpoint)
    assert repo.path.read_bytes() == before


def test_corrupt_manifest_or_database_archive_restores_into_clean_store(converted, tmp_path):
    repo, old = converted
    repo.path.write_bytes(b"broken")
    assert archive(repo, tmp_path / "archive", 3) == 3
    recovery = SqliteCaseRepository(tmp_path / "archive/sqlite")
    checkpoint = list_backups(recovery, 1)[0]
    restore(repo, checkpoint)
    assert reconcile(repo, old)["cases"] == 2
    assert next(repo.directory.glob("quarantine-*/CURRENT.json")).read_bytes() == b"broken"


def test_changed_source_refuses_migration_without_target(converted, tmp_path):
    _, old = converted
    backup = tmp_path / "another.json"
    backup.write_bytes(old.read_bytes() + b"\n")
    with pytest.raises(CaseRepositoryError):
        migrate_locked(old, backup, tmp_path / "new")
    assert not (tmp_path / "new").exists()
