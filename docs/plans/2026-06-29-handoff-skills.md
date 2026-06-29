---
kind: plan
status: active
level: I1
owner: CT
created: 2026-06-29
last_verified: 2026-06-29
---

## Agent Index

- **Kind:** plan
- **Status:** active
- **Read when:** implementing the handoff skills + `docs/handoff/` convention from
  `docs/specs/2026-06-29-handoff-skills-design.md` — task-by-task TDD.
- **Do not read when:** you just want the design rationale (read the spec) or to author one
  handoff by hand (spec §2 template).
- **Search terms:** handoff, create-handoff, pickup-handoff, docgraph handoff CLI, session continuity, implementation plan.
- **Relates to:** `docs/specs/2026-06-29-handoff-skills-design.md`, `src/docgraph/handoff.py`, `src/docgraph/cli.py`, `skills/create-handoff`, `skills/pickup-handoff`.

---

# Handoff Skills Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `create-handoff` + `pickup-handoff` skills and the `docs/handoff/` session-continuity convention defined in `docs/specs/2026-06-29-handoff-skills-design.md`.

**Architecture:** The deterministic, reliability-critical mechanics (active-handoff selection, secret scan, pointer existence-check, predecessor-only retire, prune) live in a unit-tested `docgraph handoff` CLI sub-command group (`src/docgraph/handoff.py`), so the red-team's M2/M3/M5/m1/m2 are guaranteed by tested code, not skill prose. The two SKILL.md files are thin orchestrators that gather session content and call `docgraph handoff …`. The consuming repo (agentic-docs-maintainer) excludes `docs/handoff/**` from the index and gets the first handoff doc.

**Tech Stack:** Python 3.13, typer (CLI), pytest + `typer.testing.CliRunner`, reuse `docgraph.slug.github_slug`. Skills are markdown invoking the `docgraph` CLI (already how the other docgraph skills run).

## Global Constraints

- This is a **refinement of the spec's §5/§6**, which described the mechanics in raw shell; we implement them as a tested CLI group instead. Behavior must match the spec's §2–§7 exactly.
- Timestamps are **UTC, second precision**; filename `<YYYY-MM-DD-HHMMSS>-<slug>.md` is the **single sort key** (spec §2.1, m1).
- Frontmatter values are **quoted**; malformed frontmatter is a **loud error**, never a silent skip (spec §2.2/§6.2, m2).
- Live handoffs use descriptive `kind: handoff` / `status: active`; archived use **valid** `kind: archive` / `status: retired` (spec §4, B1).
- Pointers are **backtick code-spans, never markdown links** (spec §2.4, M4).
- Skills must commit with **scoped `git add <paths>`, never `git add -A`** (spec §5, contested-tree rule).
- New code lives in `src/docgraph/handoff.py` + `tests/test_handoff.py`; CLI wired in `src/docgraph/cli.py` as `app.add_typer(handoff_app, name="handoff")`.
- Run tests with `uv run pytest`.

## File Structure
- Create `src/docgraph/handoff.py` — pure functions + dataclasses (no I/O side effects except the explicit move/delete helpers).
- Modify `src/docgraph/cli.py` — add `handoff_app` typer group + `add_typer`.
- Create `tests/test_handoff.py` — unit + CLI tests.
- Create `skills/create-handoff/SKILL.md`, `skills/pickup-handoff/SKILL.md`.
- Modify `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docgraph.toml` — add `exclude = ["docs/handoff/**"]`.
- Create `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docs/handoff/<ts>-cleanup-next-wave.md` — the first handoff.

---

### Task 1: Timestamped filename + frontmatter reader

**Files:**
- Create: `src/docgraph/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Produces: `handoff_filename(slug: str, now: datetime) -> str`; `read_frontmatter(text: str) -> dict[str, str]`; `class HandoffError(Exception)`.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_handoff.py
from __future__ import annotations
from datetime import datetime, timezone
import pytest
from docgraph.handoff import handoff_filename, read_frontmatter, HandoffError

def test_handoff_filename_is_utc_sortable():
    now = datetime(2026, 6, 29, 14, 30, 5, tzinfo=timezone.utc)
    assert handoff_filename("Cleanup Next Wave!", now) == "2026-06-29-143005-cleanup-next-wave.md"

def test_read_frontmatter_strips_quotes():
    text = '---\nkind: handoff\nstatus: "active"\nsupersedes: ""\n---\n\n# H\n'
    fm = read_frontmatter(text)
    assert fm["kind"] == "handoff" and fm["status"] == "active" and fm["supersedes"] == ""

def test_read_frontmatter_loud_on_malformed():
    with pytest.raises(HandoffError):
        read_frontmatter("# no frontmatter here\n")
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -q`
Expected: FAIL (ModuleNotFoundError: docgraph.handoff)

