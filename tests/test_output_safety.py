"""The three report commands must protect history and publish whole files."""

import json
import os
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from claude_history_explorer import cli

COMMANDS = [("export", "short", "-f", "json"), ("summary",), ("story",)]
LONG_MESSAGE = "[bold]🌍[/bold]" * 100


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    project = tmp_path / ".claude" / "projects" / "-demo"
    project.mkdir(parents=True)
    for name, content in (("short", "OK"), ("long", LONG_MESSAGE)):
        record = {
            "type": "user",
            "message": {"content": content},
            "timestamp": "2026-01-01T12:00:00Z",
        }
        (project / f"{name}.jsonl").write_text(
            json.dumps(record) + "\n", encoding="utf-8"
        )
    return project / "short.jsonl"


def link_to(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if os.name == "nt" and exc.winerror == 1314:
            pytest.skip("Creating a symlink requires Windows developer mode")
        raise


@pytest.mark.parametrize("command", COMMANDS)
def test_commands_reject_history_before_creating_any_file(session, command):
    original = session.read_bytes()
    new_path = Path(".claude/projects/-demo/new.md")
    before = session.parent.stat().st_mtime_ns
    for path in (session, new_path):
        result = CliRunner().invoke(cli.main, [*command, "-o", str(path)])
        assert result.exit_code == 1
        assert "Claude history" in result.output
        assert session.read_bytes() == original
        assert not new_path.exists()
        assert session.parent.stat().st_mtime_ns == before


def test_both_default_and_configured_roots_are_protected(
    session, tmp_path, monkeypatch
):
    configured = tmp_path / "elsewhere" / "projects"
    configured.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(configured.parent))
    for path in (
        session,
        configured / "new.md",
        tmp_path / ".claude" / "history.jsonl",
        configured.parent / "history.jsonl",
    ):
        with pytest.raises(click.ClickException, match="Claude history"):
            cli._sanitize_output_path(str(path))


@pytest.mark.parametrize("alias", ["file", "directory", "hardlink"])
def test_output_cannot_alias_a_session(session, tmp_path, alias):
    target = tmp_path / "alias"
    if alias == "file":
        link_to(target, session)
    elif alias == "directory":
        link_to(target, session.parent)
        target = target / session.name
    else:
        target.hardlink_to(session)
    before = session.read_bytes()
    result = CliRunner().invoke(cli.main, ["export", "long", "-o", str(target)])
    assert result.exit_code == 1
    assert "Error:" in result.output
    assert target.samefile(session)
    assert session.read_bytes() == before


def test_resolved_history_root_is_protected(session, tmp_path):
    root = session.parent.parent
    moved = root.rename(tmp_path / "moved")
    link_to(root, moved)
    with pytest.raises(click.ClickException, match="Claude history"):
        cli._sanitize_output_path(str(moved / "new.jsonl"))


def test_neighbor_of_history_requires_an_explicit_path_outside_cwd(
    session, monkeypatch
):
    root = session.parent.parent
    neighbor = root.with_name("projects2")
    neighbor.mkdir()
    monkeypatch.chdir(root)
    with pytest.raises(click.ClickException, match="escapes current directory"):
        cli._write_report("../projects2/report", "unexpected")
    output = neighbor / "report"
    assert not output.exists()
    cli._write_report(str(output), "allowed")
    assert output.read_bytes() == b"allowed"


@pytest.mark.parametrize("command", COMMANDS)
def test_failed_publish_keeps_old_report_and_removes_staging_file(
    session, tmp_path, monkeypatch, command
):
    reports = tmp_path / "reports"
    reports.mkdir()
    output = reports / "latest"
    output.write_bytes(b"previous")

    def fail(staged, target):
        assert staged.parent == reports.resolve()
        if os.name == "posix":
            assert staged.stat().st_mode & 0o077 == 0
        assert staged.read_bytes()
        assert target.read_bytes() == b"previous"
        raise PermissionError("cannot replace")

    monkeypatch.setattr(cli.os, "replace", fail)
    result = CliRunner().invoke(cli.main, [*command, "-o", str(output)])
    assert result.exit_code == 1
    assert "cannot replace" in result.output
    assert output.read_bytes() == b"previous"
    assert list(reports.iterdir()) == [output]


def test_encoding_failure_keeps_old_file_and_cleans_up(session, tmp_path):
    output = tmp_path / "latest"
    output.write_bytes(b"previous")
    before = set(tmp_path.iterdir())
    with pytest.raises(click.ClickException, match="Cannot write report"):
        cli._write_report("latest", "\ud800")
    assert output.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == before


def test_overlapping_exports_each_publish_a_whole_report(
    session, tmp_path, monkeypatch
):
    output = tmp_path / "report.json"
    output.write_bytes(b"previous")
    original_replace = os.replace
    published = []

    def interleave(staged, target):
        content = staged.read_bytes()
        name = json.loads(content)["session_id"]
        assert target.read_bytes() == b"previous"
        if name == "short":
            # Hold the short export just before publication, run the long one.
            cli.main(
                ["export", "long", "-f", "json", "-o", output.name],
                standalone_mode=False,
            )
            assert json.loads(output.read_bytes())["session_id"] == "long"
        original_replace(staged, target)
        assert output.read_bytes() == content
        published.append(name)

    monkeypatch.setattr(cli.os, "replace", interleave)
    result = CliRunner().invoke(cli.main, [*COMMANDS[0], "-o", output.name])
    assert result.exit_code == 0, result.exception
    assert published == ["long", "short"]
    assert json.loads(output.read_bytes())["session_id"] == "short"
    assert set(tmp_path.iterdir()) == {output, tmp_path / ".claude"}


def test_export_json_stdout_preserves_long_literal_markup(session):
    result = CliRunner(env={"COLUMNS": "32"}).invoke(
        cli.main, ["export", "long", "-f", "json"]
    )
    assert result.exit_code == 0
    assert json.loads(result.output)["messages"][0]["content"] == LONG_MESSAGE


@pytest.mark.parametrize(
    "command",
    [("export", "missing"), ("summary", "-p", "missing"), ("story", "-p", "missing")],
)
def test_no_input_does_not_signal_a_successful_write(session, tmp_path, command):
    report = tmp_path / "latest"
    report.write_bytes(b"previous")
    result = CliRunner().invoke(cli.main, [*command, "-o", str(report)])
    assert result.exit_code != 0
    assert report.read_bytes() == b"previous"
