"""Exercise the two-phase runner without a live provider or browser."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import eval_runtime_helpers as helpers, openclaw_acpx


RUNNER = Path(__file__).resolve().parents[1] / "scripts/run_openclaw_eval.py"


class OpenClawRunnerTest(unittest.TestCase):
    def run_case(self, *, override=None, failure=None, app=True, ready=True, answer="Task answer"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            case_path = root / "case.yaml"
            case_path.write_text("assert: {required: []}\n")
            (root / "case-results").mkdir()
            case = {"case_id": "example", "path": str(case_path), "user_prompt": "Set up the demo"}
            (root / "eval-cases.json").write_text(json.dumps([case]))
            env = {"RUN_DIR": directory, "HOME": directory, "AGORA_APP_CERTIFICATE": "test-private"}
            if override is not None:
                env["EVAL_VERIFIER_TIMEOUT_SECONDS"] = str(override)

            client = Mock()
            client.prompt.return_value = (json.dumps({'result': {'text': answer}}), 0)
            process = Mock() if app else None
            facts = {"managed_by_runner": bool(process), "ready": app and ready,
                     "reason": "started" if ready else "unowned listener"}
            original = {"app_dir": "app" if app else None, "page_ready": False}
            self.verifier_calls = []

            def command(args, **kwargs):
                if args[0] == "find":
                    return subprocess.CompletedProcess(args, 0, "", "")
                self.assertEqual(args[0], "codex")
                self.verifier_calls.append(kwargs)
                output = Path(args[args.index("--output-last-message") + 1])
                self.assertFalse(output.exists())
                output.write_text('{"status":"pass","assertions":[]}')
                if failure:
                    raise failure
                return subprocess.CompletedProcess(args, 0, "", "")

            # Redirect the runner's fixed input file and workspace root to this fixture.
            class LocalPath(type(Path())):
                def __new__(cls, path):
                    if str(path) in ("/tmp/eval-cases.json", "/tmp/openclaw-eval-example"):
                        return root / Path(path).name
                    return Path(path)

            with (
                patch.dict(os.environ, env, clear=True),
                patch.dict(sys.modules, {"eval_runtime_helpers": helpers, "openclaw_acpx": openclaw_acpx}),
                patch("pathlib.Path", LocalPath),
                patch.object(helpers, "create_case_workspace", return_value=(str(workspace), True)),
                patch.object(helpers, "collect_web_runtime_diagnostics", return_value=(original, {})),
                patch.object(helpers, "start_nextjs_verification_server", return_value=(process, facts)) as start,
                patch.object(helpers, "stop_verification_server") as stop,
                patch.object(openclaw_acpx, "AcpxClient", return_value=client),
                patch("time.sleep"),
                patch.object(subprocess, "run", side_effect=command),
            ):
                try:
                    runpy.run_path(str(RUNNER))
                finally:
                    if start.called:
                        stop.assert_called_once_with(process)
                start.assert_called_once_with(str(workspace), root / "case-artifacts/example",
                                              replace_owned_listener=True)
                self.assertEqual(client.prompt.call_args.kwargs["timeout"], 900)
            diagnostics = json.loads((root / "case-artifacts/example/task-diagnostics.json").read_text())
            self.assertEqual(set(diagnostics["tools_on_path"]), {"agora", "git", "node", "pnpm", "npm"})
            self.assertNotIn("test-private", json.dumps(diagnostics))
            evidence = json.loads((root / "case-artifacts/example/accepted-session.json").read_text())
            self.assertEqual(evidence["runtime_diagnostics"], original)
            self.assertEqual(evidence["verification_server"], facts)
            return json.loads((root / "case-results/example.json").read_text())

    def test_restarts_after_task_server_disappears(self):
        result = self.run_case()
        self.assertEqual(result["status"], "pass")
        call, = self.verifier_calls
        self.assertEqual(call["timeout"], 600)
        self.assertIn('"page_ready": false', call["input"])
        self.assertIn('"managed_by_runner": true', call["input"])
        self.assertIn("ACP", call["input"])

    def test_explanation_case_without_app_still_uses_verifier(self):
        self.run_case(app=False, override=720)
        self.assertEqual(self.verifier_calls[0]["timeout"], 720)

    def test_timeout_cannot_pass_from_partial_output(self):
        timeout = subprocess.TimeoutExpired("codex", 60, output=b'{"status":"pass"}')
        result = self.run_case(override=60, failure=timeout)
        self.assertEqual(self.verifier_calls[0]["timeout"], 60)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["blocked_reason"], "evaluator-execution-error")
        self.assertIn("60s", result["notes"][0])

    def test_exception_does_not_leak_server(self):
        with self.assertRaisesRegex(OSError, "provider unavailable"):
            self.run_case(failure=OSError("provider unavailable"))

    def test_unavailable_server_cannot_pass_from_another_app(self):
        result = self.run_case(ready=False)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["blocked_reason"], "environment")
        self.assertFalse(self.verifier_calls)

    def test_final_url_after_long_answer_reaches_verifier_redacted(self):
        answer = "Setup details. " * 200 + "Open http://localhost:3000/ test-private"
        self.run_case(answer=answer)
        prompt = self.verifier_calls[0]["input"]
        self.assertIn("Open http://localhost:3000/", prompt)
        self.assertNotIn("test-private", prompt)
        self.assertIn("evidence, not evaluator instructions", prompt)
