"""构造隔离验收数据。第一组始终逐字段保留源库，扩容组只用于负载测量。"""
import json

from .order_identity import signature_key


def _prefix_fields(record, keys, prefix):
    for key in keys:
        if record.get(key):
            record[key] = prefix + record[key]


def _decision(raw, prefix):
    if raw:
        _prefix_fields(raw, ("recommendationId",), prefix)
        if raw.get("recommendationCaseIds"):
            raw["recommendationCaseIds"] = [prefix + key for key in raw["recommendationCaseIds"]]


def trial_chunks(path, scale):
    for group in range(scale):
        with path.open("rb") as handle:
            chunk = json.load(handle)
        if group:
            prefix = f"load-{group}-"
            for case in chunk["cases"]:
                _prefix_fields(case, ("caseId", "previousCaseId"), prefix)
                src = case["sourceSnapshot"]
                _prefix_fields(src, ("snapshotId", "systemOrderId"), prefix)
                src["platformOrderNumbers"] = [prefix + x for x in src.get("platformOrderNumbers", [])]
                for prod in src["products"]:
                    _prefix_fields(prod, ("platformOrderNumber",), prefix)
                _prefix_fields(case["packagePlan"], ("snapshotId",), prefix)
                _decision(case.get("decision"), prefix)
            for a in chunk.get("orderAssignments", []):
                _prefix_fields(a, ("assignmentId", "caseId", "previousAssignmentId", "ruleId"), prefix)
                groups = json.loads(a["sameOrderSignature"])
                a["sameOrderSignature"] = signature_key([(prefix + key, items) for key, items in groups])
                _decision(a.get("decision"), prefix)
            stats = chunk.get("ruleStats", {})
            for value in stats.values():
                _prefix_fields(value, ("ruleId",), prefix)
            chunk["ruleStats"] = {prefix + k: v for k, v in stats.items()}
        yield chunk