- [ ] **Step 3: Write minimal implementation**
```python
# src/docgraph/handoff.py
from __future__ import annotations
from datetime import datetime
from docgraph.slug import github_slug

class HandoffError(Exception): ...

def handoff_filename(slug: str, now: datetime) -> str:
    return f"{now.strftime('%Y-%m-%d-%H%M%S')}-{github_slug(slug)}.md"

def read_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise HandoffError("missing frontmatter block")
    end = text.find("\n---", 4)
    if end == -1:
        raise HandoffError("unterminated frontmatter block")
    out: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise HandoffError(f"malformed frontmatter line: {line!r}")
        key, _, val = line.partition(":")
        out[key.strip()] = val.strip().strip('"')
    return out
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/handoff.py tests/test_handoff.py
git commit -m "feat(handoff): UTC-sortable filename + strict frontmatter reader"
```

---

### Task 2: Select the active handoff

**Files:**
- Modify: `src/docgraph/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Consumes: `read_frontmatter`, `HandoffError`.
- Produces: `@dataclass SelectResult(selected: Path | None, others: list[Path], malformed: list[Path])`; `select_active(handoff_dir: Path) -> SelectResult`.

- [ ] **Step 1: Write the failing test**
```python
from pathlib import Path
from docgraph.handoff import select_active

def _w(p: Path, status: str):
    p.write_text(f'---\nkind: handoff\nstatus: "{status}"\n---\n\n# H\n')

def test_select_active_picks_newest_by_filename(tmp_path: Path):
    _w(tmp_path / "2026-06-29-100000-a.md", "active")
    _w(tmp_path / "2026-06-29-110000-b.md", "active")
    _w(tmp_path / "2026-06-29-090000-c.md", "retired")
    res = select_active(tmp_path)
    assert res.selected.name == "2026-06-29-110000-b.md"
    assert [p.name for p in res.others] == ["2026-06-29-100000-a.md"]

def test_select_active_reports_malformed(tmp_path: Path):
    (tmp_path / "2026-06-29-120000-bad.md").write_text("no frontmatter\n")
    res = select_active(tmp_path)
    assert res.selected is None and res.malformed[0].name == "2026-06-29-120000-bad.md"

def test_select_active_empty_dir(tmp_path: Path):
    res = select_active(tmp_path)
    assert res.selected is None and res.others == [] and res.malformed == []
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -k select_active -q`
Expected: FAIL (ImportError: select_active)

- [ ] **Step 3: Write minimal implementation**
```python
# add to src/docgraph/handoff.py
import dataclasses
from pathlib import Path

@dataclasses.dataclass
class SelectResult:
    selected: Path | None
    others: list[Path]
    malformed: list[Path]

def select_active(handoff_dir: Path) -> SelectResult:
    active: list[Path] = []
    malformed: list[Path] = []
    for p in sorted(handoff_dir.glob("*.md")):  # filename = sort key
        try:
            fm = read_frontmatter(p.read_text())
        except HandoffError:
            malformed.append(p)
            continue
        if fm.get("status") == "active":
            active.append(p)
    if not active:
        return SelectResult(None, [], malformed)
    return SelectResult(active[-1], active[:-1], malformed)  # newest last
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -k select_active -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/handoff.py tests/test_handoff.py
git commit -m "feat(handoff): select_active (newest by filename, reports others+malformed)"
```

---

### Task 3: Extract + existence-check `## Pointers`

**Files:**
- Modify: `src/docgraph/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Produces: `extract_pointers(text: str) -> list[str]`; `missing_pointers(pointers: list[str], root: Path) -> list[str]`.

- [ ] **Step 1: Write the failing test**
```python
from docgraph.handoff import extract_pointers, missing_pointers

