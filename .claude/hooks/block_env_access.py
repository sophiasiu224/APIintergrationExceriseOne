"""PreToolUse hook: block agent shell and search access to .env files.

Complements the Read(./.env) and Read(./.env.*) deny rules, which cover the Read tool only and
not shell commands such as `cat .env` [VERIFY]. Covers .env, .env.example, .env.local, etc.
.env.example is included because it may hold a real value by mistake.
Ref: URS-15 (no secrets exposed), RSK-03 (token leaked).

Defence in depth, NOT a security boundary: shell obfuscation (for example string
concatenation) can evade a text match. It also does not stop reading secrets that are already
loaded into the process environment.

Never echoes the input: prints only a fixed reason (prompt-injection control).
Protocol: JSON on stdin; exit 2 blocks the call and stderr is shown to the agent.
"""

import json
import re
import sys

# ".env" as the start of a path segment, optionally with a suffix such as ".example" or "-local".
# Lookalikes such as .venv, .envrc, os.environ, dev.env and $env:NAME do not match.
TOKEN = re.compile(r"""(?:^|[\s"'=:;|&(<>`/\\])\.env(?:[._-][\w.-]*)?(?=$|[\s"';|&)<>`/\\*?])""")


def references_env(text):
    return bool(text) and bool(TOKEN.search(text))


def main():
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # not our concern; other controls still apply
    tool_input = event.get("tool_input") if isinstance(event, dict) else None
    if not isinstance(tool_input, dict):
        # Valid JSON that isn't an object: fail closed (re-review 2026-11-29, F3).
        print("Blocked: unreadable tool call. Failing closed.", file=sys.stderr)
        return 2
    fields = [
        tool_input.get(k)
        for k in ("command", "path", "file_path", "notebook_path", "pattern", "glob")
    ]
    if any(isinstance(f, str) and references_env(f) for f in fields):
        print(
            "Blocked: agent access to .env files is not allowed (URS-15, RSK-03). "
            "Ask the user to check or edit them.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
