from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.app.capture_review import remind_user


class CaptureReviewReminderTests(unittest.TestCase):
    def test_confirmed_mac_reminder_is_sent_once_per_pending_page(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shared = root / "WorkBuddy/小爪/data/input.txt"
            shared.parent.mkdir(parents=True)
            path = root / "review/one/request.json"
            path.parent.mkdir(parents=True)
            review = {"date": "2026-11-04", "pending": {"page_index": 394}}

            def shortcut(command, **_kwargs):
                self.assertEqual(command, ["shortcuts", "run", "创建提醒"])
                title, date_time = shared.read_text().strip().split("｜")
                due = date_time.replace("-", "").replace(":", "").replace(" ", "T") + "00"
                output = f"BEGIN:VTODO\r\nUID:test-id\r\nSUMMARY:{title}\r\nDUE;TZID=Asia/Shanghai:{due}\r\nEND:VTODO"
                return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

            with patch.object(Path, "home", return_value=root), \
                 patch("src.app.capture_review.subprocess.run", side_effect=shortcut) as send:
                receipt = remind_user(path, review)
                self.assertEqual(receipt["status"], "verified")
                self.assertEqual(receipt["uid"], "test-id")
                self.assertEqual(remind_user(path, review), receipt)
                self.assertEqual(remind_user(root / "review/two/request.json", review), receipt)
                send.assert_called_once()

    def test_ambiguous_previous_send_never_retries_automatically(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = {"status": "sending"}
            (root / "reminder-page-000394.json").write_text(json.dumps(existing))
            with patch("src.app.capture_review.subprocess.run") as send:
                self.assertEqual(remind_user(root / "one/request.json",
                                             {"date": "2026-11-04", "pending": {"page_index": 394}}), existing)
                send.assert_not_called()
