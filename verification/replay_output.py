"""Replay two overlapping CLI exports and emit the Output.tla trace as JSONL."""

import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from claude_history_explorer import cli, projects


def replay(root: Path) -> None:
    project = root / "-demo"
    project.mkdir()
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

    with (
        patch.object(projects, "get_projects_dir", return_value=root),
        patch.object(cli.console, "print"),
    ):
        # Measure both intact outputs before forcing the interleaving.
        short, long = export("short"), export("long")
        hybrid = short + long[len(short) :]
        assert hybrid not in (short, long)
        target.write_bytes(b"previous")
        blocks = {
            b"previous": ["old"],
            b"": [],
            short: ["S"],
            long: ["L", "L"],
            hybrid: ["S", "L"],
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
            with open(*args, **kwargs) as handle:
                observe("Open", writer)
                if writer == "short":
                    # The short writer already has its own handle at offset zero.
                    published = export("long")
                    assert published == long
                yield handle
            observe("Publish", writer)

        observe()
        with patch.object(cli, "open", interleave, create=True):
            result = export("short")
            if result != hybrid:
                raise RuntimeError("The mixed output did not reproduce")
        print("\n".join(trace))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        replay(Path(directory))
