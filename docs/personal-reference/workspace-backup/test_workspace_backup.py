import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

from order_review.case_repository import Decision, DecisionSource
from order_review.models import OrderSnapshot, Product
from order_review.package_plan import PackageDraft, SourceSnapshot
from order_review.sqlite_case_repository import SqliteCaseRepository


BACKUP_TOOL_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = BACKUP_TOOL_DIR.parents[2]


@pytest.fixture
def repository(tmp_path):
    empty = {"schemaVersion": 1, "cases": [], "orderAssignments": [], "ruleStats": {}}
    return SqliteCaseRepository.import_copy(tmp_path / "application-support" / "sqlite", [empty])


def save_case(repo, n, **options):
    order_id = f"local-{n}"
    order = OrderSnapshot(
        is_expanded=True, system_order_id=order_id,
        products=[Product(title="样品", standard_name="样品", short_name="样品",
                          merchant_code="sample", quantity=3, platform_order_number=order_id)],
    )
    source = SourceSnapshot.from_order_snapshot(order)
    plan = PackageDraft.single_package(source).confirm(source)
    return repo.confirm(source, plan, Decision(source=DecisionSource.MANUAL), **options)


def valid_event():
    return {
        "schemaVersion": 1, "eventId": "event-1", "occurredAt": "2026-07-23T01:00:00Z",
        "eventType": "shown", "applicationSessionId": "session-1", "orderSignature": "order-1",
        "recommendationId": "rule-1", "ruleId": "rule-1", "matchType": "exact_structure",
        "algorithmVersion": 1, "sourceCaseIds": ["case-1"],
    }


