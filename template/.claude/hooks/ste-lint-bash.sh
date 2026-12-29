#!/usr/bin/env bash
# PostToolUse (Bash): ste-lint on the readme fragments and release notes a command wrote. It runs after
# every command, so Python starts only for one whose call names such a file.
input="$(cat)"
case "$input" in
    *readme* | *_release_notes*)
        exec python3 "$(dirname "${BASH_SOURCE[0]}")/../skills/style/scripts/ste-lint.py" --hook <<< "$input"
        ;;
esac
