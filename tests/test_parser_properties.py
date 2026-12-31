"""Property tests for the untrusted JSONL session boundary."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from claude_history_explorer.models import Project
from claude_history_explorer.parser import parse_session
from claude_history_explorer.stats import calculate_project_stats

JSON_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(),
)
JSON_NON_OBJECTS = st.recursive(
    JSON_SCALARS,
    lambda children: st.lists(children, max_size=5),
    max_leaves=10,
)
MESSAGE_TEXT = st.text(max_size=200).map(lambda value: f"message:{value}")
JSONL_RECORDS = st.lists(
    st.one_of(
        JSON_NON_OBJECTS.map(lambda value: (value, None)),
        MESSAGE_TEXT.map(
            lambda content: (
                {"type": "user", "message": {"content": content}},
                content.strip(),
            )
        ),
    ),
    max_size=20,
)


@given(JSONL_RECORDS)
def test_session_parser_ignores_non_object_json_values(records):
    """Non-object records must not displace valid messages."""
    with TemporaryDirectory() as directory:
        session_file = Path(directory) / "generated.jsonl"
        session_file.write_text(
            "".join(f"{json.dumps(value)}\n" for value, _expected in records),
            encoding="utf-8",
        )

        session = parse_session(session_file)

        assert [message.content for message in session.messages] == [
            expected for _value, expected in records if expected is not None
        ]


class GrowingSession(RuleBasedStateMachine):
    """Read a stable snapshot after each write, including partial last lines."""

    limit = 256

    def __init__(self):
        super().__init__()
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "session.jsonl"
        self.path.touch()
        self.project = Project("-app", "/app", self.path.parent, [self.path])
        self.expected = []
        self.pending = None

    def teardown(self):
        self.directory.cleanup()

    def append(self, data):
        with self.path.open("ab") as stream:
            stream.write(data)

    @precondition(lambda self: self.pending is None)
    @rule(
        role=st.sampled_from(["user", "assistant"]),
        text=st.text(max_size=20),
        split=st.integers(min_value=1, max_value=255),
    )
    def start(self, role, text, split):
        content = f"({text})"
        record = {"type": role, "message": {"content": content}}
        line = json.dumps(record, ensure_ascii=False).encode()
        # Leave at least the final brace unwritten. A split can bisect UTF-8.
        cut = min(split, len(line) - 1)
        self.append(line[:cut])
        self.pending = line[cut:], (role, content)

    @precondition(lambda self: self.pending is not None)
    @rule(complete=st.booleans())
    def end(self, complete):
        suffix, message = self.pending
        if complete:
            self.append(suffix)
            self.expected.append(message)
        self.append(b"\n")
        self.pending = None

    @precondition(lambda self: self.pending is None)
    @rule(delta=st.sampled_from([-1, 0, 1]))
    def boundary(self, delta):
        # The byte limit includes the newline. All three inputs are valid JSON.
        size = self.limit + delta
        record = b'{"type":"user","message":{"content":"boundary"}}'
        self.append(record.ljust(size - 1) + b"\n")
        if size <= self.limit:
            self.expected.append(("user", "boundary"))

    @precondition(lambda self: self.pending is None)
    @rule(chunks=st.integers(1, 4))
    def oversized(self, chunks):
        # A valid-looking suffix at a read boundary is still part of this line.
        self.append(
            b"x" * ((self.limit + 1) * chunks)
            + b'{"type":"user","message":{"content":"decoy"}}\n'
        )

    @invariant()
    def only_complete_messages_are_visible(self):
        before = self.path.read_bytes()
        with patch("claude_history_explorer.parser.MAX_LINE_BYTES", self.limit):
            session = parse_session(self.path)
            stats = calculate_project_stats(self.project)
        assert [(m.role, m.content) for m in session.messages] == self.expected
        assert stats.total_messages == len(self.expected)
        assert stats.total_user_messages == sum(
            role == "user" for role, _ in self.expected
        )
        assert stats.total_size_bytes == len(before)
        assert self.path.read_bytes() == before


TestGrowingSession = GrowingSession.TestCase
TestGrowingSession.settings = settings(max_examples=40, stateful_step_count=15)
