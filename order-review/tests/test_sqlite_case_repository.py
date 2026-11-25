from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from order_review import sqlite_case_repository as store
from order_review.case_repository import CaseRepositoryError, Decision, DecisionSource, DuplicateCaseError
from order_review.order_identity import same_order_signature_key
from order_review.package_plan import PackageDraft, SourceSnapshot
from order_review.recommendations import find_exact_recommendations
from order_review.sqlite_trial import sample_order

MANUAL = Decision(source=DecisionSource.MANUAL)


@pytest.fixture
def repo(tmp_path):
    empty = {"schemaVersion": 1, "cases": [], "orderAssignments": [], "ruleStats": {}}
    return store.SqliteCaseRepository.import_copy(tmp_path / "store", [empty])


def save(repo, n=1, **kwargs):
    source = SourceSnapshot.from_order_snapshot(sample_order(n))
    plan = PackageDraft.single_package(source).confirm(source)
    return repo.confirm(source, plan, MANUAL, **kwargs)


def test_versions_reopen_and_retention(repo):
    repo.backup_keep = 2
    first = save(repo)
    assert repo.read_snapshot().cases == (first,)
    second = save(repo, previous_case_id=first.case_id)
    assert second.order_version == 2
    assert repo.read_snapshot().cases == (second,)
    save(repo, 2)
    reopened = store.SqliteCaseRepository(repo.directory)
    snapshot = reopened.read_snapshot()
    assert len(snapshot.cases) == len(snapshot.assignments) == 2
    assert snapshot.assignments[0].version == 2
    assert snapshot.assignments[0].previous_assignment_id is None
    assert reopened.confirmation_source(second.case_id).previous_case_id is None
    assert reopened.confirmation_source(first.case_id) is None
    backups = reopened._manifest()["backups"]
    assert len(backups) == 2
    for entry in backups:
        with store._connect(reopened._authenticated(entry)) as db:
            assert db.execute("SELECT count(*) FROM cases").fetchone() == (1,)


def test_replaced_legacy_case_remains_available_only_to_its_linked_order(repo, tmp_path):
    original = save(repo)
    initial = repo.read_snapshot().assignments[0]
    order = sample_order(1)
    linked = SourceSnapshot.from_order_snapshot(replace(
        order, system_order_id="LINKED", order_numbers=("LINKED",),
        products=[replace(order.products[0], platform_order_number="LINKED")],
    ))
    adopted = replace(initial, assignment_id="assignment-linked",
                      same_order_signature=same_order_signature_key(linked))
    replica = store.SqliteCaseRepository.import_copy(tmp_path / "legacy", [{
        "schemaVersion": 1, "cases": [original.to_dict()],
        "orderAssignments": [initial.to_dict(), adopted.to_dict()],
    }])
    updated = save(replica, previous_case_id=original.case_id)
    snapshot = replica.read_snapshot()
    assert replica.find_same_order(original.source_snapshot, snapshot=snapshot).case == updated
    assert replica.find_same_order(linked, snapshot=snapshot).case == original
    assert [a.assignment_id for a in snapshot.assignments if a.case_id == original.case_id] == [adopted.assignment_id]
    result = find_exact_recommendations(linked, list(snapshot.cases))
    assert result.candidates[0].source_case_ids == (updated.case_id,)
    with pytest.raises(CaseRepositoryError, match="已保存其他方案"):
        save(replica, previous_case_id=original.case_id)


def test_stale_writer_and_duplicate_are_serialized(repo):
    other = store.SqliteCaseRepository(repo.directory)
    other.read_snapshot()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save, target) for target in (repo, other)]
    errors = [f.exception() for f in futures]
    assert errors.count(None) == 1
    assert any(isinstance(error, DuplicateCaseError) for error in errors)
    save(other, 2)
    assert len(repo.read_snapshot().cases) == 2


def test_unrelated_corruption_aborts_before_backup_and_blocks_exact_adoption(repo):
    first = save(repo)
    before = repo._manifest()
    with store._connect(repo._authenticated(before["current"]), writable=True) as db, db:
        db.execute("UPDATE cases SET payload=? WHERE id=?", (b"{}", first.case_id))
    with pytest.raises(CaseRepositoryError, match="整库指纹"):
        save(repo, 2)
    with pytest.raises(CaseRepositoryError, match="整库指纹"):
        repo.confirmation_source(first.case_id)
    assert repo._manifest() == before


@pytest.mark.parametrize("failure", ["backup", "transaction", "post", "manifest"])
def test_failures_preserve_verified_previous_version(repo, monkeypatch, failure):
    first = save(repo)
    before = repo._manifest()
    with monkeypatch.context() as m:
        if failure == "backup":
            def damage(src, dest):
                dest.write_bytes(b"invalid")
            m.setattr(store, "_clone", damage)
        elif failure == "transaction":
            def fail_after_case(*args):
                raise OSError("模拟第二次 INSERT 失败")
            m.setattr(store, "_insert_assignment", fail_after_case)
        elif failure == "post":
            verify = repo._verify_order
            def bad_read(path, *written):
                if repo._manifest() != before:
                    raise OSError("模拟发布后读回失败")
                verify(path, *written)
            m.setattr(repo, "_verify_order", bad_read)
        else:
            publish = repo._publish
            def fail_manifest(manifest):
                publish(manifest)
                if manifest != before:
                    raise OSError("模拟发布后目录同步失败")
            m.setattr(repo, "_publish", fail_manifest)
        with pytest.raises((CaseRepositoryError, OSError)):
            save(repo, 2)
    assert repo._manifest() == before
    repo._authenticated(before["current"])
    if failure in {"post", "manifest"}:
        assert list(repo.directory.glob("*.failed.sqlite"))
        assert any(p.read_text().strip() == before["current"][1] for p in repo.directory.glob("*.sqlite.sha256"))
    assert [c.case_id for c in repo.read_snapshot().cases] == [first.case_id]
    save(repo, 2)
    assert len(repo.read_snapshot().cases) == 2



def test_changed_unrelated_row_after_publish_is_detected_and_rolled_back(repo, monkeypatch):
    original = save(repo)
    before = repo._manifest()
    publish = repo._publish

    def damage_published_copy(manifest):
        publish(manifest)
        if manifest != before:
            path = repo.directory / manifest["current"][0]
            with store._connect(path, writable=True) as db, db:
                db.execute("UPDATE cases SET payload=? WHERE id=?", (b"{}", original.case_id))

    with monkeypatch.context() as m:
        m.setattr(repo, "_publish", damage_published_copy)
        with pytest.raises(CaseRepositoryError, match="整库指纹"):
            save(repo, 2)
    assert repo._manifest() == before
    reopened = store.SqliteCaseRepository(repo.directory)
    assert [c.case_id for c in reopened.read_snapshot().cases] == [original.case_id]

def test_import_preserves_legacy_rule_without_embedded_id(tmp_path):
    payload = {"schemaVersion": 1, "cases": [], "ruleStats": {"old-rule": {"directUseCount": 2}}}
    repo = store.SqliteCaseRepository.import_copy(tmp_path / "store", [payload])
    assert repo.get_rule_stats()["old-rule"].direct_use_count == 2
    save(repo)
    assert store.SqliteCaseRepository(repo.directory).get_rule_stats()["old-rule"].rule_id == "old-rule"
