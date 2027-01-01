"""Run the smoke-test scanner only on isolated, synthetic transcripts."""

import json
import subprocess
from unittest.mock import patch

import pytest

from claude_history_explorer.models import Session
from scripts import smoketest_local_corpus as smoke


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_PROJECT_DIR_NAME", "private-project")
    monkeypatch.setattr("sys.argv", ["smoke"])
    root = tmp_path / "projects" / "private-project"
    root.mkdir(parents=True)
    return root


def _write(path, *records):
    path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")


def _record(content, role="user", **fields):
    return {
        "type": role,
        "message": {"id": "private-id", "content": content},
        "timestamp": "2025-01-01T12:00:00Z",
        "version": "2.1.116",
        **fields,
    }


def test_counts_files_and_numeric_versions_without_printing_private_data(
    project, capsys
):
    _write(
        project / "private-session.jsonl",
        _record(
            [{"type": "text", "text": "private-answer"}], "assistant", requestId="a"
        ),
        _record("private-continuation", "assistant", requestId="a"),
    )
    nested = project / "private-session" / "subagents"
    nested.mkdir(parents=True)
    _write(nested / "agent-private.jsonl", _record([{"type": "tool_use"}], "assistant"))
    _write(
        project / "events.jsonl",
        _record("private-meta", isMeta=True, version="private-label"),
        _record("private-system", promptSource="system", version="1.2.3-private"),
        _record([{"type": "tool_result"}], version="1.0.7"),
    )

    selected = smoke.select_corpus()
    assert selected.message_count == 1
    report = capsys.readouterr().out
    assert "transcripts 3, nested agents 1" in report
    assert "Expected nonempty 2, parsed nonempty 2, unexpected empty 0" in report
    assert "Producer versions 2" in report
    assert "2.1.116 (2)" in report
    assert "1.0.7 (1)" in report
    assert "private" not in report
    assert str(project) not in report


def test_smoke_flags_empty_parses_even_after_finding_a_usable_session(project, capsys):
    _write(project / "private.jsonl", _record("private-message"))
    _write(project / "valid.jsonl", _record("ok"))
    discovered = smoke.list_projects()
    discovered[0].session_files = [project / "valid.jsonl", project / "private.jsonl"]
    parsed = [
        smoke.parse_session(discovered[0].session_files[0]),
        Session("private", "", project / "private.jsonl"),
    ]

    with (
        patch.object(smoke, "list_projects", return_value=discovered),
        patch.object(smoke, "parse_session", side_effect=parsed),
    ):
        assert smoke.main() == 1
    output = capsys.readouterr()
    assert "unexpected empty 1" in output.out
    assert "Parsed zero messages" in output.err
    assert "private" not in output.out + output.err


def test_raw_scan_drains_an_oversized_line_before_checking_the_next(
    project, monkeypatch
):
    monkeypatch.setattr(smoke, "MAX_LINE_BYTES", 200)
    path = project / "private.jsonl"
    decoy = json.dumps(_record("private")).encode()
    path.write_bytes(b"x" * (201 * 3) + decoy + b'\ninvalid\n{"version":"2.0.9"}')
    assert smoke._inspect_transcript(path) == (False, {"2.0.9"}, 1)


def test_unreadable_transcripts_fail_without_printing_the_path(project, capsys):
    _write(project / "private.jsonl", _record("private-message"))
    with patch.object(smoke, "parse_session", side_effect=OSError("private-path")):
        assert smoke.main() == 1
    output = capsys.readouterr()
    assert "unreadable 1" in output.out
    assert "could not be read" in output.err
    assert "private" not in output.out + output.err


def test_smoke_errors_hide_arguments_and_child_output(project, capsys):
    _write(project / "private.jsonl", _record("private-message"))
    result = subprocess.CompletedProcess([], 1, "private-stdout", "private-stderr")
    with patch.object(smoke.subprocess, "run", return_value=result):
        with pytest.raises(smoke.SmokeFailure) as exc:
            smoke.run_cli(["show", "private-session"])
        assert "private" not in str(exc.value)
    with patch.object(smoke, "list_projects", side_effect=OSError("private-path")):
        assert smoke.main() == 1
    output = capsys.readouterr()
    assert "OSError" in output.err
    assert "private" not in output.out + output.err