def run_archive(tmp_path, repo, expected=0, **settings):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "marker.txt").write_text("workspace survives")
    backup_dir = tmp_path / "archives"
    health = backup_dir / "order-review-health.txt"
    env = {
        **os.environ,
        "WORKSPACE_BACKUP_SOURCE_DIR": str(workspace),
        "WORKSPACE_BACKUP_DIR": str(backup_dir),
        "WORKSPACE_BACKUP_KEEP": "2",
        "ORDER_REVIEW_CASE_FILE": str(repo.path),
        "ORDER_REVIEW_CASE_BACKUP_INCLUDE": "3",
        "ORDER_REVIEW_EVENT_FILE": str(tmp_path / "events.jsonl"),
        "ORDER_REVIEW_HEALTH_FILE": str(health),
        "ORDER_REVIEW_SOURCE_DIR": str(WORKSPACE_ROOT / "order-review" / "src"),
        "ORDER_REVIEW_PYTHON": sys.executable,
        **settings,
    }
    result = subprocess.run([str(BACKUP_TOOL_DIR / "backup-workspace.sh")], env=env, cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == expected, result.stdout + result.stderr
    report = dict(line.split("=", 1) for line in health.read_text().splitlines())
    assert report["status"] == ("healthy" if expected == 0 else "degraded")
    archive = Path(report["archive"])
    assert archive.is_file() and archive.parent == backup_dir
    return archive


def extract(archive, dest):
    with tarfile.open(archive) as bundle:
        bundle.extractall(dest, filter="data")
    assert (dest / "marker.txt").read_text() == "workspace survives"
    return dest / "order-review-data"


def sqlite_hashes(root):
    return {hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*.sqlite")}


def test_archive_is_independent_and_preserves_versions_and_rotation(tmp_path, repository):
    first = save_case(repository, 1)
    save_case(repository, 1, previous_case_id=first.case_id)
    expected_snapshot = repository.read_snapshot()
    event = json.dumps(valid_event()) + "\n"
    (tmp_path / "events.jsonl").write_text(event)
    workspace_backup = tmp_path / "workspace" / "project" / "backups"
    workspace_backup.mkdir(parents=True)
    (workspace_backup / "private.txt").write_text("excluded")
    for _ in range(3):
        archive = run_archive(tmp_path, repository)

    assert len(list(archive.parent.glob("workspace-*.tar.gz"))) == 2
    dest = tmp_path / "unpacked"
    exported = extract(archive, dest)
    assert not (dest / "project" / "backups" / "private.txt").exists()
    assert (exported / "recommendation-events.jsonl").read_text() == event
    assert not (exported / "cases.json").exists()
    repository.directory.rename(tmp_path / "original-offline")
    reopened = SqliteCaseRepository(exported / "sqlite")
    assert reopened.read_snapshot() == expected_snapshot
    backup_entries = reopened._manifest()["backups"]
    assert len(backup_entries) == 2
    for filename, digest in backup_entries:
        assert (reopened.directory / (filename + ".sha256")).is_file()
        assert hashlib.sha256((reopened.directory / filename).read_bytes()).hexdigest() == digest


def test_corrupt_active_preserved_and_latest_valid_backup_selected(tmp_path, repository):
    for n in range(3):
        save_case(repository, n)
    manifest = repository._manifest()
    damaged = b"broken active SQLite bytes"
    (repository.directory / manifest["current"][0]).write_bytes(damaged)
    newest, previous, oldest = manifest["backups"][:3]
    (repository.directory / newest[0]).write_bytes(b"broken backup bytes")
    archive = run_archive(tmp_path, repository, expected=3, ORDER_REVIEW_CASE_BACKUP_INCLUDE="1")
    exported = extract(archive, tmp_path / "unpacked")
    assert (exported / "ORDER_REVIEW_CASES_INVALID.txt").is_file()
    quarantine = exported / "sqlite" / "quarantine"
    assert any(p.read_bytes() == damaged for p in quarantine.iterdir() if p.is_file())
    catalog = json.loads((exported / "sqlite" / "RECOVERY.json").read_text())
    assert catalog["backups"] == [previous]
    hashes = sqlite_hashes(exported / "sqlite")
    assert previous[1] in hashes and oldest[1] not in hashes
    assert not (exported / "sqlite" / "CURRENT.json").exists()


def test_missing_manifest_keeps_recovery_points(tmp_path, repository):
    for n in range(2):
        save_case(repository, n)
    newest = repository._manifest()["backups"][0]
    repository.path.unlink()
    archive = run_archive(tmp_path, repository, expected=3)
    exported = extract(archive, tmp_path / "unpacked")
    assert (exported / "ORDER_REVIEW_CASES_MISSING.txt").is_file()
    recovery = json.loads((exported / "sqlite" / "RECOVERY.json").read_text())
    assert newest in recovery["backups"]
    assert not (exported / "sqlite" / "CURRENT.json").exists()
    assert newest[1] in sqlite_hashes(exported / "sqlite")


def test_invalid_events_mark_degraded_with_usable_case_store(tmp_path, repository):
    save_case(repository, 1)
    bad_event = b"{broken event}\n"
    (tmp_path / "events.jsonl").write_bytes(bad_event)
    exported = extract(run_archive(tmp_path, repository, expected=3), tmp_path / "unpacked")
    assert (exported / "ORDER_REVIEW_EVENTS_INVALID.txt").is_file()
    assert (exported / "recommendation-events.invalid.jsonl").read_bytes() == bad_event
    assert SqliteCaseRepository(exported / "sqlite").read_snapshot() == repository.read_snapshot()


def test_degraded_archive_keeps_previous_backup_until_healthy_replacement(tmp_path, repository):
    save_case(repository, 1)
    keep_one = {"WORKSPACE_BACKUP_KEEP": "1"}
    first = run_archive(tmp_path, repository, **keep_one)
    # Keep rotation order deterministic even when all three runs finish in one second.
    previous = first.rename(first.with_name("workspace-20000101-000000-1.tar.gz"))
    previous_bytes = previous.read_bytes()
    events = tmp_path / "events.jsonl"
    events.write_text("{broken event}\n")

    degraded = run_archive(tmp_path, repository, expected=3, **keep_one)
    assert previous.read_bytes() == previous_bytes
    assert set(previous.parent.glob("workspace-*.tar.gz")) == {previous, degraded}
    degraded.rename(degraded.with_name("workspace-20000102-000000-1.tar.gz"))

    events.write_text(json.dumps(valid_event()) + "\n")
    replacement = run_archive(tmp_path, repository, **keep_one)
    assert set(previous.parent.glob("workspace-*.tar.gz")) == {replacement}
    exported = extract(replacement, tmp_path / "unpacked")
    assert SqliteCaseRepository(exported / "sqlite").read_snapshot() == repository.read_snapshot()


def test_preferred_trial_log_is_included_in_workspace_backup(tmp_path, repository):
    trail = tmp_path / "preferred-plan-trial.jsonl"
    trail.write_text(json.dumps({
        "version": 1, "event": "shown", "orderKey": "key", "systemOrderId": "local",
        "occurredAt": "2026-11-26T12:30:00Z", "platformOrderNumbers": ["sample"],
        "suggestedPackages": None, "basis": "等待人工核对",
    }) + "\n")
    archive = extract(run_archive(tmp_path, repository), tmp_path / "unpacked")
    assert (archive / trail.name).read_bytes() == trail.read_bytes()


def test_unexpected_export_failure_keeps_workspace_and_quarantines_partial_snapshot(tmp_path, repository):
    stub = tmp_path / "failed-exporter"
    stub.write_text(
        '#!/bin/sh\n'
        'while [ "$1" != "--destination" ]; do shift; done\n'
        'mkdir -p "$2/sqlite"\n'
        'echo partial > "$2/sqlite/CURRENT.json"\n'
        'exit 2\n'
    )
    stub.chmod(0o700)
    exported = extract(run_archive(tmp_path, repository, expected=3, ORDER_REVIEW_PYTHON=str(stub)),
                       tmp_path / "unpacked")
    assert (exported / "ORDER_REVIEW_CASES_ARCHIVE_FAILED.txt").is_file()
    assert not (exported / "sqlite" / "CURRENT.json").exists()
    assert (exported / "sqlite.incomplete" / "CURRENT.json").read_text() == "partial\n"
