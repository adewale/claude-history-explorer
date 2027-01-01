"""Replay overlapping CLI exports and emit JSONL for Output.atomic.cfg."""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from unittest.mock import patch

from claude_history_explorer import cli


def replay(root: Path) -> None:
    project = root / ".claude" / "projects" / "-demo"
    project.mkdir(parents=True)
    for name, content in (("short", "OK"), ("long", "L" * 700)):
        record = {
            "type": "user",
            "message": {"content": content},
            "timestamp": "2026-01-01T12:00:00Z",
        }
        (project / f"{name}.jsonl").write_text(
            json.dumps(record) + "\n", encoding="utf-8"
        )

    target = root / "report.json"

    def export(name):
        args = ["export", name, "-f", "json", "-o", str(target)]
        cli.main(args, standalone_mode=False)
        return target.read_bytes()

    env = {
        "HOME": str(root),
        "USERPROFILE": str(root),
        "CLAUDE_CONFIG_DIR": str(root / ".claude"),
    }
    with patch.dict(os.environ, env), patch.object(cli.console, "print"):
        # Measure both intact outputs before forcing the interleaving.
        short, long = export("short"), export("long")
        assert len(short) < len(long)
        target.write_bytes(b"previous")
        blocks = {
            b"previous": ["old"],
            short: ["S"],
            long: ["L", "L"],
        }
        phase = {"short": "ready", "long": "ready"}
        order = iter(phase)
        trace = []

        def observe(action=None, writer=None):
            step = {}
            if action:
                phase[writer] = "open" if action == "Open" else "done"
                step.update(action=action, params=[writer])
            step["state"] = {"phase": phase, "file": blocks[target.read_bytes()]}
            trace.append(json.dumps(step))

        @contextmanager
        def interleave(*args, **kwargs):
            writer = next(order)
            with NamedTemporaryFile(*args, **kwargs) as handle:
                assert target.read_bytes() == b"previous"
                observe("Open", writer)
                if writer == "short":
                    # Keep the first staging file open while the long export publishes.
                    published = export("long")
                    assert published == long
                    observe("Publish", "long")
                yield handle

        observe()
        with patch.object(cli, "NamedTemporaryFile", interleave):
            result = export("short")
            assert result == short
            observe("Publish", "short")
        print("\n".join(trace))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        replay(Path(directory))
