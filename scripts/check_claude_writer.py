"""Check an installed Claude Code CLI against the explorer, without a model account.

Run with uv run --locked python scripts/check_claude_writer.py [path/to/claude].
The CLI writes fresh logs in a temporary home. A loopback API supplies synthetic
replies and requests a Read of one test file and a single Agent invocation.
"""

import argparse
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from claude_history_explorer.parser import parse_session
from claude_history_explorer.projects import list_projects
from claude_history_explorer.wrapped import generate_wrapped_story_v3


def handler_for(work: Path):
    replies = count(1)
    calls = {
        1: ("Read", {"file_path": str(work / "example.txt")}),
        2: (
            "Agent",
            {
                "description": "Test transcript",
                "subagent_type": "general-purpose",
                "prompt": "Reply with a single word.",
            },
        ),
    }

    class Messages(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def event(self, kind, **data):
            payload = json.dumps({"type": kind, **data})
            self.wfile.write(f"event: {kind}\ndata: {payload}\n\n".encode())

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "count_tokens" in self.path:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"input_tokens":100}')
                return
            if self.path.split("?")[0] != "/v1/messages" or not request.get("stream"):
                self.send_error(400)
                return
            n = next(replies)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("request-id", f"req_test_{n}")
            self.end_headers()
            self.event(
                "message_start",
                message={
                    "id": f"msg_fixture_{n}",
                    "type": "message",
                    "role": "assistant",
                    "model": request["model"],
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": 10 * n,
                        "output_tokens": 1,
                        "cache_read_input_tokens": 3,
                        "cache_creation_input_tokens": 1,
                    },
                },
            )
            self.event(
                "content_block_start",
                index=0,
                content_block={"type": "text", "text": ""},
            )
            self.event(
                "content_block_delta",
                index=0,
                delta={"type": "text_delta", "text": f"Fixture reply {n} [example] 🌍"},
            )
            self.event("content_block_stop", index=0)
            if n in calls:
                name, args = calls[n]
                self.event(
                    "content_block_start",
                    index=1,
                    content_block={
                        "type": "tool_use",
                        "name": name,
                        "id": f"toolu_test_{n}",
                        "input": {},
                    },
                )
                self.event(
                    "content_block_delta",
                    index=1,
                    delta={
                        "type": "input_json_delta",
                        "partial_json": json.dumps(args),
                    },
                )
                self.event("content_block_stop", index=1)
            self.event(
                "message_delta",
                delta={
                    "stop_reason": "tool_use" if n in calls else "end_turn",
                    "stop_sequence": None,
                },
                usage={"output_tokens": 4 * n},
            )
            self.event("message_stop")

    return Messages


def write_logs(binary, home, work, config):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(work)) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                [
                    binary,
                    "-p",
                    "Read example.txt, delegate a check, then summarize.",
                    "--setting-sources",
                    "",
                    "--disable-slash-commands",
                    "--model",
                    "claude-sonnet-4-6",
                    "--tools",
                    "Read,Agent",
                    "--allowedTools",
                    "Read,Agent",
                    "--output-format",
                    "json",
                    "--max-turns",
                    "6",
                    "--strict-mcp-config",
                    "--system-prompt",
                    "Use local test messages only.",
                ],
                cwd=work,
                env={
                    "HOME": str(home),
                    "PATH": os.environ["PATH"],
                    "LANG": "C.UTF-8",
                    "CLAUDE_CONFIG_DIR": str(config),
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    "DISABLE_AUTOUPDATER": "1",
                    "ANTHROPIC_API_KEY": "local-fixture",
                    "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=60,
            )
        finally:
            server.shutdown()
            worker.join()


def check_logs():
    (project,) = list_projects()
    (main,) = [
        path for path in project.session_files if path.parent == project.dir_path
    ]
    (child,) = [
        path for path in project.session_files if path.parent.name == "subagents"
    ]
    records = [
        json.loads(line) for line in main.read_text(encoding="utf-8").splitlines()
    ]
    version = next(r["version"] for r in records if "version" in r)
    print(f"Checking fresh Claude Code {version} transcripts")
    costs = [r for r in records if r["type"] == "cost-state"]
    (usage,) = costs[-1]["modelUsage"].values()
    parent = parse_session(main)
    messages = parent.messages + parse_session(child).messages
    replies = sorted(m.content for m in messages if m.role == "assistant")
    tools = [t["name"] for m in messages for t in m.tool_uses]
    if replies != [f"Fixture reply {i} [example] 🌍" for i in range(1, 6)] or tools != [
        "Read",
        "Agent",
    ]:
        raise ValueError(
            f"Expected five replies and Read/Agent, got {len(replies)} replies and {tools}"
        )
    story = generate_wrapped_story_v3(parent.start_time.year)
    if (story.s, story.m) != (2, 7):
        raise ValueError(
            f"Expected 2 sessions and 7 messages, got {story.s} and {story.m}"
        )
    for field, source, sent in (
        ("input", "inputTokens", 150),
        ("output", "outputTokens", 60),
        ("cache_read", "cacheReadInputTokens", 15),
        ("cache_create", "cacheCreationInputTokens", 5),
    ):
        if story.tk[field] != usage[source] or usage[source] != sent:
            raise ValueError(
                f"{field} tokens: explorer {story.tk[field]}, Claude Code {usage[source]}, sent {sent}"
            )
    print(
        "Passed 2 transcripts, 7 messages, Read and Agent, 150 in, 60 out, 15 cache read, 5 cache created."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("claude", nargs="?", default="claude")
    binary = shutil.which(parser.parse_args().claude)
    if not binary:
        parser.error("Provide the path to a Claude Code executable")
    with TemporaryDirectory() as directory:
        home = Path(directory)
        work, config = home / "app", home / "config"
        work.mkdir()
        config.mkdir()
        (work / "example.txt").write_text(
            "Synthetic file for the compatibility test.\n", encoding="utf-8"
        )
        write_logs(Path(binary).absolute(), home, work, config)
        with patch.dict(
            os.environ, CLAUDE_CONFIG_DIR=str(config), CLAUDE_CODE_PROJECT_DIR_NAME=""
        ):
            check_logs()


if __name__ == "__main__":
    main()
