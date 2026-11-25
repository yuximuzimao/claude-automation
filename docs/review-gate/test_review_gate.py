import json
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import review_gate as gate


class ReviewGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "AGENTS.md").write_text("workspace rules\n", encoding="utf-8")
        (self.root / "CLAUDE.md").write_text("workspace policy\n", encoding="utf-8")
        (self.root / "project").mkdir()
        (self.root / "project" / "main.py").write_text("def run():\n    return True\n", encoding="utf-8")

        self.codex = self.root / "codex"
        self.codex.write_bytes(b"test codex cli")
        self.codex.chmod(0o755)
        self.original_codex = gate.CODEX_EXECUTABLE
        gate.CODEX_EXECUTABLE = self.codex

    def tearDown(self):
        gate.CODEX_EXECUTABLE = self.original_codex
        self.temp.cleanup()

    def request(self, files=None, mode="change"):
        return {
            "version": 1,
            "mode": mode,
            "goal": "Review the current automation behavior and its reachable dependencies.",
            "files": files or ["project/main.py"],
        }

    def expected_paths(self, files=None):
        return list(dict.fromkeys(("AGENTS.md", "CLAUDE.md", *(files or ["project/main.py"]))))

    def response(self, findings=None, gaps=None, files=None):
        paths = self.expected_paths(files)
        return {
            "summary": "Reviewed the selected execution scope.",
            "reviewed_files": paths,
            "scope_gaps": gaps or [],
            "findings": findings or [],
        }

    def fake_reviewer(self, response=None):
        return (
            response or self.response(),
            {"path": str(self.codex), "sha256": gate._digest_file(self.codex)},
        )

    def create_report(self, response=None):
        with mock.patch.object(gate, "_run_reviewer", return_value=self.fake_reviewer(response)):
            return gate.create_report(self.root, self.request())

    def test_request_automatically_includes_workspace_rules(self):
        normalized = gate._validate_request(self.root, self.request())
        self.assertEqual(normalized["files"], ["AGENTS.md", "CLAUDE.md", "project/main.py"])

    def test_duplicate_files_are_rejected(self):
        request = self.request(["project/main.py", "project/main.py"])
        with self.assertRaisesRegex(gate.ReviewError, "重复"):
            gate._validate_request(self.root, request)

    def test_path_traversal_and_symlinks_are_rejected(self):
        with self.assertRaises(gate.ReviewError):
            gate._safe_file(self.root, "../outside.txt")
        link = self.root / "project" / "linked.py"
        link.symlink_to(self.root / "project" / "main.py")
        with self.assertRaisesRegex(gate.ReviewError, "符号链接"):
            gate._safe_file(self.root, "project/linked.py")

    def test_binary_asset_is_fingerprinted_without_being_sent_as_text(self):
        asset = self.root / "project" / "template.png"
        asset.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        metadata, payload = gate._capture_files(self.root, ["project/template.png"])
        self.assertEqual(metadata[0]["kind"], "binary")
        self.assertEqual(metadata[0]["sha256"], gate._digest_file(asset))
        self.assertNotIn("content", payload[0])

    def test_large_binary_is_hashed_without_loading_its_body(self):
        asset = self.root / "project" / "large.png"
        asset.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * (gate.MAX_INPUT_BYTES + 10))
        metadata, payload = gate._capture_files(self.root, ["project/large.png"])
        self.assertEqual(metadata[0]["kind"], "binary")
        self.assertEqual(metadata[0]["size_bytes"], asset.stat().st_size)
        self.assertNotIn("content", payload[0])

    def test_large_text_is_refused_instead_of_truncated(self):
        source = self.root / "project" / "large.py"
        source.write_text("x" * (gate.MAX_INPUT_BYTES + 1), encoding="utf-8")
        with self.assertRaisesRegex(gate.ReviewError, "超过"):
            gate._capture_files(self.root, ["project/large.py"])

    def test_large_utf8_text_with_split_multibyte_prefix_is_not_misclassified(self):
        source = self.root / "project" / "large-utf8.py"
        source.write_bytes(("中" * 200000).encode("utf-8"))
        with self.assertRaisesRegex(gate.ReviewError, "文本文件超过"):
            gate._capture_files(self.root, ["project/large-utf8.py"])

    def test_reviewer_must_confirm_all_input_files(self):
        response = self.response()
        response["reviewed_files"] = ["project/main.py"]
        with self.assertRaisesRegex(gate.ReviewError, "全部输入文件"):
            gate._validate_response(response, self.expected_paths())

    def test_important_finding_is_reported_not_used_as_a_gate(self):
        finding = {
            "severity": "important",
            "file": "project/main.py",
            "line": 2,
            "trigger": "The worker is called twice after a partial timeout.",
            "impact": "The same operation can be repeated.",
            "evidence": "The current function has no duplicate-operation guard.",
            "recommendation": "Verify whether the caller can re-enter before changing behavior.",
        }
        report = self.create_report(self.response(findings=[finding]))
        self.assertEqual(report["review"]["findings"], [finding])
        self.assertEqual(report["review"]["scope_gaps"], [])

    def test_scope_gap_is_reported_without_blocking_report_creation(self):
        report = self.create_report(self.response(gaps=["The caller that schedules run() was not included."]))
        self.assertEqual(len(report["review"]["scope_gaps"]), 1)
        self.assertEqual(report["review"]["findings"], [])

    def test_file_mutation_during_review_prevents_report_creation(self):
        def mutate_during_review(_prompt):
            (self.root / "project" / "main.py").write_text("def run():\n    return False\n", encoding="utf-8")
            return self.fake_reviewer()

        with mock.patch.object(gate, "_run_reviewer", side_effect=mutate_during_review):
            with self.assertRaisesRegex(gate.ReviewError, "审查期间文件发生变化"):
                gate.create_report(self.root, self.request())

    def test_report_is_current_then_becomes_stale_after_file_change(self):
        report = self.create_report()
        report_path = gate.write_report(self.root, "_sandbox/review-gate/report.json", report)
        current = gate.check_report(self.root, report_path)
        self.assertEqual(current["state"], "current")

        (self.root / "project" / "main.py").write_text("def run():\n    return False\n", encoding="utf-8")
        stale = gate.check_report(self.root, report_path)
        self.assertEqual(stale["state"], "stale")
        self.assertIn("project/main.py", stale["stale_items"])

    def test_report_becomes_stale_when_file_mode_changes(self):
        report = self.create_report()
        report_path = gate.write_report(self.root, "_sandbox/review-gate/report.json", report)
        source = self.root / "project" / "main.py"
        source.chmod(stat.S_IMODE(source.stat().st_mode) ^ stat.S_IXUSR)
        stale = gate.check_report(self.root, report_path)
        self.assertEqual(stale["state"], "stale")
        self.assertIn("project/main.py", stale["stale_items"])

    def test_report_becomes_stale_when_reviewer_cli_changes(self):
        report = self.create_report()
        report_path = gate.write_report(self.root, "_sandbox/review-gate/report.json", report)
        self.codex.write_bytes(b"updated codex cli")
        stale = gate.check_report(self.root, report_path)
        self.assertEqual(stale["state"], "stale")
        self.assertIn("Codex CLI", stale["stale_items"])

    def test_tampered_report_is_rejected(self):
        report = self.create_report()
        report_path = gate.write_report(self.root, "_sandbox/review-gate/report.json", report)
        report["review"]["summary"] = "changed"
        report_path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(gate.ReviewError, "指纹不匹配"):
            gate.check_report(self.root, report_path)

    def test_reviewer_cli_is_launched_with_read_only_isolation(self):
        response = self.response()
        captured = {}

        def fake_subprocess(argv, **kwargs):
            captured["argv"] = argv
            output = Path(argv[argv.index("-o") + 1])
            output.write_text(json.dumps(response), encoding="utf-8")
            return SimpleNamespace(returncode=0, stderr="")

        with mock.patch.object(gate.subprocess, "run", side_effect=fake_subprocess):
            result, reviewer = gate._run_reviewer("review prompt")
        self.assertEqual(result, response)
        self.assertEqual(reviewer["path"], str(self.codex))
        argv = captured["argv"]
        self.assertIn("--sandbox", argv)
        self.assertIn("read-only", argv)
        self.assertIn("--ignore-user-config", argv)
        self.assertIn("--ignore-rules", argv)
        self.assertIn("--ephemeral", argv)
        self.assertIn("shell_tool", argv)
        self.assertIn("multi_agent", argv)

    def test_reviewer_timeout_is_reported_as_incomplete_not_business_block(self):
        with mock.patch.object(
            gate.subprocess, "run",
            side_effect=subprocess.TimeoutExpired(cmd="codex", timeout=gate.REVIEW_TIMEOUT_SECONDS),
        ):
            with self.assertRaisesRegex(gate.ReviewError, "可以继续有监督测试"):
                gate._run_reviewer("review prompt")

    def test_report_output_never_overwrites_existing_file(self):
        report = self.create_report()
        target = self.root / "_sandbox" / "report.json"
        target.parent.mkdir()
        target.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(gate.ReviewError, "不覆盖"):
            gate.write_report(self.root, "_sandbox/report.json", report)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
