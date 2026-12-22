"""Enumerations stored in the database (as VARCHAR + CHECK, see base.str_enum)."""

from enum import StrEnum


class SourceKind(StrEnum):
    MANUAL = "manual"
    TELEGRAM = "telegram"
    URL = "url"
    PDF = "pdf"
    EMAIL = "email"
    VOICE = "voice"
    VAULT_IMPORT = "vault_import"
    AGENT = "agent"  # notes the agent saves itself (save_note)
    MCP = "mcp"  # saved from Claude Desktop / Claude Code through the BrainOS MCP server


class ItemStatus(StrEnum):
    INBOX = "inbox"
    PROCESSING = "processing"  # claimed by a worker; lets retries detect stuck items
    PROCESSED = "processed"
    FAILED = "failed"


class ParaBucket(StrEnum):
    PROJECT = "project"
    AREA = "area"
    RESOURCE = "resource"
    ARCHIVE = "archive"


class EditedBy(StrEnum):
    IMPORT = "import"
    AGENT = "agent"
    USER = "user"


class EntityType(StrEnum):
    PERSON = "person"
    PROJECT = "project"
    ORGANISATION = "organisation"
    TOPIC = "topic"
    AREA = "area"
    PLACE = "place"


class EpisodeKind(StrEnum):
    MEETING = "meeting"
    DECISION = "decision"
    CONVERSATION = "conversation"
    EVENT = "event"


class CommitmentDirection(StrEnum):
    I_OWE = "i_owe"  # I promised someone
    OWED_TO_ME = "owed_to_me"  # someone promised me


class CommitmentStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    TODO = "todo"
    DOING = "doing"
    DONE = "done"
    CANCELLED = "cancelled"


class PreferenceSource(StrEnum):
    EXPLICIT = "explicit"  # I said so
    INFERRED = "inferred"  # the agent noticed a pattern


class Channel(StrEnum):
    WEB = "web"
    TELEGRAM = "telegram"
    MCP = "mcp"
    JOB = "job"
    CLI = "cli"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class StepKind(StrEnum):
    MODEL_CALL = "model_call"
    TOOL_CALL = "tool_call"


class RiskLevel(StrEnum):
    READ = "read"
    WRITE_INTERNAL = "write_internal"
    EXTERNAL = "external"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"
    FAILED = "failed"


class BriefKind(StrEnum):
    MORNING_BRIEF = "morning_brief"
    WEEKLY_REVIEW = "weekly_review"
    COMMITMENT_ALERT = "commitment_alert"


class BriefStatus(StrEnum):
    READY = "ready"
    FAILED = "failed"


class ReminderState(StrEnum):
    """How far a commitment's reminders have escalated; each step is told once."""

    DUE_SOON = "due_soon"
    OVERDUE = "overdue"


class ActionOutcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
