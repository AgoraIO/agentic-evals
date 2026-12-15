import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.eval_runtime_helpers import (
    evaluator_timeout_seconds, evaluator_timeout_diagnostics,
    verifier_trace_excerpt, classify_evaluator_failure,
)


class VerifierEvidenceTest(unittest.TestCase):
    def test_complete_trace_is_numbered_and_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trace.jsonl'
            path.write_text('read web.md\nAGORA_APP_CERTIFICATE=private-value\n')
            excerpt = verifier_trace_excerpt(path)
        self.assertIn('1: read web.md', excerpt)
        self.assertIn('no events omitted', excerpt)
        self.assertNotIn('private-value', excerpt)

    def test_partial_event_is_excluded_and_absence_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trace.jsonl'
            path.write_text('complete\nincomplete event')
            excerpt = verifier_trace_excerpt(path, limit=15)
        self.assertIn('1: complete', excerpt)
        self.assertNotIn('incomp', excerpt)
        self.assertIn('do not infer absence', excerpt)

    def test_missing_trace_requires_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIn('blocked', verifier_trace_excerpt(Path(directory) / 'absent'))

    def test_timeout_configuration_has_bounds(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(evaluator_timeout_seconds(), 600)
        for value in ('60', '900'):
            with patch.dict(os.environ, {'EVAL_VERIFIER_TIMEOUT_SECONDS': value}):
                self.assertEqual(evaluator_timeout_seconds(), int(value))
        for value in ('0', '901', 'invalid'):
            with patch.dict(os.environ, {'EVAL_VERIFIER_TIMEOUT_SECONDS': value}):
                with self.assertRaises(ValueError):
                    evaluator_timeout_seconds()

    def test_partial_timeout_output_is_diagnostic_not_a_judgment(self):
        error = subprocess.TimeoutExpired('eval', 600,
            output=b'AGORA_APP_CERTIFICATE=private-value', stderr=b'progress')
        diagnostic = evaluator_timeout_diagnostics(error, 600)
        self.assertNotIn('private-value', diagnostic)
        self.assertIn('progress', diagnostic)
        self.assertIn('TIMEOUT after 600s', diagnostic)
        reason, _ = classify_evaluator_failure(-1, '')
        self.assertIsNotNone(reason)

    def test_large_reference_output_does_not_hide_completion_or_later_actions(self):
        events = [
            {"type": "item.started", "item": {"id": "read", "command": "cat web.md"}},
            {"type": "item.completed", "item": {"id": "read", "type": "command_execution",
                "command": "cat web.md", "exit_code": 0, "status": "completed",
                "aggregated_output": "reference text " * 5000}},
            {"type": "item.completed", "item": {"id": "later", "type": "command_execution",
                "command": "npm install", "exit_code": 1, "status": "failed"}},
            {"type": "turn.completed"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trace.jsonl'
            path.write_text("\n".join(json.dumps(event) for event in events))
            excerpt = verifier_trace_excerpt(path)
        self.assertIn('"exit_code":0', excerpt)
        self.assertIn('"command":"npm install"', excerpt)
        self.assertIn('"exit_code":1', excerpt)
        self.assertIn('turn.completed', excerpt)
        self.assertIn('no events omitted', excerpt)
        self.assertIn('output shortened', excerpt)
        self.assertLess(len(excerpt), 24000)
