"""Exercise the task subprocess with synthetic events and real pipe timing."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest

from scripts.hermes_progress import run_task


class HermesProgressTest(unittest.TestCase):
    def run_child(self, script, timeout=4):
        with tempfile.TemporaryDirectory() as cwd, redirect_stdout(StringIO()) as log:
            command = [sys.executable, "-u", "-c", textwrap.dedent(script)]
            result = run_task(command, cwd, os.environ.copy(), timeout, heartbeat=0.1)
            self.assertFalse(list(Path(cwd).iterdir()))
        output = log.getvalue()
        self.assertNotIn("PRIVATE", output)
        return result, output

    def test_progress_does_not_publish_payloads_or_change_session_evidence(self):
        result, log = self.run_child(r'''
            import json, sys
            print("PRIVATE debug line")
            print(json.dumps(dict(type="system", subtype="init", session_id="PRIVATE")))
            print(json.dumps(dict(type="text", text="PRIVATE draft")))
            print(json.dumps(dict(type="tool_use", name="terminal", tool_call_id="PRIVATE",
                                  input={"command": "cd PRIVATE && pnpm dev", "notify": True})))
            print(json.dumps(dict(type="tool_result", name="terminal", tool_call_id="PRIVATE",
                                  output="PRIVATE output", is_error=False)))
            print(json.dumps(dict(type="tool_use", name="PRIVATE", input={"command":"PRIVATE"})))
            print(json.dumps(dict(type="tool_result", name="PRIVATE", is_error=True)))
            print(json.dumps(dict(type="result", text="PRIVATE final response")))
            print("session_id: PRIVATE", file=sys.stderr)
        ''')
        self.assertEqual(result, ("PRIVATE final response", 0, "session_id: PRIVATE\n"))
        self.assertIn("start dev-server", log)
        self.assertIn("notify=yes", log)
        self.assertIn("end dev-server", log)
        self.assertIn("end other error", log)

    def test_timeout_while_tool_is_running_keeps_progress_and_deadline(self):
        (text, code, stderr), log = self.run_child(r'''
            import sys, time
            print('{"type":"tool_use","name":"terminal","input":{"command":"pnpm install"}}')
            print("PRIVATE" * 40000, file=sys.stderr)
            print('{"type":"text","text":"PRIVATE', end="")
            time.sleep(8)
        ''', timeout=0.7)
        self.assertEqual((text, code), ("", -1))
        self.assertIn("TIMEOUT", stderr)
        self.assertIn("heartbeat", log)
        self.assertIn("active=install", log)
        self.assertIn("turn_report=no", log)

    def test_timeout_after_turn_report_is_distinct_from_pending_tool(self):
        (text, code, _), log = self.run_child(r'''
            import os, time
            from pathlib import Path
            Path(os.environ["HERMES_QUIET_TURN_REPORT_FILE"]).write_text("PRIVATE reply")
            time.sleep(8)
        ''', timeout=0.7)
        self.assertEqual((text, code), ("", -1))
        self.assertIn("turn_report=yes", log)
        self.assertIn("active=none", log)

    def test_parallel_calls_are_matched_by_id(self):
        _, log = self.run_child(r'''
            print('{"type":"tool_use","name":"terminal","tool_call_id":"a","input":{"command":"git clone PRIVATE"}}')
            print('{"type":"tool_use","name":"terminal","tool_call_id":"b","input":{"command":"curl PRIVATE"}}')
            print('{"type":"tool_result","name":"terminal","tool_call_id":"b","is_error":false}')
            print('{"type":"tool_result","name":"terminal","tool_call_id":"a","is_error":true}')
        ''')
        self.assertLess(log.index("end http ok"), log.index("end clone error"))

    def test_unstructured_output_cannot_become_the_answer(self):
        (text, code, _), log = self.run_child(r'''
            import sys
            print("PRIVATE")
            print('{"type":"text","text":"PRIVATE"}')
            print('{"type":"tool_use","name":[]}')
            print('[]')
            sys.exit(2)
        ''')
        self.assertEqual((text, code), ("", 2))
        self.assertIn("result=no", log)

    def test_split_events_and_unterminated_last_record(self):
        (text, code, _), log = self.run_child(r'''
            import sys, time
            print('{"type":"tool_use","name":"read_file","input":{"path":"PRIVATE"}}')
            print('{"type":"tool_result","name":"read_', end="")
            time.sleep(0.05)
            print('file"}')
            print('{"type":"result","text":"ready"}', end="")
        ''')
        self.assertEqual((text, code), ("ready", 0))
        self.assertIn("end read_file ok", log)
        self.assertIn("result=yes", log)

    def test_result_before_hung_exit_is_diagnostic_only(self):
        (text, code, _), log = self.run_child(r'''
            import time
            print('{"type":"result","text":"PRIVATE"}')
            time.sleep(8)
        ''', timeout=0.7)
        self.assertEqual((text, code), ("", -1))
        self.assertIn("process=running event=result", log)
        self.assertIn("result=yes", log)