POINTERS_DOC = (
    "# H\n\n## Current state\n`not_a_pointer.py` here\n\n"
    "## Pointers\n- `series_engine/x.py`\n- `docs/specs/y.md` and `z/w.md`\n\n"
    "## Resume steps\n1. go\n"
)

def test_extract_pointers_only_from_pointers_section():
    got = extract_pointers(POINTERS_DOC)
    assert got == ["series_engine/x.py", "docs/specs/y.md", "z/w.md"]

def test_extract_pointers_ignores_dotted_non_paths():
    doc = "## Pointers\n- pinned at `v1.0.0` see `docs/x.md`\n"
    assert extract_pointers(doc) == ["docs/x.md"]  # version string excluded

def test_missing_pointers(tmp_path):
    (tmp_path / "exists.py").write_text("x")
    assert missing_pointers(["exists.py", "gone.py"], tmp_path) == ["gone.py"]
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -k pointers -q`
Expected: FAIL (ImportError)

- [ ] **Step 3: Write minimal implementation**
```python
# add to src/docgraph/handoff.py
import re
_BACKTICK = re.compile(r"`([^`]+)`")
# a path-ish span: no spaces, and either contains a "/" or ends in a known
# doc/code extension (so version strings like `v1.0.0` are NOT treated as paths)
_NOSPACE = re.compile(r"^[\w./-]+$")
_EXT = re.compile(r"\.(md|py|toml|ya?ml|json|txt|sh|js|ts|tsx|rs|go|cfg|ini)$")

def _is_pointer(span: str) -> bool:
    return bool(_NOSPACE.match(span)) and ("/" in span or bool(_EXT.search(span)))

def extract_pointers(text: str) -> list[str]:
    out: list[str] = []
    in_section = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_section = line.strip().lower() == "## pointers"
            continue
        if in_section:
            out.extend(m for m in _BACKTICK.findall(line) if _is_pointer(m))
    return out

def missing_pointers(pointers: list[str], root: Path) -> list[str]:
    return [p for p in pointers if not (root / p).exists()]
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -k pointers -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/handoff.py tests/test_handoff.py
git commit -m "feat(handoff): pointer extraction + existence check (the real drift signal)"
```

---

### Task 4: Secret scan gate

**Files:**
- Modify: `src/docgraph/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Produces: `@dataclass SecretHit(line_no: int, label: str, snippet: str)`; `scan_secrets(text: str) -> list[SecretHit]`.

- [ ] **Step 1: Write the failing test**
```python
from docgraph.handoff import scan_secrets

def test_scan_secrets_flags_common_tokens():
    text = (
        "line ok\n"
        "AWS_SECRET=AKIAIOSFODNN7EXAMPLE\n"
        'curl -H "Authorization: Bearer sk-ant-api03-AbC123"\n'
        "-----BEGIN PRIVATE KEY-----\n"
    )
    hits = scan_secrets(text)
    labels = {h.label for h in hits}
    assert {"aws-access-key", "bearer-token", "private-key"} <= labels

def test_scan_secrets_clean():
    assert scan_secrets("just prose and `code/paths.py`\n") == []
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -k secrets -q`
Expected: FAIL (ImportError)

- [ ] **Step 3: Write minimal implementation**
```python
# add to src/docgraph/handoff.py
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("bearer-token", re.compile(r"(?i)authorization:\s*bearer\s+\S+")),
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9-]{8,}")),
    ("openai-key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("generic-secret", re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{16,}")),
]

@dataclasses.dataclass
class SecretHit:
    line_no: int
    label: str
    snippet: str

def scan_secrets(text: str) -> list[SecretHit]:
    hits: list[SecretHit] = []
    for i, line in enumerate(text.splitlines(), start=1):
        for label, pat in _SECRET_PATTERNS:
            if pat.search(line):
                hits.append(SecretHit(i, label, line.strip()[:80]))
    return hits
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -k secrets -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/handoff.py tests/test_handoff.py
git commit -m "feat(handoff): secret-scan gate (regex; gitleaks-optional later)"
```

---

### Task 5: Retire predecessor + prune archive

