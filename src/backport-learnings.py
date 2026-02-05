#!/usr/bin/env python3
"""
sixthsense: backport-learnings.py
Auto-routes high-scoring learnings to skill files and CLAUDE.md.

When a learning accumulates enough signal (score >= threshold), it graduates
from the DB to the relevant skill file — becoming permanent agent knowledge.

Usage:
  backport-learnings.py              # Run backport
  backport-learnings.py --dry-run    # Preview what would be backported
  backport-learnings.py --threshold 6  # Custom score threshold (default: 6)
"""

import fcntl
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def debug_log(msg):
    """Log to stderr when SIXTHSENSE_DEBUG is set."""
    if os.environ.get("SIXTHSENSE_DEBUG"):
        print(f"[sixthsense] {msg}", file=sys.stderr)


def get_claude_dir():
    if os.environ.get("SIXTHSENSE_DIR"):
        return Path(os.environ["SIXTHSENSE_DIR"])
    p = Path.cwd()
    while p != p.parent:
        if (p / ".claude").is_dir():
            return p / ".claude"
        p = p.parent
    return Path.home() / ".claude"


CLAUDE_DIR = get_claude_dir()
DB_PATH = CLAUDE_DIR / "cache" / "learnings.db"

DEFAULT_THRESHOLD = 6.0
GENERIC_THRESHOLD = 8.0
BACKPORT_CATEGORIES = {"gotcha", "learning"}
MIN_CONTENT_LENGTH = 50

SECTION_HEADER = "## Auto-Learned Notes\n<!-- sixthsense:section — auto-managed, do not edit above this line -->"
CLAUDE_MD_SECTION_HEADER = "## Auto-Learned\n<!-- sixthsense:section — auto-managed, do not edit above this line -->"


def find_project_claude_md():
    """Find the project-level CLAUDE.md."""
    p = Path.cwd()
    while p != p.parent:
        candidate = p / "CLAUDE.md"
        if candidate.exists():
            return candidate
        p = p.parent
    return None


def find_skill_file(skill_name):
    candidates = [
        CLAUDE_DIR / "skills" / f"{skill_name}.md",
        CLAUDE_DIR / "skills" / skill_name / "SKILL.md",
        CLAUDE_DIR / "commands" / f"{skill_name}.md",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def format_backport_block(learning_id, content, score):
    date = datetime.now().strftime("%Y-%m-%d")
    return f"""
<!-- sixthsense:backport:start id=learning_{learning_id} score={score:.1f} date={date} -->
> **Learned:** {content}
<!-- sixthsense:backport:end -->"""


def is_already_backported_in_file(file_path, learning_id):
    if not file_path.exists():
        return False
    return f"id=learning_{learning_id}" in file_path.read_text()


def append_to_file(file_path, backport_block, section_header, learning_id=None):
    """Atomic check-and-append with file locking to prevent TOCTOU races."""
    with open(file_path, "r+") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            content = fd.read()
            if learning_id and f"id=learning_{learning_id}" in content:
                return False  # Already backported (race-safe check)
            if "<!-- sixthsense:section" in content:
                content = content.rstrip() + "\n" + backport_block + "\n"
            else:
                content = content.rstrip() + "\n\n" + section_header + "\n" + backport_block + "\n"
            fd.seek(0)
            fd.write(content)
            fd.truncate()
            return True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)


def get_candidates(conn, threshold):
    return conn.execute(
        """
        SELECT id, category, content, quality_score, primary_skill
        FROM learnings
        WHERE quality_score >= ? AND backported = 0
          AND category IN (?, ?) AND length(content) >= ?
        ORDER BY quality_score DESC
        """,
        (threshold, "gotcha", "learning", MIN_CONTENT_LENGTH),
    ).fetchall()


def emit_signal(conn, learning_id, signal_type, context=None):
    ctx_json = json.dumps(context) if context else None
    try:
        conn.execute(
            "INSERT INTO learning_signals (learning_id, signal_type, session_id, context) VALUES (?, ?, ?, ?)",
            (learning_id, signal_type, "backport", ctx_json),
        )
    except Exception as e:
        debug_log(f"Failed to emit signal for learning {learning_id}: {e}")


def main():
    if not DB_PATH.exists():
        print("No learnings database found", file=sys.stderr)
        sys.exit(1)

    dry_run = "--dry-run" in sys.argv
    threshold = DEFAULT_THRESHOLD
    for i, arg in enumerate(sys.argv):
        if arg == "--threshold" and i + 1 < len(sys.argv):
            threshold = float(sys.argv[i + 1])

    conn = sqlite3.connect(DB_PATH)
    candidates = get_candidates(conn, min(threshold, GENERIC_THRESHOLD))

    if not candidates:
        print("No backport candidates found", file=sys.stderr)
        conn.close()
        return

    claude_md = find_project_claude_md()
    backported = 0
    skipped = 0

    for row in candidates:
        learning_id, category, content, score, primary_skill = row

        if primary_skill:
            if score < threshold:
                continue
            target_file = find_skill_file(primary_skill)
            if not target_file:
                skipped += 1
                continue
            target_label = str(target_file.relative_to(CLAUDE_DIR))
            section_hdr = SECTION_HEADER
        else:
            if score < GENERIC_THRESHOLD:
                continue
            if not claude_md:
                skipped += 1
                continue
            target_file = claude_md
            target_label = "CLAUDE.md"
            section_hdr = CLAUDE_MD_SECTION_HEADER

        if is_already_backported_in_file(target_file, learning_id):
            conn.execute("UPDATE learnings SET backported = 1 WHERE id = ?", (learning_id,))
            continue

        block = format_backport_block(learning_id, content, score)

        if dry_run:
            print(f"  Would backport #{learning_id} (score={score:.1f}) -> {target_label}")
            print(f"    [{category}] {content[:100]}")
            print()
            continue

        try:
            if not append_to_file(target_file, block, section_hdr, learning_id=learning_id):
                # Race-safe: another process already backported this
                conn.execute("UPDATE learnings SET backported = 1 WHERE id = ?", (learning_id,))
                continue

            conn.execute(
                "INSERT INTO backport_log (learning_id, target_file, content_added, score_at_backport) VALUES (?, ?, ?, ?)",
                (learning_id, str(target_file), block, score),
            )
            conn.execute("UPDATE learnings SET backported = 1 WHERE id = ?", (learning_id,))
            emit_signal(conn, learning_id, "applied", {"target": str(target_file)})
            backported += 1
            print(f"  Backported #{learning_id} -> {target_label}", file=sys.stderr)

        except Exception as e:
            print(f"  Error backporting #{learning_id}: {e}", file=sys.stderr)
            skipped += 1

    conn.commit()
    conn.close()

    if dry_run:
        print(f"Dry run: {len(candidates)} candidates evaluated")
    else:
        print(f"Backported: {backported}, Skipped: {skipped}", file=sys.stderr)


if __name__ == "__main__":
    main()
