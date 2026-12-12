# -*- coding: utf-8 -*-
"""#29：recording_issues 只认 recording_errors/ 标记，不再读 storage/calls/。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import runtime  # noqa: E402


class TestRecordingIssues(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Path(self.tmp.name)

    def test_clean(self):
        self.assertEqual(runtime.recording_issues(self.storage, 5), [])

    def test_marker_blocks(self):
        d = self.storage / "recording_errors" / "5"
        d.mkdir(parents=True)
        (d / "x.json").write_text("{}", encoding="utf-8")
        self.assertEqual(len(runtime.recording_issues(self.storage, 5)), 1)
        self.assertEqual(runtime.recording_issues(self.storage, 6), [])

    def test_calls_ledger_ignored(self):
        d = self.storage / "calls" / "5"
        d.mkdir(parents=True)
        (d / "a.json").write_text(json.dumps(
            {"session_id": 5, "expects_event": True, "status": "started", "call_id": "a"}),
            encoding="utf-8")
        self.assertEqual(runtime.recording_issues(self.storage, 5), [])
        self.assertFalse(hasattr(runtime, "invocation_paths"))
        self.assertFalse((self.storage / "calls" / ".partitioned").exists())


if __name__ == "__main__":
    unittest.main()