**Files:**
- Modify: `src/docgraph/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Consumes: `read_frontmatter`.
- Produces: `retire_handoff(predecessor: Path, successor_name: str, archive_dir: Path, now: datetime) -> Path`; `prune_archive(archive_dir: Path, keep: int) -> list[Path]`.

- [ ] **Step 1: Write the failing test**
```python
from datetime import datetime, timezone
from docgraph.handoff import retire_handoff, prune_archive

def test_retire_rewrites_to_archive_kind(tmp_path):
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text('---\nkind: handoff\nstatus: "active"\nlevel: "I2"\nowner: "DOCS"\ncreated: "2026-06-28"\n---\n\n# Handoff — A\nbody\n')
    arch = tmp_path / "_archive"
    out = retire_handoff(src, "2026-06-29-110000-b.md", arch, datetime(2026,6,29,11,0,0,tzinfo=timezone.utc))
    assert out.parent == arch and not src.exists()
    fm = read_frontmatter(out.read_text())
    assert fm["kind"] == "archive" and fm["status"] == "retired"
    assert fm["owner"] == "DOCS" and fm["level"] == "I2" and fm["created"] == "2026-06-28"  # preserved
    assert "superseded by" in out.read_text() and "2026-06-29-110000-b.md" in out.read_text()

def test_retire_idempotent_if_already_archived(tmp_path):
    arch = tmp_path / "_archive"; arch.mkdir()
    already = arch / "2026-06-29-100000-a.md"; already.write_text("x")
    missing = tmp_path / "2026-06-29-100000-a.md"  # not in live dir
    assert retire_handoff(missing, "succ.md", arch, datetime(2026,6,29,tzinfo=timezone.utc)) == already

def test_prune_keeps_newest_n(tmp_path):
    arch = tmp_path / "_archive"; arch.mkdir()
    for h in ("08", "09", "10"):
        (arch / f"2026-06-29-{h}0000-x.md").write_text("x")
    deleted = prune_archive(arch, keep=2)
    assert [p.name for p in deleted] == ["2026-06-29-080000-x.md"]
    assert sorted(p.name for p in arch.glob("*.md")) == ["2026-06-29-090000-x.md","2026-06-29-100000-x.md"]
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -k "retire or prune" -q`
Expected: FAIL (ImportError)

- [ ] **Step 3: Write minimal implementation**
```python
# add to src/docgraph/handoff.py
import shutil

def retire_handoff(predecessor: Path, successor_name: str, archive_dir: Path, now: datetime) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    dest = archive_dir / predecessor.name
    if not predecessor.exists():
        return dest  # idempotent: already archived (or nothing to do)
    body = predecessor.read_text()
    fm = read_frontmatter(body)  # preserve the predecessor's own owner/level/created (portability, m5)
    end = body.find("\n---", 4)
    after = body[end + 4 :] if body.startswith("---\n") and end != -1 else "\n" + body
    today = now.strftime("%Y-%m-%d")
    level, owner = fm.get("level", ""), fm.get("owner", "")
    header = (
        "---\nkind: archive\nstatus: retired\n"
        + (f'level: "{level}"\n' if level else "")
        + (f'owner: "{owner}"\n' if owner else "")
        + f'created: "{fm.get("created", today)}"\nlast_verified: "{today}"\n---\n\n'
        f"> **Retired — superseded by `docs/handoff/{successor_name}`.**\n"
    )
    dest.write_text(header + after)
    predecessor.unlink()
    return dest

def prune_archive(archive_dir: Path, keep: int) -> list[Path]:
    if not archive_dir.exists():
        return []
    files = sorted(archive_dir.glob("*.md"))  # oldest first
    to_delete = files[:-keep] if keep > 0 else files
    for p in to_delete:
        p.unlink()
    return to_delete
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -k "retire or prune" -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/handoff.py tests/test_handoff.py
git commit -m "feat(handoff): retire predecessor -> archive (kind:archive) + prune"
```

---

### Task 6: Wire the `docgraph handoff` CLI group

**Files:**
- Modify: `src/docgraph/cli.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Consumes: everything in `handoff.py`.
- Produces CLI: `docgraph handoff {name,active,check-pointers,scan,retire,prune}`. `active`/`check-pointers`/`scan` exit non-zero on guard conditions so skills can branch on `$?`.

