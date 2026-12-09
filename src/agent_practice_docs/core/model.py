from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, Field


class Kind(str, Enum):
    architecture = "architecture"
    feature = "feature"
    spec = "spec"
    plan = "plan"
    process = "process"
    research = "research"
    runbook = "runbook"
    issue = "issue"
    decision = "decision"
    archive = "archive"


class Level(str, Enum):
    I0 = "I0"
    I1 = "I1"
    I2 = "I2"
    C1 = "C1"
    C2 = "C2"


class Status(str, Enum):
    active = "active"
    draft = "draft"
    partial = "partial"
    built = "built"
    implemented = "implemented"
    stale = "stale"
    retired = "retired"
    superseded = "superseded"
    abandoned = "abandoned"


class EdgeKind(str, Enum):
    refers_to = "refers_to"
    referred_by = "referred_by"
    supersedes = "supersedes"
    superseded_by = "superseded_by"
    promotes_to = "promotes_to"
    feeds = "feeds"
    fed_by = "fed_by"
    blocks = "blocks"
    blocked_by = "blocked_by"
    evidence = "evidence"


class Provenance(str, Enum):
    declared = "declared"
    inferred = "inferred"


class FieldConflict(BaseModel):
    field: str
    agent_index: str
    frontmatter: str


class Node(BaseModel):
    path: str
    title: str | None = None
    kind: Kind | None = None
    level: Level | None = None
    secondary_levels: list[Level] = Field(default_factory=list)
    status: Status | None = None
    search_terms: list[str] = Field(default_factory=list)
    owner: str | None = None
    audience: str | None = None
    last_verified: date | None = None
    stale_since: date | None = None
    provenance: Provenance = Provenance.declared
    line_count: int = 0
    word_count: int = 0
    external_refs: list[str] = Field(default_factory=list)
    headings: list[str] = Field(default_factory=list)
    parse_warnings: list[str] = Field(default_factory=list)
    field_conflicts: list[FieldConflict] = Field(default_factory=list)
    caution: str | None = None


class Edge(BaseModel):
    src: str
    dst: str
    kind: EdgeKind
    source_line: int | None = None
    raw_target: str | None = None
    anchor: str | None = None
    resolved: bool = True
    external: bool = False
