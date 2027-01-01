"""Test configuration and fixtures for claude-history-explorer."""

import os
import shutil
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
WRAPPED_WEBSITE_DIR = PROJECT_ROOT / "wrapped-website"


@pytest.fixture(autouse=True)
def isolate_claude_config(monkeypatch):
    """Use each test's own home or fixture, never a developer's overrides."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_PROJECT_DIR_NAME", raising=False)


def require_wrapped_node_deps() -> None:
    """Require TypeScript bridge dependencies, failing in CI and skipping locally."""
    if not (WRAPPED_WEBSITE_DIR / "node_modules" / "tsx").exists():
        message = "Run `npm ci` in wrapped-website before TypeScript bridge tests"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)


def require_fixture(path: Path) -> None:
    """Require a committed test fixture, failing in CI and skipping locally.

    The golden and schema fixtures are committed, so a missing one means it
    was renamed or deleted, which would otherwise silently disable the
    backwards-compatibility and schema-alignment suites.
    """
    if not path.exists():
        message = f"Test fixture not found: {path} (it is committed; was it renamed or deleted?)"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)


def npx_command() -> str:
    """Return a Windows-safe npx executable path for subprocess calls."""
    executable = shutil.which("npx.cmd" if os.name == "nt" else "npx") or shutil.which("npx")
    if executable:
        return executable
    message = "npx not found; install Node.js before running TypeScript bridge tests"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


def pytest_configure():
    """Configure pytest for our tests."""