- [ ] **Step 1: Write the failing test**
```python
from typer.testing import CliRunner
from docgraph.cli import app
runner = CliRunner()

def test_cli_handoff_active_json(tmp_path):
    (tmp_path / "2026-06-29-100000-a.md").write_text('---\nkind: handoff\nstatus: "active"\n---\n# H\n')
    r = runner.invoke(app, ["handoff", "active", "--dir", str(tmp_path), "--json"])
    assert r.exit_code == 0 and "2026-06-29-100000-a.md" in r.stdout

def test_cli_handoff_scan_nonzero_on_secret(tmp_path):
    f = tmp_path / "h.md"; f.write_text("Authorization: Bearer sk-ant-api03-XXXXXXXX\n")
    r = runner.invoke(app, ["handoff", "scan", str(f)])
    assert r.exit_code == 1 and "bearer-token" in r.stdout
```

- [ ] **Step 2: Run test to verify it fails**
Run: `uv run pytest tests/test_handoff.py -k cli_handoff -q`
Expected: FAIL (no such command "handoff")

- [ ] **Step 3: Write minimal implementation**
Add near the other `add_typer` calls (`cli.py:49-55`):
```python
handoff_app = typer.Typer(help="Session-continuity handoff docs (docs/handoff/).")
app.add_typer(handoff_app, name="handoff")
```
Add command functions (end of `cli.py`), importing the module at top (`from docgraph import handoff as _ho`) and `from datetime import datetime, timezone`:
```python
@handoff_app.command("name")
def _ho_name(slug: str) -> None:
    print(_ho.handoff_filename(slug, datetime.now(timezone.utc)))

@handoff_app.command("active")
def _ho_active(dir: str = "docs/handoff", json: bool = False) -> None:
    res = _ho.select_active(Path(dir))
    if json:
        print(_json.dumps({
            "selected": res.selected.as_posix() if res.selected else None,
            "others": [p.as_posix() for p in res.others],
            "malformed": [p.as_posix() for p in res.malformed],
        }))
    elif res.selected:
        print(res.selected.as_posix())
    if res.malformed:
        raise typer.Exit(3)
    if len(res.others) >= 1:
        raise typer.Exit(2)  # >1 active: skill must --force

@handoff_app.command("check-pointers")
def _ho_check_pointers(file: str, root: str = ".") -> None:
    missing = _ho.missing_pointers(_ho.extract_pointers(Path(file).read_text()), Path(root))
    for m in missing:
        print(f"MISSING {m}")
    if missing:
        raise typer.Exit(1)

@handoff_app.command("scan")
def _ho_scan(file: str) -> None:
    hits = _ho.scan_secrets(Path(file).read_text())
    for h in hits:
        print(f"{h.line_no}: {h.label}: {h.snippet}")
    if hits:
        raise typer.Exit(1)

@handoff_app.command("retire")
def _ho_retire(predecessor: str, successor: str, archive_dir: str = "docs/_archive/handoff") -> None:
    out = _ho.retire_handoff(Path(predecessor), successor, Path(archive_dir), datetime.now(timezone.utc))
    print(out.as_posix())

@handoff_app.command("prune")
def _ho_prune(archive_dir: str = "docs/_archive/handoff", keep: int = 20) -> None:
    for p in _ho.prune_archive(Path(archive_dir), keep):
        print(f"PRUNED {p.as_posix()}")
```

- [ ] **Step 4: Run test to verify it passes**
Run: `uv run pytest tests/test_handoff.py -q`
Expected: PASS (all)

- [ ] **Step 5: Commit**
```bash
git add src/docgraph/cli.py tests/test_handoff.py
git commit -m "feat(handoff): docgraph handoff CLI group (name/active/check-pointers/scan/retire/prune)"
```

---

### Task 7: `create-handoff` skill

**Files:**
- Create: `skills/create-handoff/SKILL.md`

**Interfaces:** Consumes the `docgraph handoff` CLI (Task 6).

