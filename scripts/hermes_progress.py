"""Read Hermes stream-json locally. Only fixed labels, status flags and timings reach CI."""
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time


# Never copy model-controlled strings (including tool names and call IDs) to logs.
_TOOLS = {"terminal", "process", "read_file", "write_file", "patch", "search_files",
          "execute_code", "web_search", "web_extract", "browser_navigate", "browser_snapshot"}
_COMMANDS = (
    ("clone", r"git\s+clone\b"),
    ("install", r"(?:pnpm|npm|bun|yarn)\s+(?:i|install|ci)\b"),
    ("dev-server", r"(?:pnpm|npm|bun|yarn|next)\s+(?:run\s+)?dev\b"),
    ("http", r"(?:curl|wget)\b"),
    ("browser", r"agent-browser\b"),
    ("login", r"agora\s+(?:auth\s+)?login\b"),
    ("cli", r"agora\s+"),
)


def _category(name, args):
    if name == "terminal":
        command = args.get("command")
        if isinstance(command, str):
            for label, pattern in _COMMANDS:
                if re.search(r"(?:^|[\s;&|])" + pattern, command):
                    return label
    return name if name in _TOOLS else "other"


class _Progress:
    def __init__(self):
        self.start = self.last_event = time.monotonic()
        self.pending = {}
        self.last = "none"
        self.activity = "starting"
        self.answer = None

    def log(self, message):
        print(f"  [task +{time.monotonic() - self.start:.1f}s] {message}", flush=True)

    def event(self, line):
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind not in ("system", "tool_use", "tool_result", "text", "result"):
            return
        self.activity = kind
        now = self.last_event = time.monotonic()
        if kind == "system" and event.get("subtype") == "init":
            self.log("stream initialized")
        elif kind == "result" and isinstance(event.get("text"), str):
            self.answer = event["text"]
            self.log("final result received")
        elif kind in ("tool_use", "tool_result"):
            name = event.get("name")
            if not isinstance(name, str):
                return
            key = event.get("tool_call_id") or name
            if not isinstance(key, str):
                return
            if kind == "tool_use":
                args = event.get("input")
                args = args if isinstance(args, dict) else {}
                label = _category(name, args)
                self.pending[key] = (label, now)
                flags = ""
                if name == "terminal":
                    flags += " background=yes" if args.get("background") is True else ""
                    flags += " notify=yes" if args.get("notify") or args.get("notify_on_complete") else ""
                self.log(f"start {label}{flags}")
            else:
                label, start = self.pending.pop(key, (_category(name, {}), None))
                self.last = label
                status = "error" if event.get("is_error") else "ok"
                duration = f" duration={now - start:.1f}s" if start is not None else ""
                self.log(f"end {label} {status}{duration}")

    def summary(self, reason, report, proc):
        now = time.monotonic()
        active = ",".join(f"{label}({now - start:.1f}s)" for label, start in self.pending.values())
        process = "running" if proc.poll() is None else "exited"
        self.log(f"{reason} process={process} event={self.activity} active={active or 'none'} last={self.last} idle={now - self.last_event:.1f}s "
                 f"turn_report={'yes' if report.is_file() else 'no'} result={'yes' if self.answer is not None else 'no'}")


def run_task(command, cwd, env, timeout, heartbeat=30):
    """Keep the original task deadline and stderr session contract, including on timeout."""
    with tempfile.TemporaryDirectory(prefix="hermes-turn-") as tmp:
        # Hermes writes this private file before waiting for background notifications.
        # Check presence only. Neither its contents nor the event stream are published.
        report = Path(tmp) / "turn.json"
        env = dict(env, HERMES_QUIET_TURN_REPORT_FILE=str(report))
        with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc, selectors.DefaultSelector() as pipes:
            pipes.register(proc.stdout, selectors.EVENT_READ)
            pipes.register(proc.stderr, selectors.EVENT_READ)
            progress = _Progress()
            deadline = progress.start + timeout
            progress.log(f"started deadline={timeout}s")
            tick = progress.start + heartbeat
            buffer, stderr = bytearray(), bytearray()
            try:
                while pipes.get_map():
                    now = time.monotonic()
                    if now >= deadline:
                        raise subprocess.TimeoutExpired(command, timeout)
                    if now >= tick:
                        progress.summary("heartbeat", report, proc)
                        tick = now + heartbeat
                    for key, _ in pipes.select(min(deadline, tick) - now):
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            pipes.unregister(key.fileobj)
                        elif key.fileobj is proc.stderr:
                            stderr.extend(chunk)
                        else:
                            buffer.extend(chunk)
                            lines = buffer.split(b"\n")
                            buffer = lines.pop()
                            for line in lines:
                                progress.event(line)
                if buffer:
                    progress.event(buffer)
                code = proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                progress.summary(f"TIMEOUT after {timeout}s", report, proc)
                return "", -1, stderr.decode(errors="replace") + f"\nTIMEOUT after {timeout}s"
            finally:
                if proc.poll() is None:
                    proc.kill()
            progress.summary(f"exit={code}", report, proc)
            return progress.answer or "", code, stderr.decode(errors="replace")
