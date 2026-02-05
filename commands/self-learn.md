---
name: self-learn
description: Trigger sixthsense self-learning pipeline — score, synthesize, and backport learnings
user-invocable: true
allowed-tools: ["Bash"]
---

# Self-Learn

Trigger the sixthsense self-learning pipeline manually.

## Commands

### `/self-learn` or `/self-learn run`
Force a full pipeline run (score → synthesize → backport):

```bash
bash .claude/scripts/self-learn.sh --force
```

### `/self-learn dry-run`
Preview what synthesis would produce without calling the LLM:

```bash
bash .claude/scripts/self-learn.sh --dry-run --force
```

### `/self-learn top`
Show the top 10 learnings ranked by quality score:

```bash
python3 .claude/scripts/score-learnings.py --top 10
```

### `/self-learn backport`
Preview what learnings would be backported to skill files:

```bash
python3 .claude/scripts/backport-learnings.py --dry-run
```

### `/self-learn stats`
Show learning statistics and signal distribution:

```bash
python3 .claude/scripts/synthesize-learnings.py --stats --force
```

### `/self-learn migrate`
Run one-time migration on existing learnings (adds signals, cleans fragments, deduplicates):

```bash
python3 .claude/hooks/extract-learnings.py --migrate
```
