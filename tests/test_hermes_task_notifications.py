"""Long-lived dev servers must not hold a finite evaluation open."""
import os
import subprocess
import unittest
from unittest.mock import patch

from scripts.eval_runtime_helpers import hermes_env, hermes_task_env


class HermesTaskNotificationsTest(unittest.TestCase):
    def test_local_and_self_hosted_profiles_are_untouched(self):
        for runner in ("", "self-hosted"):
            with self.subTest(runner=runner), patch.dict(os.environ, {
                "RUNNER_ENVIRONMENT": runner,
                "GITHUB_ACTIONS": "true" if runner else "false",
                "HERMES_BACKGROUND_NOTIFICATIONS": "on",
            }, clear=True), patch("scripts.eval_runtime_helpers.subprocess.run") as configure:
                task = hermes_task_env()
                configure.assert_not_called()
                self.assertEqual(task["HERMES_BACKGROUND_NOTIFICATIONS"], "off")
                self.assertEqual(hermes_env()["HERMES_BACKGROUND_NOTIFICATIONS"], "on")
                self.assertEqual(os.environ["HERMES_BACKGROUND_NOTIFICATIONS"], "on")

    @patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}, clear=True)
    @patch("scripts.eval_runtime_helpers.subprocess.run")
    def test_hosted_job_also_configures_a_preexisting_gateway(self, configure):
        task = hermes_task_env()
        self.assertEqual(task["HERMES_BACKGROUND_NOTIFICATIONS"], "off")
        configure.assert_called_once_with(
            ["hermes", "config", "set", "display.background_process_notifications", "off"],
            env=task, check=True, capture_output=True, timeout=30,
        )

    @patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}, clear=True)
    @patch("scripts.eval_runtime_helpers.subprocess.run")
    def test_configuration_failure_is_visible(self, configure):
        configure.side_effect = subprocess.CalledProcessError(1, "hermes config")
        with self.assertRaises(subprocess.CalledProcessError):
            hermes_task_env()
