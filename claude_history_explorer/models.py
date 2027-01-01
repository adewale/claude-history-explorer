"""Data models for Claude Code History Explorer.

This module contains all dataclasses used throughout the package:
- Message, TokenUsage: Individual message representations
- Session, Project: Core data structures
- SessionInfo, SessionInfoV3: Session metadata for analysis
- ProjectStats, ProjectStatsV3, GlobalStats: Statistics containers
- ProjectStory, GlobalStory: Narrative analysis structures
- WrappedStoryV3: Rich visualization data for wrapped feature
"""

from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .utils import _active_duration_minutes
from .utils import format_duration as _format_duration

# V3 encoding constants (used by WrappedStoryV3)
WRAPPED_VERSION_V3 = 3
MAX_PROJECT_NAME_LENGTH = 50
MAX_DISPLAY_NAME_LENGTH = 30


@dataclass
class TokenUsage:
    """Token usage statistics for an assistant message.

    Attributes:
        input_tokens: Tokens in the input/prompt
        output_tokens: Tokens in the response
        cache_creation_tokens: Tokens used to create cache
        cache_read_tokens: Tokens read from cache
        model: Model identifier (e.g., "claude-opus-4-5-20251101")
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    model: str = ""

    @property
    def total_tokens(self) -> int:
        """Total tokens (input + output)."""
        return self.input_tokens + self.output_tokens

    @classmethod
    def from_message_data(cls, message_data: dict) -> Optional["TokenUsage"]:
        """Extract token usage from assistant message data."""
        usage = message_data.get("usage", {})
        if not isinstance(usage, dict) or not usage:
            return None

        def count(key: str) -> int:
            value = usage.get(key)
            return value if type(value) is int and value >= 0 else 0

        model = message_data.get("model")
        return cls(
            input_tokens=count("input_tokens"),
            output_tokens=count("output_tokens"),
            cache_creation_tokens=count("cache_creation_input_tokens"),
            cache_read_tokens=count("cache_read_input_tokens"),
            model=model if isinstance(model, str) else "",
        )


@dataclass
class Message:
    """A single message in a conversation.

    Attributes:
        role: Either 'user' or 'assistant'
        content: The text content of the message
        timestamp: When the message was sent (may be None)
        tool_uses: List of tools used by assistant (name and input)
        token_usage: Token usage stats (assistant messages only)
        block_timestamps: Activity times of additional blocks of the same response

    Example:
        >>> msg = Message(role="user", content="Hello")
        >>> msg.role
        'user'
    """

    role: str  # 'user' or 'assistant'
    content: str
    timestamp: datetime | None = None
    tool_uses: list = field(default_factory=list)
    token_usage: TokenUsage | None = None
    block_timestamps: list[datetime] | None = field(default=None, repr=False)

    @classmethod
    def from_json(cls, data: dict) -> Optional["Message"]:
        """Parse a message from JSONL data.

        Args:
            data: Dictionary from a JSONL line

        Returns:
            Message object or None if the data is not a valid message
        """
        msg_type = data.get("type")

        if msg_type not in ("user", "assistant"):
            return None
        # Claude Code records background task notifications as synthetic user turns.
        if msg_type == "user" and (
            data.get("promptSource") == "system" or data.get("isMeta") is True
        ):
            return None

        role = msg_type
        content_parts = []
        tool_uses = []

        message_data = data.get("message") or {}
        if not isinstance(message_data, dict):
            return None
        content_list = message_data.get("content", [])

        if isinstance(content_list, str):
            content_parts.append(content_list)
        elif isinstance(content_list, list):
            for item in content_list:
                if isinstance(item, str):
                    content_parts.append(item)
                elif isinstance(item, dict):
                    if item.get("type") == "text" and isinstance(item.get("text"), str):
                        content_parts.append(item["text"])
                    elif item.get("type") == "tool_use":
                        name = item.get("name")
                        args = item.get("input")
                        tool_uses.append(
                            {
                                "name": name if isinstance(name, str) else "unknown",
                                "input": args if isinstance(args, dict) else {},
                            }
                        )
                    # tool_result types are intentionally skipped

        timestamp = None
        if "timestamp" in data:
            try:
                timestamp = datetime.fromisoformat(
                    data["timestamp"].replace("Z", "+00:00")
                )
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
            except (ValueError, AttributeError):
                pass

        content = "\n".join(content_parts).strip()

        # Skip empty messages and tool result messages
        if not content and not tool_uses:
            return None

        # Extract token usage for assistant messages
        token_usage = None
        if role == "assistant":
            token_usage = TokenUsage.from_message_data(message_data)

        return cls(
            role=role,
            content=content,
            timestamp=timestamp,
            tool_uses=tool_uses,
            token_usage=token_usage,
        )


@dataclass
class Session:
    """A conversation session containing messages and metadata.

    Attributes:
        session_id: Unique identifier (filename without .jsonl)
        project_path: Decoded path to the project
        file_path: Path to the JSONL file
        messages: List of Message objects
        start_time: Earliest message timestamp
        end_time: Latest message timestamp
        slug: Optional session slug/title

    Properties:
        message_count: Total number of messages
        user_message_count: Number of user messages
        duration_str: Human-readable duration (e.g., "2h 30m")
    """

    session_id: str
    project_path: str
    file_path: Path
    messages: list[Message] = field(default_factory=list)
    start_time: datetime | None = None
    end_time: datetime | None = None
    slug: str | None = None

    @property
    def message_count(self) -> int:
        """Total number of messages in the session."""
        return len(self.messages)

    @property
    def user_message_count(self) -> int:
        """Number of messages from the user."""
        return len([m for m in self.messages if m.role == "user"])

    @property
    def active_duration_minutes(self) -> int:
        """Active duration in minutes with gaps capped at ACTIVITY_GAP_CAP_MINUTES.

        Calculates duration by summing gaps between consecutive messages,
        capping each gap to avoid inflated durations from idle sessions.

        Returns:
            Duration in minutes, or 0 if insufficient timestamp data.
        """
        return _active_duration_minutes(self.messages)

    @property
    def duration_str(self) -> str:
        """Human-readable active duration (e.g., '2h 30m')."""
        minutes = self.active_duration_minutes
        if minutes > 0:
            return _format_duration(minutes)
        # Fallback for sessions without message timestamps
        if self.start_time and self.end_time:
            delta = self.end_time - self.start_time
            return _format_duration(int(delta.total_seconds() / 60))
        return "unknown"


def is_agent_session(path: Path) -> bool:
    """Both legacy flat files and nested subagent transcripts use this prefix."""
    return path.name.startswith("agent-")


@dataclass
class Project:
    """A Claude Code project with its session files.

    Attributes:
        name: Encoded directory name (e.g., "-Users-foo-myproject")
        path: Decoded project path (e.g., "/Users/foo/myproject")
        dir_path: Path to the project directory in ~/.claude/projects/
        session_files: List of JSONL files, sorted by modification time

    Properties:
        session_count: Number of sessions in this project
        last_modified: Timestamp of most recent session

    Example:
        >>> project = Project.from_dir(Path("~/.claude/projects/-Users-foo-bar"))
        >>> project.path  # probes filesystem; falls back to slash-joining
        '/Users/foo/bar'
        >>> Project.from_dir(Path("~/.claude/projects/C--Users-foo-bar")).path
        'C:/Users/foo/bar'
    """

    name: str
    path: str
    dir_path: Path
    session_files: list[Path] = field(default_factory=list)

    @classmethod
    def from_dir(cls, dir_path: Path, *, custom_name: bool = False) -> "Project":
        """Create a Project from a directory path.

        Args:
            dir_path: Path to a project directory in ~/.claude/projects/

        Returns:
            Project instance with decoded path and session files
        """
        name = dir_path.name
        decoded_path = name if custom_name else cls._decode_project_path(name)

        def _safe_mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        # Only scan the two transcript layouts. Other JSONL files beneath a
        # session (for example tool outputs) are not conversations.
        session_files = []
        for entry in dir_path.iterdir():
            if entry.is_symlink():
                continue
            if entry.suffix == ".jsonl" and entry.is_file():
                session_files.append(entry)
            elif entry.is_dir():
                agents = entry / "subagents"
                if not agents.is_symlink() and agents.is_dir():
                    session_files.extend(
                        child for child in agents.glob("agent-*.jsonl")
                        if not child.is_symlink() and child.is_file()
                    )
        session_files.sort(key=_safe_mtime, reverse=True)

        return cls(
            name=name, path=decoded_path, dir_path=dir_path, session_files=session_files
        )

    @staticmethod
    def _decode_project_path(encoded_name: str) -> str:
        """Decode a Claude project directory name to the actual filesystem path.

        Claude Code encodes paths by replacing every non-alphanumeric,
        non-hyphen character with '-'.  This means '/', '\\', ':', '_', '.'
        all become '-', which creates ambiguity.  We resolve it by probing the
        filesystem; when no match exists (e.g. a Windows-origin path decoded
        on Linux) we fall back to joining with '/'.

        Handles three prefix patterns:
          Unix:    -Users-ade-foo        → /Users/ade/foo
          Windows: C--Users-Moho-foo     → C:/Users/Moho/foo
          UNC:     --server-share-foo    → //server/share/foo
        """
        components = encoded_name.split("-")

        if (
            len(components) >= 2
            and len(components[0]) == 1
            and components[0].isalpha()
            and components[1] == ""
        ):
            root = f"{components[0].upper()}:/"
            start = 2
        elif len(components) >= 2 and components[0] == "" and components[1] == "":
            root = "//"
            start = 2
        else:
            root = "/"
            start = 1 if components and components[0] == "" else 0

        def encoded_parts(name: str) -> list[str]:
            encoded = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in name)
            return encoded.split("-")

        def decode_from(index: int, current_path: Path) -> Path | None:
            if index >= len(components):
                return current_path
            if not current_path.exists() or not current_path.is_dir():
                return None

            try:
                children = sorted(
                    current_path.iterdir(),
                    key=lambda child: (-len(encoded_parts(child.name)), child.name),
                )
            except OSError:
                return None

            for child in children:
                if not child.is_dir():
                    continue
                child_parts = encoded_parts(child.name)
                end = index + len(child_parts)
                if components[index:end] != child_parts:
                    continue
                decoded = decode_from(end, child)
                if decoded is not None:
                    return decoded

            return None

        decoded = decode_from(start, Path(root))
        if decoded is not None:
            return str(decoded).replace("\\", "/")

        remaining = "/".join(c for c in components[start:] if c)
        result = str(Path(root) / remaining) if remaining else str(Path(root))
        return result.replace("\\", "/")

    @property
    def session_count(self) -> int:
        return len(self.session_files)

    @property
    def basename(self) -> str:
        """Last component of the decoded project path, separator-agnostic."""
        result = self.path.replace("\\", "/").rsplit("/", 1)[-1]
        return result if result else self.name

    @property
    def short_name(self) -> str:
        """Last path component, prettified for display.

        'block_browser' → 'Block Browser', 'my-project' → 'My Project'.
        """
        prettified = self.basename.replace("_", " ").replace("-", " ")
        return prettified.title()

    @property
    def last_modified(self) -> datetime | None:
        if self.session_files:
            try:
                mtime = self.session_files[0].stat().st_mtime
                return datetime.fromtimestamp(mtime, tz=timezone.utc)
            except OSError:
                return None
        return None


@dataclass
class SessionInfo:
    """Summary information about a parsed session.

    Used internally for story generation to avoid repeated parsing
    and to provide structured access to session metrics.

    Attributes:
        session_id: Unique identifier for the session
        start_time: When the session started
        end_time: When the session ended (may be None)
        duration_minutes: Length of session in minutes
        message_count: Total messages in session
        user_message_count: Messages from user
        is_agent: Whether this is an agent session
        slug: Optional session title/slug
    """

    session_id: str
    start_time: datetime
    end_time: datetime | None
    duration_minutes: int
    message_count: int
    user_message_count: int
    is_agent: bool
    slug: str | None

    @classmethod
    def from_session(cls, session: Session, is_agent: bool) -> Optional["SessionInfo"]:
        """Create SessionInfo from a Session object.

        Args:
            session: The parsed Session
            is_agent: Whether this is an agent session

        Returns:
            SessionInfo with computed metrics, or None if session has no start_time
        """
        start_time = session.start_time
        if start_time is None:
            return None

        # Use active duration (gaps capped) instead of raw duration
        duration = session.active_duration_minutes

        return cls(
            session_id=session.session_id,
            start_time=start_time,
            end_time=session.end_time,
            duration_minutes=duration,
            message_count=session.message_count,
            user_message_count=session.user_message_count,
            is_agent=is_agent,
            slug=session.slug,
        )


@dataclass
class SessionInfoV3(SessionInfo):
    """Extended SessionInfo with project tracking for V3 wrapped."""

    project_name: str = ""
    project_path: str = ""

    @classmethod
    def from_session_with_project(
        cls, session: Session, is_agent: bool, project_name: str, project_path: str
    ) -> Optional["SessionInfoV3"]:
        base = SessionInfo.from_session(session, is_agent)
        if base is None:
            return None
        return cls(
            **{f.name: getattr(base, f.name) for f in fields(base)},
            project_name=project_name,
            project_path=project_path,
        )


@dataclass
class ProjectStats:
    """Statistics for a single project.

    Attributes:
        project: The Project object
        total_sessions: Number of successfully read session files
        skipped_sessions: Paths that could not be opened or read to completion
        total_messages: Sum of all messages
        total_user_messages: Sum of user messages only
        total_duration_minutes: Sum of all session durations
        agent_sessions: Count of agent-* sessions
        main_sessions: Count of non-agent sessions
        total_size_bytes: Bytes consumed from successfully read files
        avg_messages_per_session: Mean messages per session
        longest_session_duration: Human-readable longest session
        most_recent_session: Timestamp of most recent activity
        work_type: Classified work type (coding, writing, analysis, research, teaching, design)

    Properties:
        total_size_mb: Size in megabytes
        total_duration_str: Human-readable total duration
    """

    project: Project
    total_sessions: int
    total_messages: int
    total_user_messages: int
    total_duration_minutes: int
    agent_sessions: int
    main_sessions: int
    total_size_bytes: int
    avg_messages_per_session: float
    longest_session_duration: str
    most_recent_session: datetime | None
    work_type: str = "coding"
    skipped_sessions: int = 0

    @property
    def total_size_mb(self) -> float:
        return self.total_size_bytes / (1024 * 1024)

    @property
    def total_duration_str(self) -> str:
        """Format total duration as readable string."""
        return _format_duration(self.total_duration_minutes)


@dataclass
class ProjectStatsV3:
    """Statistics for a single project in V3 wrapped."""

    name: str
    path: str
    message_count: int
    agent_sessions: int
    main_sessions: int
    hours: int  # Integer hours for compact encoding
    days_active: int
    first_day: int  # Day of year (1-366)
    last_day: int  # Day of year (1-366)

    @property
    def session_count(self) -> int:
        """Total sessions (agent + main)."""
        return self.agent_sessions + self.main_sessions

    @property
    def agent_ratio(self) -> float:
        """Ratio of agent sessions to total sessions."""
        if self.session_count == 0:
            return 0.0
        return self.agent_sessions / self.session_count


@dataclass
class GlobalStats:
    """Aggregated statistics across all projects.

    Attributes:
        projects: List of ProjectStats for each project
        total_projects: Number of projects
        total_sessions: Sum of all sessions
        total_messages: Sum of all messages
        total_user_messages: Sum of user messages
        total_duration_minutes: Sum of all durations
        total_size_bytes: Total storage used
        avg_sessions_per_project: Mean sessions per project
        avg_messages_per_session: Mean messages per session
        most_active_project: Path of project with most messages
        largest_project: Path of project with most storage
        most_recent_activity: Most recent session timestamp
    """

    projects: list["ProjectStats"]
    total_projects: int
    total_sessions: int
    total_messages: int
    total_user_messages: int
    total_duration_minutes: int
    total_size_bytes: int
    avg_sessions_per_project: float
    avg_messages_per_session: float
    most_active_project: str
    largest_project: str
    most_recent_activity: datetime | None

    @property
    def skipped_sessions(self) -> int:
        return sum(project.skipped_sessions for project in self.projects)

    @property
    def total_size_mb(self) -> float:
        """Total storage in megabytes."""
        return self.total_size_bytes / (1024 * 1024)

    @property
    def total_duration_str(self) -> str:
        """Format total duration as readable string (e.g., '24h 30m')."""
        return _format_duration(self.total_duration_minutes)


@dataclass
class ProjectStory:
    """Narrative analysis of a project's development journey.

    Contains insights about work patterns, collaboration style,
    and development personality derived from session analysis.

    Attributes:
        project_name: Short name (last path component)
        project_path: Full decoded path
        lifecycle_days: Days from first to last session
        birth_date: First session timestamp
        last_active: Most recent session timestamp
        peak_day: (date, message_count) of highest activity day
        break_periods: List of (start, end, days) gaps
        agent_sessions: Count of agent-* sessions
        main_sessions: Count of non-agent sessions
        collaboration_style: Description (e.g., "Heavy delegation")
        total_messages: Sum of all messages
        dev_time_hours: Total development time
        message_rate: Messages per hour
        work_pace: Description (e.g., "Steady, productive flow")
        avg_session_hours: Mean session length
        longest_session_hours: Maximum session length
        session_style: Description (e.g., "Marathon sessions")
        personality_traits: List of traits (e.g., ["Agent-driven", "Deep-work focused"])
        most_productive_session: SessionInfo
        daily_engagement: Description of engagement pattern
        insights: List of key insight strings
        daily_activity: Dict mapping dates to message counts (for sparklines)
        concurrent_claude_instances: Maximum Claude instances used simultaneously
        concurrent_insights: List of insights about concurrent usage patterns
    """

    project_name: str
    project_path: str
    lifecycle_days: int
    birth_date: datetime
    last_active: datetime
    peak_day: tuple[datetime, int] | None
    break_periods: list[tuple[datetime, datetime, int]]
    agent_sessions: int
    main_sessions: int
    collaboration_style: str
    total_messages: int
    dev_time_hours: float
    message_rate: float
    work_pace: str
    avg_session_hours: float
    longest_session_hours: float
    session_style: str
    personality_traits: list[str]
    most_productive_session: SessionInfo
    daily_engagement: str
    insights: list[str]
    daily_activity: dict[datetime, int] = field(default_factory=dict)
    concurrent_claude_instances: int = 0
    concurrent_insights: list[str] = field(default_factory=list)


@dataclass
class GlobalStory:
    """Narrative analysis across all projects.

    Aggregates insights from individual project stories to provide
    a holistic view of development patterns and personality.

    Attributes:
        total_projects: Number of projects analyzed
        total_messages: Sum of all messages across projects
        total_dev_time: Total development hours
        avg_agent_ratio: Average agent collaboration ratio
        avg_session_length: Average session length in hours
        common_traits: List of (trait, count) tuples for most common traits
        project_stories: List of individual ProjectStory objects
        recent_activity: List of (timestamp, project_name) for recent work
    """

    total_projects: int
    total_messages: int
    total_dev_time: float
    avg_agent_ratio: float
    avg_session_length: float
    common_traits: list[tuple[str, int]]
    project_stories: list[ProjectStory]
    recent_activity: list[tuple[datetime, str]]


@dataclass
class WrappedStoryV3:
    """V3 Wrapped Story with rich visualization data.

    This dataclass is designed for Tufte-inspired data visualizations,
    including heatmaps, distributions, and continuous trait scores.
    """

    # Version and basic info
    v: int = WRAPPED_VERSION_V3
    y: int = 0  # Year
    n: str | None = None  # Display name

    # Core counts
    p: int = 0  # Total projects
    s: int = 0  # Total sessions
    m: int = 0  # Total messages
    h: int = 0  # Total hours (integer for compact encoding)
    d: int = 0  # Days active

    # Temporal data
    hm: list[int] = field(default_factory=list)  # 7×24 heatmap (168 values)
    ma: list[int] = field(default_factory=list)  # Monthly activity (12 values)
    mh: list[int] = field(default_factory=list)  # Monthly hours (12 values, integers)
    ms: list[int] = field(default_factory=list)  # Monthly sessions (12 values)

    # Distributions
    sd: list[int] = field(default_factory=list)  # Session duration distribution
    ar: list[int] = field(default_factory=list)  # Agent ratio distribution
    ml: list[int] = field(default_factory=list)  # Message length distribution

    # Trait scores (0-100 integers, quantized from 0.0-1.0)
    ts: dict[str, int] = field(default_factory=dict)

    # Project data (compact arrays: [name, messages, hours, days, sessions, agent_ratio])
    tp: list[list] = field(default_factory=list)

    # Co-occurrence graph
    pc: list[tuple[int, int, int]] = field(default_factory=list)

    # Timeline events (compact arrays: [day, type, value, project_idx])
    te: list[list] = field(default_factory=list)

    # Session fingerprints (compact arrays: [duration, messages, is_agent, hour, weekday, pi, fp0..7])
    sf: list[list] = field(default_factory=list)

    # Longest session (hours, float for precision)
    ls: float = 0.0

    # Streak stats: [count, longest_days, current_days, avg_days]
    sk: list[int] = field(default_factory=list)

    # Token stats: {total, input, output, cache_read, cache_create, models: {model: tokens}}
    tk: dict[str, Any] = field(default_factory=dict)

    # Year-over-year comparison
    yoy: dict[str, int] | None = None

    def to_dict(self) -> dict:
        """Convert to dictionary for serialization."""
        result = {
            "v": self.v,
            "y": self.y,
            "p": self.p,
            "s": self.s,
            "m": self.m,
            "h": self.h,  # Already integer
            "d": self.d,
            "hm": self.hm,
            "ma": self.ma,
            "mh": self.mh,  # Already integers
            "ms": self.ms,
            "sd": self.sd,
            "ar": self.ar,
            "ml": self.ml,
            "ts": self.ts,
            "tp": self.tp,
            "pc": self.pc,
            "te": self.te,
            "sf": self.sf,
            "ls": round(self.ls, 1),  # Round to 1 decimal for compactness
            "sk": self.sk,
            "tk": self.tk,
        }
        if self.n:
            result["n"] = self.n
        if self.yoy:
            result["yoy"] = self.yoy
        return result

    @classmethod
    def from_dict(cls, d: dict) -> "WrappedStoryV3":
        """Create from dictionary."""
        return cls(
            v=d.get("v", WRAPPED_VERSION_V3),
            y=d.get("y", 0),
            n=d.get("n"),
            p=d.get("p", 0),
            s=d.get("s", 0),
            m=d.get("m", 0),
            h=d.get("h", 0),
            d=d.get("d", 0),
            hm=d.get("hm", []),
            ma=d.get("ma", []),
            mh=d.get("mh", []),
            ms=d.get("ms", []),
            sd=d.get("sd", []),
            ar=d.get("ar", []),
            ml=d.get("ml", []),
            ts=d.get("ts", {}),
            tp=d.get("tp", []),
            pc=[tuple(x) for x in d.get("pc", [])],
            te=d.get("te", []),
            sf=d.get("sf", []),
            ls=d.get("ls", 0.0),
            sk=d.get("sk", []),
            tk=d.get("tk", {}),
            yoy=d.get("yoy"),
        )
