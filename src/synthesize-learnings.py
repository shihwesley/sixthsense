#!/usr/bin/env python3
"""
sixthsense: synthesize-learnings.py
Aggregates score-ranked learnings into a synthesis prompt for LLM processing.

Replaces recency-based selection with quality-score ranking.
Emits 'recalled' signals for learnings cited in synthesis output.
"""

import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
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
CACHE_DIR = CLAUDE_DIR / "cache"
DB_PATH = CACHE_DIR / "learnings.db"
LAST_SYNTHESIS_FILE = CACHE_DIR / "last-synthesis"
SCRIPTS_DIR = Path(__file__).parent

MIN_NEW_LEARNINGS = 5


def get_last_synthesis_time():
    if LAST_SYNTHESIS_FILE.exists():
        try:
            return int(LAST_SYNTHESIS_FILE.read_text().strip())
        except (ValueError, IOError):
            pass
    return 0


def count_new_learnings(conn, since_timestamp):
    cursor = conn.execute(
        "SELECT COUNT(*) FROM learnings WHERE strftime('%s', created_at) > ?",
        (since_timestamp,)
    )
    return cursor.fetchone()[0]


def should_synthesize(conn):
    last_time = get_last_synthesis_time()
    new_count = count_new_learnings(conn, last_time)
    return new_count >= MIN_NEW_LEARNINGS, new_count


def refresh_scores():
    score_script = SCRIPTS_DIR / "score-learnings.py"
    if score_script.exists():
        try:
            subprocess.run(
                [sys.executable, str(score_script)],
                capture_output=True, timeout=30
            )
        except (subprocess.TimeoutExpired, Exception) as e:
            debug_log(f"Score refresh failed: {e}")


def get_top_learnings(conn, limit=20):
    cursor = conn.execute(
        """
        SELECT id, category, content, quality_score, primary_skill
        FROM learnings
        ORDER BY quality_score DESC, created_at DESC
        LIMIT ?
        """,
        (limit,)
    )
    return [
        {"id": r[0], "category": r[1], "content": r[2], "score": r[3], "skill": r[4]}
        for r in cursor.fetchall()
    ]


def aggregate_tool_stats(conn):
    cursor = conn.execute(
        "SELECT tool_name, COUNT(*) FROM tool_failures GROUP BY tool_name ORDER BY COUNT(*) DESC LIMIT 10"
    )
    tool_failures = {r[0]: r[1] for r in cursor.fetchall()}

    cursor = conn.execute("""
        SELECT COUNT(*), SUM(tool_calls), SUM(tool_errors), AVG(assistant_messages)
        FROM session_stats
    """)
    r = cursor.fetchone()
    session_stats = {
        "sessions": r[0] or 0, "total_tool_calls": r[1] or 0,
        "total_tool_errors": r[2] or 0, "avg_assistant_msgs": round(r[3] or 0, 1),
    }
    return {"tool_failures": tool_failures, "session_stats": session_stats}


def format_synthesis_prompt(top_learnings, tool_stats):
    prompt = """You are a helpful assistant generating a markdown document. Your task is to analyze the following data and output ONLY a markdown document in the exact format specified below. Do not include any conversational text, explanations, or meta-commentary - ONLY output the markdown.

Prioritize high-scoring learnings. Score reflects how often this learning has been reinforced and applied across sessions.

# Input Data: Top Learnings (ranked by quality score)
"""

    by_category = {}
    for item in top_learnings:
        cat = item["category"]
        if cat not in by_category:
            by_category[cat] = []
        by_category[cat].append(item)

    for cat, items in by_category.items():
        prompt += f"\n### {cat.upper()}S\n"
        for item in items[:7]:
            skill_tag = f" [{item['skill']}]" if item.get("skill") else ""
            prompt += f"- (score:{item['score']:.1f}{skill_tag}) {item['content'][:150]}\n"

    ss = tool_stats["session_stats"]
    prompt += f"""
## Tool Statistics
- Sessions analyzed: {ss['sessions']}
- Total tool calls: {ss['total_tool_calls']}
- Total tool errors: {ss['total_tool_errors']}
"""

    if tool_stats["tool_failures"]:
        prompt += "\n### Tool Failures by Type\n"
        for tool, count in list(tool_stats["tool_failures"].items())[:5]:
            prompt += f"- {tool}: {count} failures\n"

    prompt += f"""
## Instructions

Analyze the data above and output ONLY the following markdown document. Replace bracketed placeholders with specific, actionable insights based on the data. Output nothing else - no explanations, no conversation.

# Self-Learning Insights

Last updated: {datetime.now().strftime('%Y-%m-%d')}

## Top Patterns
- [3-5 specific patterns from the learnings above, favoring high-score items]

## Common Pitfalls
- [3-5 specific mistakes to avoid, based on gotchas and errors above]

## Workflow Recommendations
- [2-3 specific process improvements based on the pivots and decisions]

## Tool Notes
- [2-3 notes about tool performance based on the tool statistics]
"""
    return prompt


def emit_recalled_signals(conn, top_learnings, synthesis_output):
    if not synthesis_output:
        return 0

    output_lower = synthesis_output.lower()
    recalled = 0

    for item in top_learnings:
        content = item["content"]
        fingerprint = content[:40].lower().strip()
        key_words = [w for w in content.lower().split() if len(w) > 5]

        matched = False
        if fingerprint in output_lower:
            matched = True
        elif len(key_words) >= 2:
            matches = sum(1 for w in key_words[:4] if w in output_lower)
            if matches >= 2:
                matched = True

        if matched:
            try:
                conn.execute(
                    "INSERT INTO learning_signals (learning_id, signal_type, session_id, context) VALUES (?, ?, ?, ?)",
                    (item["id"], "recalled", "synthesis", json.dumps({"source": "synthesis"})),
                )
                recalled += 1
            except Exception as e:
                debug_log(f"Failed to emit recalled signal for #{item['id']}: {e}")

    conn.commit()
    return recalled


def main():
    if not DB_PATH.exists():
        print("No learnings database found", file=sys.stderr)
        sys.exit(1)

    conn = sqlite3.connect(DB_PATH)
    should_run, new_count = should_synthesize(conn)

    if "--force" not in sys.argv and not should_run:
        print(f"Only {new_count} new learnings (threshold: {MIN_NEW_LEARNINGS}). Skipping.", file=sys.stderr)
        sys.exit(0)

    refresh_scores()
    top_learnings = get_top_learnings(conn, limit=20)
    tool_stats = aggregate_tool_stats(conn)
    conn.close()

    if not top_learnings:
        print("No learnings to synthesize", file=sys.stderr)
        sys.exit(0)

    prompt = format_synthesis_prompt(top_learnings, tool_stats)

    if "--prompt-only" in sys.argv:
        print(prompt)
    elif "--stats" in sys.argv:
        print(json.dumps({
            "new_learnings": new_count,
            "total_top": len(top_learnings),
            "categories": list(set(l["category"] for l in top_learnings)),
            "tool_failures": tool_stats["tool_failures"],
            "session_stats": tool_stats["session_stats"],
            "top_scores": [l["score"] for l in top_learnings[:5]],
        }, indent=2))
    elif "--emit-recalled" in sys.argv:
        synthesis_output = sys.stdin.read()
        conn2 = sqlite3.connect(DB_PATH)
        recalled = emit_recalled_signals(conn2, top_learnings, synthesis_output)
        conn2.close()
        print(f"Emitted {recalled} recalled signals", file=sys.stderr)
    else:
        print(prompt)


if __name__ == "__main__":
    main()