- [ ] **Step 1: Write the skill**
```markdown
---
name: create-handoff
description: >
  Use at the END of a work session to write a session-continuity handoff for the
  next session — captures goal/done/not-done/failed-approaches/decisions/state/
  pointers/resume-steps into docs/handoff/, retires the prior handoff, and prunes
  old ones. Use when wrapping up, hitting a context limit, or switching agents.
---

# create-handoff

Write a handoff per `docs/specs/2026-06-29-handoff-skills-design.md` (§2 template, §5 algorithm).

**Precondition:** run from the repo root — all `docs/handoff/...` paths are repo-root-relative.

## Steps
1. **Guard:** `docgraph handoff active --dir docs/handoff --json`. Exit code 2 = more than
   one active handoff (parallel session) — STOP and ask the user before continuing.
2. **Compose** the handoff body using the §2.3 template. Rules: pointers are BACKTICK paths,
   never `](links)`; reference, don't duplicate; env var NAMES only, never values.
3. **Name it:** `name=$(docgraph handoff name "<short title>")` → writes to `docs/handoff/$name`.
   Frontmatter: `kind: handoff`, `status: "active"`, quoted `created`/`created_at` (UTC),
   `owner`, `branch`, `base_commit=$(git rev-parse HEAD)`, `supersedes` = the prior active
   handoff filename from step 1 (or "").
4. **Secret-scan gate:** `docgraph handoff scan docs/handoff/$name`. Non-zero = a secret was
   detected — REDACT the reported line and re-run. Do not proceed until clean. (The scan is
   intentionally conservative: a flagged line that is genuinely not a secret should be reworded,
   not bypassed — e.g. avoid `token: <long-value>`-shaped prose.)
5. **Retire the predecessor** (if step 1 named one) — `successor` is a POSITIONAL arg, not an
   option: `docgraph handoff retire docs/handoff/<prior> "$name"`. (`retire` unlinks the old
   file from `docs/handoff/` and writes the archived copy.)
6. **Prune:** `docgraph handoff prune --keep 20`.
7. **Land it:** stage the handoff DIRS as pathspecs — this captures BOTH the new file AND the
   predecessor's deletion from step 5. (Staging only `$name` would leave the old `active`
   handoff in HEAD, so the next session sees TWO active handoffs — the bug this avoids.) Never
   `git add -A`:
   `git add docs/handoff/ docs/_archive/handoff/ && git commit -m "docs(handoff): <title>"`.
   Commit on the branch the next session checks out; push if it pulls. (Pickup is
   filesystem-based; an uncommitted handoff is visible only in the SAME tree, never across worktrees.)
8. Report the new handoff path.
```

- [ ] **Step 2: Verify (no pytest — manual scenario)**
Run, in a scratch git repo with `docs/handoff/` empty:
```bash
docgraph handoff name "Test Topic"   # expect docs/handoff/<utc-ts>-test-topic.md
```
Expected: prints a `docs/handoff/...-test-topic.md` name. Confirm SKILL.md has valid frontmatter (`name`, `description`) and references only real `docgraph handoff` subcommands.

- [ ] **Step 3: Commit**
```bash
git add skills/create-handoff/SKILL.md
git commit -m "feat(skill): create-handoff"
```

---

### Task 8: `pickup-handoff` skill

**Files:**
- Create: `skills/pickup-handoff/SKILL.md`

**Interfaces:** Consumes `docgraph handoff active` + `check-pointers` (Task 6) + `git`.

- [ ] **Step 1: Write the skill**
```markdown
---
name: pickup-handoff
description: >
  Use at the START of a session to resume prior work from the most recent open
  handoff in docs/handoff/ — reads it, checks what changed in the repo since it
  was written (commit drift + moved/deleted pointers), summarizes, and continues.
  Use when told to "pick up", "resume", or "continue where we left off".
---

# pickup-handoff

Resume per `docs/specs/2026-06-29-handoff-skills-design.md` (§6).

**Precondition:** run from the repo root — `docs/handoff/...` paths are repo-root-relative.

## Steps
1. **Select:** `docgraph handoff active --dir docs/handoff --json`.
   - empty `selected` → tell the user no open handoff; offer the newest in
     `docs/_archive/handoff/` as history.
   - exit code 3 (malformed) → surface the malformed file loudly; do not silently skip.
   - exit code 2 (>1 active) → pick the printed `selected`, warn about `others`.
2. **Read** the selected handoff in full.
3. **Drift — commits:** extract the anchor, stripping the key AND the quotes (don't hand-wave —
   a quoted sha makes `git` fail and silently disables this check):
   `base=$(grep '^base_commit:' <file> | sed -E 's/^base_commit:[[:space:]]*"?//; s/"?[[:space:]]*$//')`.
   If `git rev-parse HEAD` != "$base": run `git log --oneline "$base"..HEAD` and
   `git diff --stat "$base"..HEAD`. If `git cat-file -e "$base^{commit}"` fails
   (rebased/squashed/shallow), warn the anchor is unreachable and skip the diff.
4. **Drift — pointers:** `docgraph handoff check-pointers <file>`. Any `MISSING …` lines mean a
   `## Pointers` target moved/was deleted — report them (this is the validation backticks skip).
