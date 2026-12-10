import os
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
        self.assertIn('Complete trace.', excerpt)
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
