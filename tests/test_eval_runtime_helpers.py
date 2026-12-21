import json
import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.eval_runtime_helpers import (
    browser_verification_unavailable,
    classify_evaluator_failure,
    collect_web_runtime_diagnostics,
    downgrade_browser_infrastructure_failure,
    extract_codex_task_runtime_evidence,
    extract_openclaw_command_evidence,
    find_judgment_json,
    redact_sensitive_text,
    e2e_task_requirements,
    quickstart_env_status,
    snapshot_quickstart_env_files,
    start_nextjs_verification_server,
    summarize_openclaw_task_session,
    task_tool_availability,
    verification_instructions,
)


class EvalRuntimeHelpersTest(unittest.TestCase):
    def test_codex_runtime_evidence_tracks_clone_and_env_file_change(self):
        raw = "\n".join(
            [
                '{"type":"item.completed","item":{"type":"command_execution","command":"git clone https://github.com/AgoraIO-Conversational-AI/agent-quickstart-nextjs.git","status":"completed","exit_code":0}}',
                '{"type":"item.completed","item":{"type":"file_change","changes":[{"path":"/tmp/agent-quickstart-nextjs/.env.local","kind":"add"}],"status":"completed"}}',
            ]
        )

        facts = extract_codex_task_runtime_evidence(raw)

        self.assertTrue(facts["official_quickstart_clone_observed"])
        self.assertTrue(facts["demo_env_file_written"])

    def test_codex_runtime_evidence_accepts_official_cli_quickstart(self):
        raw = '{"type":"item.completed","item":{"type":"command_execution","command":"agora quickstart create agent-quickstart-nextjs --template nextjs --json","status":"completed","exit_code":0}}'

        facts = extract_codex_task_runtime_evidence(raw)

        self.assertTrue(facts["official_quickstart_clone_observed"])

    def test_env_provenance_tracks_shell_writes_without_file_change_events(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            (workspace / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
            before = snapshot_quickstart_env_files(workspace)
            # Exercise the real shell-write pattern from PR 56 with dummy values.
            subprocess.run(
                ["sh", "-c", "printf 'NEXT_PUBLIC_AGORA_APP_ID=test-id\\nNEXT_AGORA_APP_CERTIFICATE=test-cert\\n' > .env.local"],
                cwd=workspace, check=True,
            )
            after = snapshot_quickstart_env_files(workspace)
            facts = extract_codex_task_runtime_evidence("", before, after)
            self.assertTrue(facts["demo_env_file_written"])
            self.assertNotIn("test-cert", json.dumps(after))

    def test_env_provenance_rejects_preexisting_unchanged_or_invalid_files(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            (workspace / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
            env_file = workspace / ".env.local"
            env_file.write_text("NEXT_PUBLIC_AGORA_APP_ID=test-id\nNEXT_AGORA_APP_CERTIFICATE=test-cert\n")
            before = snapshot_quickstart_env_files(workspace)
            raw = json.dumps({"type": "item.completed", "item": {
                "type": "file_change", "status": "completed", "changes": [
                    {"path": str(env_file), "kind": "update"}]}})
            self.assertFalse(extract_codex_task_runtime_evidence(
                raw, before, snapshot_quickstart_env_files(workspace))["demo_env_file_written"])
            for content in [
                "NEXT_PUBLIC_AGORA_APP_ID=test-id\n",
                "NEXT_PUBLIC_AGORA_APP_ID=test-id\nNEXT_AGORA_APP_CERTIFICATE=${AGORA_APP_CERTIFICATE}\n",
            ]:
                env_file.write_text(content)
                self.assertFalse(extract_codex_task_runtime_evidence(
                    raw, before, snapshot_quickstart_env_files(workspace))["demo_env_file_written"])
            env_file.write_text("NEXT_PUBLIC_AGORA_APP_ID=new-id\nNEXT_AGORA_APP_CERTIFICATE=new-cert\n")
            self.assertTrue(extract_codex_task_runtime_evidence(
                "", before, snapshot_quickstart_env_files(workspace))["demo_env_file_written"])

    def test_env_snapshot_accepts_either_file_when_both_exist(self):
        for filename in (".env", ".env.local"):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as directory:
                workspace = Path(directory)
                (workspace / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
                before = snapshot_quickstart_env_files(workspace)
                for name in (".env", ".env.local"):
                    (workspace / name).write_text("NEXT_PUBLIC_DEBUG=true\n")
                (workspace / filename).write_text(
                    "NEXT_PUBLIC_AGORA_APP_ID=test-id\nNEXT_AGORA_APP_CERTIFICATE=test-cert\n")
                after = snapshot_quickstart_env_files(workspace)
                self.assertEqual(set(after), {".env", ".env.local"})
                self.assertTrue(extract_codex_task_runtime_evidence("", before, after)["demo_env_file_written"])

    def test_env_snapshot_excludes_unrelated_env_files(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            (workspace / ".env").write_text(
                "NEXT_PUBLIC_AGORA_APP_ID=test-id\nNEXT_AGORA_APP_CERTIFICATE=test-cert\n")
            self.assertEqual(snapshot_quickstart_env_files(workspace), {})

    def test_env_snapshot_excludes_symlinks_and_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
            outside = root / ".env.local"
            outside.write_text("NEXT_PUBLIC_AGORA_APP_ID=test-id\nNEXT_AGORA_APP_CERTIFICATE=test-cert\n")
            (workspace / ".env.local").symlink_to(outside)
            modules = workspace / "node_modules"
            modules.mkdir()
            (modules / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
            (modules / ".env.local").write_text(outside.read_text())
            self.assertEqual(snapshot_quickstart_env_files(workspace), {})

    def test_convoai_case_requires_full_browser_verification(self):
        case_path = Path(
            "targets/agora/cases/workflow/convoai-e2e-first-success.yaml"
        )
        case_text = case_path.read_text()
        case_data = {
            "verification": [
                "Use agent-browser --session eval-browser.",
                "Activate Start Conversation.",
                "Inspect /api/invite-agent and require a state of `running` or `starting`.",
                "Confirm in the page that the agent joined.",
            ]
        }

        instructions = verification_instructions(case_data)

        for marker in (
            "agent-browser",
            "--session eval-browser",
            "Start Conversation",
            "/api/invite-agent",
            "state of `running` or `starting`",
            "the agent joined",
        ):
            self.assertIn(marker, instructions)
            self.assertIn(marker, case_text)

    def test_quickstart_env_status_accepts_literal_values_without_format_guesses(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env.local"
            env_file.write_text(
                "NEXT_PUBLIC_AGORA_APP_ID=1234567890abcdef1234567890abcdef\n"
                "NEXT_AGORA_APP_CERTIFICATE=abcdef1234567890abcdef1234567890\n"
            )

            status = quickstart_env_status(temp_dir)

        self.assertEqual(
            status,
            {
                "env_file_found": True,
                "required_keys_non_empty": True,
                "contains_known_placeholder": False,
            },
        )

    def test_quickstart_env_status_rejects_explicit_placeholder_or_variable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env.local"
            env_file.write_text(
                "NEXT_PUBLIC_AGORA_APP_ID=your_agora_app_id\n"
                "NEXT_AGORA_APP_CERTIFICATE=${AGORA_APP_CERTIFICATE}\n"
            )

            status = quickstart_env_status(temp_dir)

        self.assertTrue(status["env_file_found"])
        self.assertTrue(status["required_keys_non_empty"])
        self.assertTrue(status["contains_known_placeholder"])

    def test_extract_openclaw_command_evidence_requires_completion(self):
        raw = "\n".join([
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"clone","rawInput":{"command":"git clone https://github.com/AgoraIO-Conversational-AI/agent-quickstart-nextjs.git agent-quickstart-nextjs"}}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call_update","toolCallId":"clone","status":"completed"}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"pending","rawInput":{"command":"pnpm dev"}}}}',
        ])

        self.assertEqual(
            extract_openclaw_command_evidence(raw),
            ["git clone https://github.com/AgoraIO-Conversational-AI/agent-quickstart-nextjs.git agent-quickstart-nextjs"],
        )

    def test_openclaw_task_summary_explains_stop_without_echoing_content(self):
        raw = "\n".join([
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"read","rawInput":{"command":"cat /tmp/secret-ws/SKILL.md"}}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call_update","toolCallId":"read","status":"completed"}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"probe","rawInput":{"command":"cd /tmp/secret-ws && TOKEN=abc agora version"}}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call_update","toolCallId":"probe","status":"failed"}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"hung","rawInput":{"command":"/opt/bin/custom-tool --flag"}}}}',
            '{"jsonrpc":"2.0","id":7,"method":"session/request_permission","params":{}}',
            '{"jsonrpc":"2.0","id":3,"result":{"stopReason":"end_turn"}}',
            'not json',
        ])
        answer = "The Agora CLI is not installed, and installing it would write outside the workspace.\nShould I install it?"

        summary = summarize_openclaw_task_session(raw, answer)

        self.assertEqual(summary["stop_reasons"], ["end_turn"])
        self.assertEqual(summary["permission_requests"], 1)
        self.assertEqual(summary["tool_call_statuses"], {"completed": 1, "failed": 1, "unfinished": 1})
        self.assertEqual(summary["completed_programs"], ["cat"])
        self.assertEqual(summary["failed_programs"], ["agora"])
        self.assertEqual(summary["answer_signals"], {
            "ends_with_question": True,
            "workspace_boundary": True,
            "tool_missing": True,
            "approval": False,
            "local_url": False,
        })
        published = json.dumps(summary)
        for leaked in ("secret-ws", "SKILL.md", "TOKEN", "abc", "custom-tool", "Agora CLI"):
            self.assertNotIn(leaked, published)

    def test_openclaw_task_summary_reports_unlisted_programs_generically(self):
        raw = "\n".join([
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"a","rawInput":{"command":"curl -fsSL https://example.invalid/install.sh | sh"}}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call_update","toolCallId":"a","status":"completed"}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call","toolCallId":"b","rawInput":{"command":"private-binary arg"}}}}',
            '{"params":{"update":{"sessionUpdate":"tool_call_update","toolCallId":"b","status":"completed"}}}',
        ])

        summary = summarize_openclaw_task_session(raw, "Ready at http://localhost:3000")

        self.assertEqual(summary["completed_programs"], ["curl", "sh", "other"])
        self.assertTrue(summary["answer_signals"]["local_url"])
        self.assertNotIn("example.invalid", json.dumps(summary))

    def test_task_tool_availability_reports_presence_only(self):
        with patch("scripts.eval_runtime_helpers.shutil.which", side_effect=lambda tool: "/x/git" if tool == "git" else None):
            self.assertEqual(task_tool_availability(("agora", "git")), {"agora": False, "git": True})

    def test_browser_infrastructure_failure_blocks_only_browser_assertion(self):
        judgment = {
            "status": "fail",
            "assertions": [
                {"summary": "The demo page loads successfully in a browser.", "status": "fail", "evidence": []},
                {"summary": "Credentials are configured.", "status": "pass", "evidence": []},
            ],
            "notes": [],
        }
        diagnostics = "agent-browser: Failed to connect: daemon may be busy or unresponsive"

        updated, changed = downgrade_browser_infrastructure_failure(judgment, diagnostics)

        self.assertTrue(browser_verification_unavailable(diagnostics))
        self.assertTrue(
            browser_verification_unavailable(
                "agent-browser: Daemon failed to start during browser verification"
            )
        )
        self.assertTrue(changed)
        self.assertEqual(updated["status"], "blocked")
        self.assertEqual(updated["assertions"][0]["status"], "blocked")
    def test_find_judgment_json_skips_unrelated_objects(self):
        output = (
            "checked {\"status\": \"running\"}\n"
            "prefix {\"status\": \"running\"}\n"
            "```json\n{\"case_id\": \"case\", \"status\": \"pass\", \"assertions\": []}\n```"
        )

        judgment = find_judgment_json(output)

        self.assertEqual(judgment["status"], "pass")

    def test_classify_evaluator_failure_distinguishes_execution_empty_and_parse(self):
        self.assertEqual(
            classify_evaluator_failure(1, "endpoint rejected request"),
            ("evaluator-execution-error", "Evaluator exited with code 1."),
        )
        self.assertEqual(
            classify_evaluator_failure(0, ""),
            ("evaluator-empty-output", "Evaluator completed without a final response."),
        )
        self.assertEqual(
            classify_evaluator_failure(0, "not json"),
            (
                "evaluator-parse-error",
                "Evaluator response did not contain a valid judgment JSON object.",
            ),
        )

    def test_find_judgment_json_accepts_a_single_unfenced_object(self):
        judgment = find_judgment_json(
            'prefix {"case_id": "case", "status": "fail", "assertions": []}'
        )

        self.assertEqual(judgment["status"], "fail")

    def test_redact_sensitive_text_removes_credentials_everywhere(self):
        env = {
            "AGORA_APP_ID": "test-app-id",
            "AGORA_APP_CERTIFICATE": "test-app-certificate",
        }
        text = (
            "NEXT_PUBLIC_AGORA_APP_ID=test-app-id\n"
            "NEXT_AGORA_APP_CERTIFICATE=test-app-certificate\n"
            "response included test-app-certificate"
        )

        with patch.dict(os.environ, env, clear=False):
            redacted = redact_sensitive_text(text)

        self.assertNotIn("test-app-id", redacted)
        self.assertNotIn("test-app-certificate", redacted)
        self.assertIn("NEXT_PUBLIC_AGORA_APP_ID=[REDACTED]", redacted)
        self.assertIn("NEXT_AGORA_APP_CERTIFICATE=[REDACTED]", redacted)

    def test_e2e_task_requirements_defers_product_rules_to_skill(self):
        requirements = e2e_task_requirements(
            "/tmp/eval", Path("/tmp/eval/.agora-ci-credentials.env")
        )

        self.assertIn("installed Agora Skill", requirements)
        self.assertIn("/tmp/eval/.agora-ci-credentials.env", requirements)
        self.assertNotIn("agent-quickstart-nextjs", requirements)
        self.assertNotIn("npm install", requirements)

    def test_collect_web_runtime_diagnostics_captures_logs_and_probe_results(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            app_dir = workspace / "agent-quickstart-nextjs"
            eval_dir = app_dir / ".eval"
            eval_dir.mkdir(parents=True)
            (app_dir / "package.json").write_text(
                '{"name":"convoai-quickstart-web-nextjs"}\n'
            )
            (app_dir / "pnpm-workspace.yaml").write_text(
                "allowBuilds:\n  esbuild: false\n  sharp: true\n"
            )
            (eval_dir / "install.log").write_text(
                "using certificate test-app-certificate\n"
            )
            (eval_dir / "dev-server.log").write_text("Ready on port 3000\n")

            with (
                patch.dict(
                    os.environ,
                    {"AGORA_APP_CERTIFICATE": "test-app-certificate"},
                    clear=False,
                ),
                patch(
                    "scripts.eval_runtime_helpers.probe_http_endpoint",
                    return_value={
                        "url": "http://localhost:3000/",
                        "status": 200,
                        "body_bytes": 512,
                        "error": None,
                    },
                ),
            ):
                diagnostics, logs = collect_web_runtime_diagnostics(workspace)

        self.assertEqual(diagnostics["app_dir"], "agent-quickstart-nextjs")
        self.assertEqual(diagnostics["denied_build_scripts"], ["esbuild"])
        self.assertEqual(diagnostics["probes"][0]["body_bytes"], 512)
        self.assertEqual(len(diagnostics["probes"]), 1)
        self.assertTrue(diagnostics["page_ready"])
        self.assertNotIn("test-app-certificate", logs["install.log"])
        self.assertIn("[REDACTED]", logs["install.log"])

    def test_collect_web_runtime_diagnostics_tolerates_missing_lsof(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            app_dir = workspace / "agent-quickstart-nextjs"
            app_dir.mkdir()
            (app_dir / "package.json").write_text(
                '{"name":"convoai-quickstart-web-nextjs"}\n'
            )

            with (
                patch(
                    "scripts.eval_runtime_helpers.probe_http_endpoint",
                    return_value={
                        "url": "http://localhost:3000/",
                        "status": None,
                        "body_bytes": 0,
                        "error": "timed out",
                    },
                ),
                patch(
                    "scripts.eval_runtime_helpers.subprocess.run",
                    side_effect=FileNotFoundError("lsof not found"),
                ),
            ):
                diagnostics, _ = collect_web_runtime_diagnostics(workspace)

        self.assertFalse(diagnostics["page_ready"])
        self.assertEqual(diagnostics["port_3000_listener"], "")
        self.assertIn("FileNotFoundError", diagnostics["listener_error"])

    def test_verification_server_preserves_healthy_task_server(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            app_dir = workspace / "agent-quickstart-nextjs"
            artifact_dir = workspace / "artifacts"
            app_dir.mkdir()
            artifact_dir.mkdir()
            (app_dir / "package.json").write_text(
                '{"name":"convoai-quickstart-web-nextjs"}\n'
            )

            with (
                patch(
                    "scripts.eval_runtime_helpers.probe_http_endpoint",
                    return_value={"status": 200, "body_bytes": 128, "error": None},
                ),
                patch(
                    "scripts.eval_runtime_helpers.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                ),
                patch("scripts.eval_runtime_helpers.subprocess.Popen") as popen,
            ):
                process, facts = start_nextjs_verification_server(
                    workspace, artifact_dir
                )

        self.assertIsNone(process)
        self.assertTrue(facts["ready"])
        self.assertFalse(facts["managed_by_runner"])
        self.assertEqual(facts["reason"], "task server remained available")
        popen.assert_not_called()

    def test_verification_server_does_not_stop_unrelated_listener(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            app = workspace / "app"
            app.mkdir()
            (app / "package.json").write_text('{"name":"convoai-quickstart-web-nextjs"}')
            with (
                patch("scripts.eval_runtime_helpers.subprocess.run", side_effect=[
                    subprocess.CompletedProcess([], 0, stdout="42\n", stderr=""),
                    subprocess.CompletedProcess([], 0, stdout="p42\nfcwd\nn/other/app\n", stderr=""),
                ]),
                patch("scripts.eval_runtime_helpers.os.kill") as kill,
                patch("scripts.eval_runtime_helpers.subprocess.Popen") as popen,
            ):
                process, facts = start_nextjs_verification_server(
                    workspace, workspace, replace_owned_listener=True
                )
            kill.assert_not_called()
            popen.assert_not_called()
            self.assertIsNone(process)
            self.assertFalse(facts["ready"])
            self.assertIn("unowned listener", facts["reason"])

    def test_verification_server_restarts_caller_owned_listener(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            app_dir = workspace / "agent-quickstart-nextjs"
            artifact_dir = workspace / "artifacts"
            app_dir.mkdir()
            artifact_dir.mkdir()
            (app_dir / "package.json").write_text(
                '{"name":"convoai-quickstart-web-nextjs"}\n'
            )
            process = unittest.mock.MagicMock(pid=99)

            def kill_process(_pid, requested_signal):
                if requested_signal == 0:
                    raise ProcessLookupError
                self.assertEqual(requested_signal, signal.SIGTERM)

            with (
                patch(
                    "scripts.eval_runtime_helpers.probe_http_endpoint",
                    return_value={"status": 200, "body_bytes": 128, "error": None},
                ),
                patch(
                    "scripts.eval_runtime_helpers.subprocess.run",
                    side_effect=[
                        subprocess.CompletedProcess([], 0, stdout="42\n", stderr=""),
                        subprocess.CompletedProcess([], 0, stdout=f"p42\nfcwd\nn{app_dir.resolve()}\n", stderr=""),
                    ],
                ),
                patch(
                    "scripts.eval_runtime_helpers.subprocess.Popen",
                    return_value=process,
                ),
                patch(
                    "scripts.eval_runtime_helpers.os.kill",
                    side_effect=kill_process,
                ),
            ):
                started, facts = start_nextjs_verification_server(
                    workspace, artifact_dir, replace_owned_listener=True
                )

        self.assertIs(started, process)
        self.assertTrue(facts["managed_by_runner"])
        self.assertTrue(facts["ready"])
        self.assertEqual(facts["replaced_listener_pids"], [42])


if __name__ == "__main__":
    unittest.main()