5. **Summarize** Goal / Current state / Resume steps + the commit delta + any missing pointers.
6. **Continue** the work, invoking the skills the handoff's Resume steps name. Do NOT change the
   handoff's status — it stays `active` until a successor is written via `create-handoff`.
```

- [ ] **Step 2: Verify (manual scenario)**
In a scratch repo: write one `status: active` handoff with a `## Pointers` listing one real and one missing path; run `docgraph handoff active --dir docs/handoff` (expect the file) and `docgraph handoff check-pointers <file>` (expect one `MISSING`).
Expected: both behave as above; SKILL.md frontmatter valid; references only real subcommands.

- [ ] **Step 3: Commit**
```bash
git add skills/pickup-handoff/SKILL.md
git commit -m "feat(skill): pickup-handoff"
```

---

### Task 9: Verify build wiring (CLI via wheel, skills via plugin build) — NO dist commit

The wheel and the plugin are **two different artifacts**: `uv build` (`make build`) packages
only `src/docgraph` (per `pyproject.toml [tool.hatch.build.targets.wheel] packages=["src/docgraph"]`)
— so it carries the `handoff` CLI but **no skills**. Skills are staged into the plugin by
`scripts/build_plugin.py` (`_copy_skills`) via `make build-plugins-local`. `dist/` is
**gitignored** (`.gitignore`), so there is **nothing to commit** here — the skills/CLI were
already committed as source in Tasks 1–8.

**Files:** none committed.

- [ ] **Step 1: Verify the CLI ships in the wheel**
Run: `make build && uvx --from dist/docgraph_mcp-*.whl docgraph handoff --help`
Expected: lists `name`, `active`, `check-pointers`, `scan`, `retire`, `prune`.

- [ ] **Step 2: Verify the skills ship in the plugin build**
Run: `make build-plugins-local`
Then: `ls dist/claude-local/plugins/docgraph/skills/create-handoff/SKILL.md dist/claude-local/plugins/docgraph/skills/pickup-handoff/SKILL.md`
Expected: both SKILL.md present.

- [ ] **Step 3: No commit** — `dist/` is gitignored; nothing to add.

---

### Task 10: agentic-docs-maintainer — exclude live handoffs + first handoff doc

**Files:**
- Modify: `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docgraph.toml`
- Create: `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docs/handoff/<ts>-cleanup-next-wave.md`

**Interfaces:** Consumes the shipped `docgraph handoff` CLI.

- [ ] **Step 1: Add the exclude rule**
In `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docgraph.toml`, add (the file currently has no `exclude` key):
```toml
exclude = ["docs/handoff/**"]
```
Do NOT exclude `docs/_archive/` — archived handoffs stay searchable.

- [ ] **Step 2: Write the first handoff (the cleanup-next-wave prompt)**
(Task 10 runs against agentic-docs-maintainer; the wheel lives in docgraph-mcp, so use its absolute path —
or the installed `docgraph` CLI if the plugin is installed.)
`name=$(uvx --from /workspaces/agentic-docs-maintainer/docgraph-mcp/dist/docgraph_mcp-*.whl docgraph handoff name "cleanup next wave")`. Author the §2.3 template
in `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docs/handoff/$name` with `status: "active"`, `base_commit=$(git -C /workspaces/agentic-docs-maintainer/agentic-docs-maintainer rev-parse HEAD)`, and a `## Goal` = the next docgraph cleanup pass (the residual accepted folder-link danglers + any new debt), with backtick `## Pointers` to `docs/context/current-state.md`, `docs/context/intent-map.md`, and `docs/process/2026-06-27-research-docs-cleanup-playbook.md`.

