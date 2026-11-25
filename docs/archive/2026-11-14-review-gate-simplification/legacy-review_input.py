# HISTORICAL ONLY — RETIRED 2026-11-14. Do not import or execute. The current Review input is built directly in docs/review-gate/review_gate.py.

"""Bounded, role-aware inputs and coverage receipts for Review Gate."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MAX_REVIEW_INPUT_CHARS = 900_000
# The CLI character ceiling is not the model context window. This conservative
# UTF-8-byte proxy leaves room for system instructions, reasoning, and output.
MAX_REVIEW_INPUT_CONTEXT_UNITS = 180_000


class ReviewInputError(ValueError):
    pass


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def text_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _path(value: Any) -> str:
    if (not isinstance(value, str) or not value or "\x00" in value or "\\" in value
            or value.startswith("/") or any(part in ("", ".", "..") for part in value.split("/"))):
        raise ReviewInputError("review plan contains an invalid repository-relative path")
    return value


def _paths(value: Any, label: str) -> list[str]:
    if not isinstance(value, list):
        raise ReviewInputError(f"{label} must be a path list")
    result = [_path(item) for item in value]
    if len(result) != len(set(result)):
        raise ReviewInputError(f"{label} contains duplicate paths")
    return result


def _content_ref(record: dict | None, blobs: dict[str, str]) -> dict | None:
    if record is None:
        return None
    if not isinstance(record, dict):
        raise ReviewInputError("candidate file snapshot is malformed")
    if "text" in record:
        text = record["text"]
        if not isinstance(text, str):
            raise ReviewInputError("candidate text snapshot is malformed")
        sha = text_digest(text)
        blobs.setdefault(sha, text)
        return {"kind": "text", "mode": record.get("mode"), "size": len(text.encode("utf-8")),
                "sha256": sha, "blob": sha}
    if record.get("kind") == "binary":
        return {"kind": "binary", "mode": record.get("mode"),
                "size": record.get("size"), "sha256": record.get("sha256")}
    raise ReviewInputError("candidate snapshot kind is unknown")


def _metadata(record: dict | None) -> dict | None:
    if record is None:
        return None
    if "text" in record:
        text = record["text"]
        return {"kind": "text", "mode": record.get("mode"),
                "size": len(text.encode("utf-8")), "sha256": text_digest(text)}
    return {"kind": "binary", "mode": record.get("mode"),
            "size": record.get("size"), "sha256": record.get("sha256")}


def _file_projection(candidate: dict, path: str, mode: str, blobs: dict[str, str]) -> dict:
    if path in candidate.get("context", {}):
        return {"path": path, "current": _content_ref(candidate["context"][path], blobs)}
    record = candidate.get("files", {}).get(path)
    if not isinstance(record, dict):
        raise ReviewInputError(f"candidate is missing planned file: {path}")
    if mode == "complete":
        return {"path": path, "index": _content_ref(record.get("index"), blobs),
                "worktree": _content_ref(record.get("worktree"), blobs)}
    states = {}
    for state in ("index", "worktree"):
        baseline = record.get("start_" + state)
        current = record.get(state)
        diff = record.get(state + "_diff")
        diff_ref = None
        if isinstance(diff, str) and diff:
            sha = text_digest(diff)
            blobs.setdefault(sha, diff)
            diff_ref = {"sha256": sha, "blob": sha}
        states[state] = {"baseline": _content_ref(baseline, blobs),
                         "diff": diff_ref, "current": _metadata(current)}
    return {"path": path, "states": states}


def _navigation_state(record: dict | None, status: str) -> dict:
    if record is None:
        return {"kind": "missing", "status": status}
    if "text" in record:
        headings = []
        heading_count = 0
        for number, line in enumerate(record["text"].splitlines(), 1):
            if line.startswith("#"):
                heading_count += 1
                if len(headings) < 80:
                    headings.append({"line": number, "text": line[:180]})
        return {"kind": "text", "status": status, "mode": record.get("mode"),
                "size": len(record["text"].encode("utf-8")),
                "sha256": text_digest(record["text"]), "headings": headings,
                "heading_count": heading_count, "headings_truncated": heading_count > len(headings)}
    return {"kind": "binary", "status": status, "mode": record.get("mode"),
            "size": record.get("size"), "sha256": record.get("sha256")}


def _navigation(candidate: dict, paths: list[str]) -> list[dict]:
    result = []
    for path in paths:
        if path in candidate.get("files", {}):
            file_record = candidate["files"][path]
            index_record = file_record.get("index")
            index_status = "current"
            if index_record is None:
                index_record = file_record.get("start_index")
                index_status = "deleted"
            worktree_record = file_record.get("worktree")
            worktree_status = "current"
            if worktree_record is None:
                worktree_record = file_record.get("start_worktree") or file_record.get("start_index")
                worktree_status = "deleted"
            if worktree_record is None and index_record is not None:
                worktree_record = index_record
                worktree_status = "index-only"
            if worktree_record is None and index_record is None:
                raise ReviewInputError(f"candidate is missing navigation file: {path}")
            item = {"path": path, **_navigation_state(worktree_record, worktree_status),
                    "index_state": _navigation_state(index_record, index_status)}
        else:
            record = candidate.get("context", {}).get(path)
            if record is None:
                raise ReviewInputError(f"candidate is missing navigation file: {path}")
            item = {"path": path, **_navigation_state(record, "context"), "index_state": None}
        result.append(item)
    return result


def validate_plan(candidate: dict) -> dict:
    plan = candidate.get("review_plan")
    if not isinstance(plan, dict) or set(plan) != {
            "version", "roles", "packages", "integration", "external_inputs"} or plan.get("version") != 1:
        raise ReviewInputError("Candidate requires a version-1 review plan")
    purposes = candidate.get("file_purposes")
    if (not isinstance(purposes, dict) or set(purposes) != set(candidate.get("files", {}))
            or any(not isinstance(value, str) or not value.strip() for value in purposes.values())):
        raise ReviewInputError("Candidate file purposes must cover every candidate file")

    roles = plan["roles"]
    if not isinstance(roles, dict) or set(roles) != {"runtime", "rules", "verification", "navigation"}:
        raise ReviewInputError("review plan roles must define runtime, rules, verification, navigation")
    role_paths = {role: _paths(roles[role], "roles." + role) for role in roles}
    role_sets = {role: set(paths) for role, paths in role_paths.items()}
    names = list(role_paths)
    if any(role_sets[a] & role_sets[b] for i, a in enumerate(names) for b in names[i + 1:]):
        raise ReviewInputError("a file may have only one review role")
    file_paths = set(candidate.get("files", {}))
    context_paths = set(candidate.get("context", {}))
    overlap = file_paths & context_paths
    if overlap:
        raise ReviewInputError(
            "Candidate files and context must have disjoint snapshot ownership: " + ", ".join(sorted(overlap))
        )
    available = file_paths | context_paths
    assigned = set().union(*role_sets.values())
    if assigned != available:
        raise ReviewInputError(
            "review roles must cover every Candidate/context file exactly once; "
            f"unassigned={sorted(available - assigned)}, unknown={sorted(assigned - available)}"
        )

    packages = plan["packages"]
    if not isinstance(packages, list):
        raise ReviewInputError("packages must be a list")
    if (role_sets["runtime"] or role_sets["rules"] or role_sets["verification"]) and not packages:
        raise ReviewInputError("runtime, rules, and verification material requires review packages")
    package_ids, runtime_covered, rules_covered, verification_covered = set(), [], set(), set()
    normalized_packages = []
    for package in packages:
        base_keys = {"id", "runtime", "rules", "verification"}
        if not isinstance(package, dict) or set(package) not in (base_keys, base_keys | {"dependencies"}):
            raise ReviewInputError("each package must define id, runtime, rules, verification, and optional dependencies")
        package_id = package["id"]
        if not isinstance(package_id, str) or not package_id.strip() or package_id in package_ids:
            raise ReviewInputError("package ids must be unique and non-empty")
        package_ids.add(package_id)
        runtime = _paths(package["runtime"], package_id + ".runtime")
        rules = _paths(package["rules"], package_id + ".rules")
        verification = _paths(package["verification"], package_id + ".verification")
        dependencies = _paths(package.get("dependencies", []), package_id + ".dependencies")
        if not (runtime or rules or verification or dependencies):
            raise ReviewInputError(f"package {package_id} is empty")
        if not set(runtime).issubset(role_sets["runtime"]):
            raise ReviewInputError(f"package {package_id} contains a non-runtime file")
        if not set(rules).issubset(role_sets["rules"]):
            raise ReviewInputError(f"package {package_id} contains an undeclared rule")
        if not set(verification).issubset(role_sets["verification"]):
            raise ReviewInputError(f"package {package_id} contains undeclared verification material")
        if not set(dependencies).issubset(role_sets["runtime"] | role_sets["rules"]):
            raise ReviewInputError(f"package {package_id} dependency must be a declared runtime or rule file")
        if set(dependencies) & (set(runtime) | set(rules) | set(verification)):
            raise ReviewInputError(f"package {package_id} dependency duplicates an assigned file")
        runtime_covered.extend(runtime)
        rules_covered.update(rules)
        verification_covered.update(verification)
        normalized_packages.append({"id": package_id, "runtime": runtime,
                                    "rules": rules, "verification": verification,
                                    "dependencies": dependencies})
    if len(runtime_covered) != len(set(runtime_covered)) or set(runtime_covered) != role_sets["runtime"]:
        raise ReviewInputError("runtime packages must cover every runtime file exactly once")
    if rules_covered != role_sets["rules"]:
        raise ReviewInputError("every rules file must be assigned to at least one package")
    if verification_covered != role_sets["verification"]:
        raise ReviewInputError("every verification file must be assigned to at least one package")

    external = plan["external_inputs"]
    if not isinstance(external, list):
        raise ReviewInputError("external_inputs must be a list")
    external_ids, normalized_external = set(), []
    for item in external:
        allowed = {"id", "path", "sha256", "kind", "notes", "content"}
        if not isinstance(item, dict) or set(item) - allowed or not {"id", "path", "sha256", "kind", "notes"}.issubset(item):
            raise ReviewInputError("external input requires id, path, sha256, kind, and notes")
        if (not isinstance(item["id"], str) or not item["id"].strip() or item["id"] in external_ids
                or not isinstance(item["path"], str) or not item["path"].strip()
                or not isinstance(item["kind"], str) or not item["kind"].strip()
                or not isinstance(item["notes"], str) or not item["notes"].strip()
                or not isinstance(item["sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])):
            raise ReviewInputError("invalid external input declaration")
        if item["kind"] == "absent":
            if "content" in item or item["sha256"] != hashlib.sha256(b"<absent>").hexdigest():
                raise ReviewInputError("absent external input must use the canonical absence fingerprint")
        elif "content" in item:
            if not isinstance(item["content"], str) or text_digest(item["content"]) != item["sha256"]:
                raise ReviewInputError("external text content does not match its fingerprint")
        external_ids.add(item["id"])
        normalized_external.append(dict(item))

    integration = plan["integration"]
    if not isinstance(integration, dict) or set(integration) != {"files", "dependencies", "scope_statement"}:
        raise ReviewInputError("integration review must define files, dependencies, and scope_statement")
    integration_files = _paths(integration["files"], "integration.files")
    if not set(integration_files).issubset(role_sets["runtime"] | role_sets["rules"]):
        raise ReviewInputError("integration files must be runtime or rules material")
    integration_file_set = set(integration_files)
    runtime_packages = [package for package in normalized_packages if package["runtime"]]
    if runtime_packages and not integration_file_set:
        raise ReviewInputError("runtime packages require explicit integration boundary files")
    for package in runtime_packages:
        if not integration_file_set.intersection(package["runtime"]):
            raise ReviewInputError(f"integration review must include a runtime boundary file from package {package['id']}")
    scope_statement = integration["scope_statement"]
    if not isinstance(scope_statement, str) or not scope_statement.strip():
        raise ReviewInputError("integration scope_statement must explain the runtime boundary")

    dependencies = integration["dependencies"]
    if not isinstance(dependencies, list):
        raise ReviewInputError("integration dependencies must be a list")
    dependency_ids, normalized_dependencies = set(), []
    for edge in dependencies:
        if not isinstance(edge, dict) or set(edge) != {"id", "from", "to", "kind", "contract"}:
            raise ReviewInputError("dependency edges require id, from, to, kind, and contract")
        internal_targets = role_sets["runtime"] | role_sets["rules"]
        if (not isinstance(edge["id"], str) or not edge["id"].strip() or edge["id"] in dependency_ids
                or not isinstance(edge["from"], str) or not isinstance(edge["to"], str)
                or edge["from"] not in integration_file_set
                or (edge["to"] in available and edge["to"] not in internal_targets)
                or (edge["to"] in internal_targets and edge["to"] not in integration_file_set)
                or (edge["to"] not in internal_targets and edge["to"] not in external_ids)
                or not isinstance(edge["kind"], str) or not edge["kind"].strip()
                or not isinstance(edge["contract"], str) or not edge["contract"].strip()):
            raise ReviewInputError("invalid dependency edge or missing integration boundary endpoint")
        dependency_ids.add(edge["id"])
        normalized_dependencies.append(dict(edge))

    if candidate.get("runtime_manifest") and not scope_statement.strip():
        raise ReviewInputError("complete runtime review requires a dependency scope statement")
    return {
        "version": 1,
        "roles": role_paths,
        "packages": normalized_packages,
        "integration": {"files": integration_files, "dependencies": normalized_dependencies,
                        "scope_statement": scope_statement},
        "external_inputs": normalized_external,
    }


def build_package_inputs(candidate: dict) -> list[dict]:
    plan = validate_plan(candidate)
    mode = "complete" if candidate.get("runtime_manifest") else "incremental"
    result = []
    for package in plan["packages"]:
        blobs: dict[str, str] = {}
        expected_files = (package["runtime"] + package["rules"] + package["verification"] +
                          package["dependencies"])
        payload = {
            "stage": "module_review",
            "candidate": candidate["id"],
            "activity": candidate["activity"],
            "requirements": candidate["requirements"],
            "mode": mode,
            "package_id": package["id"],
            "file_purposes": {p: candidate["file_purposes"][p] for p in expected_files
                              if p in candidate["file_purposes"]},
            "runtime_files": {p: _file_projection(candidate, p, mode, blobs) for p in package["runtime"]},
            "rules": {p: _file_projection(candidate, p, mode, blobs) for p in package["rules"]},
            "verification": {p: _file_projection(candidate, p, mode, blobs) for p in package["verification"]},
            "supporting_files": {p: _file_projection(candidate, p, mode, blobs) for p in package["dependencies"]},
            "navigation": _navigation(candidate, plan["roles"]["navigation"]),
            "dependencies": [edge for edge in plan["integration"]["dependencies"]
                            if edge["from"] in expected_files or edge["to"] in expected_files],
            "external_inputs": plan["external_inputs"],
            "expected_review_files": expected_files,
            "content_blobs": blobs,
        }
        result.append({"id": package["id"], "reviewed_files": expected_files,
                       "input": payload, "input_sha256": digest(payload)})
    return result


def build_integration_input(candidate: dict, package_results: list[dict], outside_material: dict | None = None) -> dict:
    # The classifier may be skipped on first run or fail closed on budget limits.
    # The integration reviewer therefore receives the exact current outside-scope
    # evidence; the receipt hash binds it, and an oversized input blocks without truncation.
    plan = validate_plan(candidate)
    outside_material = {} if outside_material is None else outside_material
    declared_scope = candidate.get("outside_scope", {})
    if (not isinstance(outside_material, dict) or not isinstance(declared_scope, dict)
            or set(outside_material) != set(declared_scope)):
        raise ReviewInputError("integration review requires current evidence for every outside_scope declaration")
    mode = "complete" if candidate.get("runtime_manifest") else "incremental"
    blobs: dict[str, str] = {}
    integration = plan["integration"]
    return {
        "stage": "integration_review",
        "candidate": candidate["id"],
        "activity": candidate["activity"],
        "requirements": candidate["requirements"],
        "mode": mode,
        "file_purposes": candidate["file_purposes"],
        "integration_files": {p: _file_projection(candidate, p, mode, blobs) for p in integration["files"]},
        "navigation": _navigation(candidate, plan["roles"]["navigation"]),
        "scope_statement": integration["scope_statement"],
        "dependencies": integration["dependencies"],
        "external_inputs": plan["external_inputs"],
        "outside_scope": candidate.get("outside_scope", {}),
        "outside_material": outside_material or {},
        "package_results": [
            {"package_id": item["package_id"], "input_sha256": item["input_sha256"],
             "reviewed_files": item["reviewed_files"], "summary": item["summary"],
             "scope_complete": item["scope_complete"], "findings": item["findings"]}
            for item in package_results
        ],
        "content_blobs": blobs,
    }


def build_classifier_input(candidate: dict, policy: dict, outside_material: dict) -> dict:
    plan = validate_plan(candidate)
    changed = {}
    blobs: dict[str, str] = {}
    for path, record in candidate["files"].items():
        diffs = {}
        for key in ("index_diff", "worktree_diff"):
            value = record.get(key, "")
            if value:
                sha = text_digest(value)
                blobs.setdefault(sha, value)
                diffs[key] = {"sha256": sha, "blob": sha}
            else:
                diffs[key] = None
        changed[path] = {"role": next(role for role, paths in plan["roles"].items() if path in paths),
                         "purpose": candidate["file_purposes"][path], "diffs": diffs,
                         "current_index": _metadata(record.get("index")),
                         "current_worktree": _metadata(record.get("worktree"))}
    rules_context = {}
    for path in plan["roles"]["rules"]:
        if path in candidate["context"]:
            rules_context[path] = _content_ref(candidate["context"][path], blobs)
        elif path in candidate["files"]:
            rules_context[path] = _file_projection(candidate, path, "incremental", blobs)
    return {
        "stage": "risk_classification",
        "candidate": candidate["id"],
        "activity": candidate["activity"],
        "requirements": candidate["requirements"],
        "runtime_manifest": candidate["runtime_manifest"],
        "changed_files": changed,
        "rules_context": rules_context,
        "review_plan": {
            "roles": plan["roles"],
            "packages": plan["packages"],
            "integration": plan["integration"],
            "external_inputs": plan["external_inputs"],
        },
        "policy": policy,
        "outside_material": outside_material,
        "content_blobs": blobs,
    }


def estimate_context_units(prompt: str) -> int:
    # Conservative proxy, not an exact reproduction of the model tokenizer.
    # One estimated unit per two UTF-8 bytes leaves headroom for CJK and code.
    return (len(prompt.encode("utf-8")) + 1) // 2


def budget_stats(prompt: str) -> dict:
    input_bytes = len(prompt.encode("utf-8"))
    return {
        "input_chars": len(prompt),
        "input_bytes": input_bytes,
        "estimated_context_units": estimate_context_units(prompt),
        "context_estimate": "ceil(utf8_bytes/2)",
        "max_input_chars": MAX_REVIEW_INPUT_CHARS,
        "max_context_units": MAX_REVIEW_INPUT_CONTEXT_UNITS,
    }


def check_budget(prompt: str) -> dict:
    stats = budget_stats(prompt)
    if stats["input_chars"] > MAX_REVIEW_INPUT_CHARS:
        raise ReviewInputError(
            f"Reviewer input is {stats['input_chars']} characters; safe limit is "
            f"{MAX_REVIEW_INPUT_CHARS}. Split the dependency package; no content was truncated."
        )
    if stats["estimated_context_units"] > MAX_REVIEW_INPUT_CONTEXT_UNITS:
        raise ReviewInputError(
            f"Reviewer input is estimated at {stats['estimated_context_units']} context units; safe budget is "
            f"{MAX_REVIEW_INPUT_CONTEXT_UNITS} using {stats['context_estimate']}. "
            "Split the dependency package; no content was truncated."
        )
    return stats


def validate_receipt(candidate: dict, receipt: dict, outside_material: dict | None = None) -> None:
    plan = validate_plan(candidate)
    expected = build_package_inputs(candidate)
    packages = receipt.get("packages")
    if (not isinstance(packages, list) or len(packages) != len(expected)
            or any(not isinstance(item, dict) for item in packages)):
        raise ReviewInputError("review receipt is missing one or more required packages")
    package_ids = [item.get("package_id") for item in packages]
    if (any(not isinstance(package_id, str) for package_id in package_ids)
            or len(package_ids) != len(set(package_ids))
            or set(package_ids) != {item["id"] for item in expected}):
        raise ReviewInputError("review receipt package set does not match the Candidate plan")
    by_id = dict(zip(package_ids, packages))
    for package in expected:
        result = by_id[package["id"]]
        if result.get("input_sha256") != package["input_sha256"]:
            raise ReviewInputError(f"package receipt is stale: {package['id']}")
        reviewed_files = result.get("reviewed_files")
        scope_complete = result.get("scope_complete")
        if (type(scope_complete) is not bool or not isinstance(reviewed_files, list)
                or any(not isinstance(path, str) for path in reviewed_files)
                or len(reviewed_files) != len(set(reviewed_files))
                or not set(reviewed_files).issubset(package["reviewed_files"])
                or (scope_complete and reviewed_files != package["reviewed_files"])):
            raise ReviewInputError(f"package coverage/scope record is invalid: {package['id']}")
        if not isinstance(result.get("summary"), str) or not result["summary"].strip():
            raise ReviewInputError(f"package summary is missing: {package['id']}")
        if not isinstance(result.get("findings"), list):
            raise ReviewInputError(f"package findings are missing: {package['id']}")

    integration = receipt.get("integration")
    if not isinstance(integration, dict):
        raise ReviewInputError("cross-module integration receipt is missing")
    integration_payload = build_integration_input(candidate, packages, outside_material)
    if integration.get("input_sha256") != digest(integration_payload):
        raise ReviewInputError("integration receipt is stale")
    expected_edges = [edge["id"] for edge in plan["integration"]["dependencies"]]
    reviewed_edges = integration.get("reviewed_edges")
    integration_scope_complete = integration.get("scope_complete")
    if (type(integration_scope_complete) is not bool or not isinstance(reviewed_edges, list)
            or any(not isinstance(edge_id, str) for edge_id in reviewed_edges)
            or len(reviewed_edges) != len(set(reviewed_edges))
            or not set(reviewed_edges).issubset(expected_edges)
            or (integration_scope_complete and reviewed_edges != expected_edges)):
        raise ReviewInputError("integration edge coverage/scope record is invalid")
    if not isinstance(integration.get("summary"), str) or not integration["summary"].strip():
        raise ReviewInputError("integration review summary is missing")
    if not isinstance(integration.get("findings"), list):
        raise ReviewInputError("integration review findings are missing")

    aggregate = [finding for item in packages for finding in by_id[item["package_id"]]["findings"]]
    aggregate.extend(integration["findings"])
    if receipt.get("findings") != aggregate:
        raise ReviewInputError("aggregate findings do not match package and integration receipts")
