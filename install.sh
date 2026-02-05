#!/bin/bash
# sixthsense installer
# Copies scripts, hooks, and slash commands into your .claude directory.
#
# Usage:
#   ./install.sh              # Install to current project's .claude/
#   ./install.sh /path/to    # Install to specific project root

set -euo pipefail

SIXTHSENSE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="${SIXTHSENSE_DIR}/src"
CMD_DIR="${SIXTHSENSE_DIR}/commands"

# Target project
if [ -n "${1:-}" ]; then
    PROJECT_ROOT="$1"
else
    PROJECT_ROOT="$(pwd)"
fi

CLAUDE_DIR="${PROJECT_ROOT}/.claude"

echo "sixthsense installer"
echo "===================="
echo "Project: ${PROJECT_ROOT}"
echo "Target:  ${CLAUDE_DIR}"
echo ""

# Ensure .claude dirs exist
mkdir -p "${CLAUDE_DIR}/hooks" "${CLAUDE_DIR}/scripts" "${CLAUDE_DIR}/cache"

# Copy scripts
echo "Installing scripts..."
cp "${SRC_DIR}/extract-learnings.py" "${CLAUDE_DIR}/hooks/extract-learnings.py"
cp "${SRC_DIR}/score-learnings.py" "${CLAUDE_DIR}/scripts/score-learnings.py"
cp "${SRC_DIR}/synthesize-learnings.py" "${CLAUDE_DIR}/scripts/synthesize-learnings.py"
cp "${SRC_DIR}/backport-learnings.py" "${CLAUDE_DIR}/scripts/backport-learnings.py"
cp "${SRC_DIR}/self-learn.sh" "${CLAUDE_DIR}/scripts/self-learn.sh"
chmod +x "${CLAUDE_DIR}/scripts/self-learn.sh"

echo "  -> hooks/extract-learnings.py"
echo "  -> scripts/score-learnings.py"
echo "  -> scripts/synthesize-learnings.py"
echo "  -> scripts/backport-learnings.py"
echo "  -> scripts/self-learn.sh"

# Install slash command
echo ""
echo "Installing slash command..."
cp "${CMD_DIR}/self-learn.md" "${CLAUDE_DIR}/commands/self-learn.md"
echo "  -> commands/self-learn.md (/self-learn)"

# Set up hook config in settings.json
SETTINGS_FILE="${CLAUDE_DIR}/settings.json"

if [ -f "$SETTINGS_FILE" ]; then
    # Check if hook already exists
    if python3 -c "
import json, sys
with open(sys.argv[1]) as f:
    s = json.load(f)
hooks = s.get('hooks', {}).get('SessionEnd', [])
for h in hooks:
    if 'extract-learnings' in h.get('command', ''):
        sys.exit(0)
sys.exit(1)
" "$SETTINGS_FILE" 2>/dev/null; then
        echo ""
        echo "Hook already configured in settings.json"
    else
        echo ""
        echo "Adding SessionEnd hook to existing settings.json..."
        python3 -c "
import json, sys
settings_file, claude_dir = sys.argv[1], sys.argv[2]
with open(settings_file) as f:
    s = json.load(f)
s.setdefault('hooks', {}).setdefault('SessionEnd', []).append({
    'type': 'command',
    'command': f'python3 {claude_dir}/hooks/extract-learnings.py'
})
with open(settings_file, 'w') as f:
    json.dump(s, f, indent=2)
print('  -> SessionEnd hook added')
" "$SETTINGS_FILE" "$CLAUDE_DIR"
    fi
else
    echo ""
    echo "Creating settings.json with SessionEnd hook..."
    python3 -c "
import json, sys
settings_file, claude_dir = sys.argv[1], sys.argv[2]
s = {
    'hooks': {
        'SessionEnd': [{
            'type': 'command',
            'command': f'python3 {claude_dir}/hooks/extract-learnings.py'
        }]
    }
}
with open(settings_file, 'w') as f:
    json.dump(s, f, indent=2)
print('  -> settings.json created')
" "$SETTINGS_FILE" "$CLAUDE_DIR"
fi

# Initialize DB
echo ""
echo "Initializing database..."
python3 "${CLAUDE_DIR}/hooks/extract-learnings.py" --migrate 2>&1 || echo "  (no existing data to migrate)"

# Optional: set up LaunchAgent for periodic synthesis (macOS only)
if [ "$(uname)" = "Darwin" ]; then
    echo ""
    read -p "Set up periodic synthesis (macOS LaunchAgent, every 12 hours)? [y/N] " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        PLIST_DIR="${HOME}/Library/LaunchAgents"
        PLIST_FILE="${PLIST_DIR}/com.sixthsense.self-learn.plist"
        mkdir -p "$PLIST_DIR"

        cat > "$PLIST_FILE" << PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.sixthsense.self-learn</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${CLAUDE_DIR}/scripts/self-learn.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${PROJECT_ROOT}</string>
    <key>StartInterval</key>
    <integer>43200</integer>
    <key>StandardOutPath</key>
    <string>${HOME}/.claude/logs/self-learn.stdout.log</string>
    <key>StandardErrorPath</key>
    <string>${HOME}/.claude/logs/self-learn.stderr.log</string>
</dict>
</plist>
PLIST

        launchctl unload "$PLIST_FILE" 2>/dev/null || true
        launchctl load "$PLIST_FILE"
        echo "  -> LaunchAgent installed (every 12 hours)"
    fi
fi

echo ""
echo "Done! sixthsense is installed."
echo ""
echo "What's installed:"
echo "  Hook:    .claude/hooks/extract-learnings.py (runs on SessionEnd)"
echo "  Scripts: .claude/scripts/self-learn.sh (pipeline orchestrator)"
echo "  Command: .claude/commands/self-learn.md (/self-learn slash command)"
echo "  DB:      .claude/cache/learnings.db (auto-created)"
echo ""
echo "Slash commands:"
echo "  /self-learn           Force synthesis now"
echo "  /self-learn dry-run   Preview without running"
echo "  /self-learn top       See top learnings by score"
echo "  /self-learn backport  Preview backport candidates"
echo "  /self-learn stats     View learning statistics"
echo ""
echo "The SessionEnd hook runs automatically — no action needed."