- [ ] **Step 3: Verify excluded + pickup-able**
Run:
```bash
W=/workspaces/agentic-docs-maintainer/docgraph-mcp/dist/docgraph_mcp-*.whl
uvx --from $W docgraph check --repo /workspaces/agentic-docs-maintainer/agentic-docs-maintainer --json | python3 -c "import sys,json;print('handoff nodes:',[i for i in json.load(sys.stdin)['issues'] if 'docs/handoff/' in i['path']] or 'none (excluded) ✓')"
uvx --from $W docgraph handoff active --dir /workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docs/handoff
uvx --from $W docgraph handoff scan /workspaces/agentic-docs-maintainer/agentic-docs-maintainer/docs/handoff/$name
```
Expected: no docgraph findings reference `docs/handoff/` (excluded); `active` prints the new handoff; `scan` exits 0 (clean).

- [ ] **Step 4: Commit (agentic-docs-maintainer, scoped paths only)**
```bash
git -C /workspaces/agentic-docs-maintainer/agentic-docs-maintainer add docgraph.toml docs/handoff/$name
git -C /workspaces/agentic-docs-maintainer/agentic-docs-maintainer commit -m "docs(handoff): adopt handoff convention + first cleanup handoff"
```

---

## Notes for the executor
- Two repos: Tasks 1–9 in `docgraph-mcp`; Task 10 in `agentic-docs-maintainer`. Commit per-repo.
- `agentic-docs-maintainer`'s primary tree may be contested — if so, do Task 10 from an isolated worktree and use scoped `git add` (never `-A`).
- The spec's `## Adversarial Review` is the source of truth for *why* each guard exists; keep behavior aligned with it.

## Plan red-team (2026-06-29, verified against the real repo)

An independent reviewer executed the plan's own code/CLI against `docgraph 0.5.4`. Findings and
their resolution (all folded into the tasks above):

- **BLOCKER B-1 — build/ship step was wrong.** The wheel (`uv build`,
  `packages=["src/docgraph"]`) carries the CLI but **no skills**; skills ship via
  `scripts/build_plugin.py` (`make build-plugins-local`), and `dist/` is **gitignored** so
  `git add dist` is impossible. **Fixed:** Task 9 rewritten — verify CLI via wheel, skills via
  plugin build; no dist commit.
- **MAJOR M-1 — `retire --successor` is wrong;** the CLI defines `successor` as positional.
  **Fixed:** Task 7 step 5 → `docgraph handoff retire docs/handoff/<prior> "$name"`.
- **MAJOR M-2 — predecessor deletion never staged.** `retire_handoff` `unlink()`s the old file;
  `git add docs/handoff/$name` doesn't stage that deletion, so HEAD keeps the old `active`
  handoff → two-active bug (defeats M1/M2). **Fixed:** Task 7 step 7 stages the `docs/handoff/`
  dir pathspec (still scoped, never `-A`). Spec §5.9 corrected to match.
- **MINOR m-2 — pointer extraction false-positive** on `v1.0.0`-style spans. **Fixed:** Task 3
  requires a `/` or a known file extension; added a test.
- **MINOR m-4 — base_commit parse hand-waved** (quoted sha silently disables drift). **Fixed:**
  Task 8 step 3 gives the explicit quote-stripping `sed`.
- **MINOR m-5 — `retire_handoff` hardcoded `owner: CT`/`level: I1`** (wrong for a generic plugin).
  **Fixed:** Task 5 preserves the predecessor's own `owner`/`level`/`created`.
- **MINOR m-6 — skills assume CWD = repo root.** **Fixed:** preconditions added to both skills.
- m-1 (`generic-secret` could flag `token: <long>` prose) noted in Task 7 step 4; m-3 (CRLF
  loud-fails) accepted (LF-authored on Linux).

Verified NON-issues (kept as-is): `github_slug("Cleanup Next Wave!")` == `cleanup-next-wave`;
`docgraph check --repo` is valid; `CliRunner` captures `print()` + `typer.Exit` codes; hyphenated
`check-pointers` registers; no import collisions in `cli.py`; tests are `tmp_path`-isolated;
`prune_archive` slicing correct at the keep=0/len boundaries.
