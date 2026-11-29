"""Settings from environment variables only, validated, secrets redacted when printed.

- GITHUB_TOKEN: fine-grained token, sandbox repo only, Issues read/write (URS-14). Required
  for `sync` and `setup`. Never logged, never in repr, sent only in the Authorization header.
- SANDBOX_REPO: `owner/name` of the private sandbox repo.
- TRIALWATCH_ACTOR: service-account name recorded in the audit trail (default svc-trialwatch).
- TRIALWATCH_CODE_VERSION: git SHA baked into the container image (ADR-0001 D9). Locally it is
  read from git; `--apply` is refused when it is unknown or the working tree is dirty (RSK-14).

`load_env_file` lets an operator pass `--env-file <path>`. It only sets the allow-listed
ENV_FILE_NAMES that aren't already set. Anything else in the file is ignored, so a file can't
set TRIALWATCH_CODE_VERSION (which would skip the dirty-tree check) or GIT_* variables
(security review F3). Error messages name variables, never values (SEC-01, SEC-02).
git runs with GIT_* variables removed from its environment.

Ref: ADR-0001 D3, D9; URS-14, URS-15; RSK-03, RSK-14; api-client-standards SEC-01/02/04.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

REPO_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
UNKNOWN = "unknown"
ENV_FILE_NAMES = frozenset(
    {"GITHUB_TOKEN", "SANDBOX_REPO", "TRIALWATCH_ACTOR", "ANTHROPIC_API_KEY"}
)


class ConfigError(Exception):
    """A fixed reason code plus variable names only. Never a value."""

    def __init__(self, code: str, names: tuple[str, ...] = ()):
        super().__init__(code + (f" ({', '.join(names)})" if names else ""))
        self.code = code
        self.names = names


@dataclass(frozen=True)
class Settings:
    repo: str
    actor: str
    code_version: str
    code_version_clean: bool
    github_token: str = field(repr=False)

    def __repr__(self) -> str:  # belt and braces: the token never appears
        return (
            f"Settings(repo={self.repo!r}, actor={self.actor!r}, "
            f"code_version={self.code_version!r}, github_token='***')"
        )


def load_env_file(path: str) -> tuple[list[str], int]:
    """Read allow-listed KEY=VALUE lines into os.environ without overriding what's set.
    Returns (names set, number of lines ignored). Values are never printed or returned;
    ignored names aren't returned either, because the file is untrusted input."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        raise ConfigError("ENV_FILE_UNREADABLE") from None
    set_names: list[str] = []
    ignored = 0
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = ENV_LINE_RE.match(line)
        if not m:
            continue  # not a KEY=VALUE line; ignored without echoing it
        name, value = m.group(1), m.group(2)
        if name not in ENV_FILE_NAMES:
            ignored += 1
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name not in os.environ:
            os.environ[name] = value
            set_names.append(name)
    return set_names, ignored


def code_version() -> tuple[str, bool]:
    """(version, clean). Env var first (container), else git. ('unknown', False) if neither."""
    baked = os.environ.get("TRIALWATCH_CODE_VERSION", "")
    if SHA_RE.fullmatch(baked):
        return baked, True
    git = shutil.which("git")
    if not git or os.path.dirname(os.path.realpath(git)) == os.path.realpath(os.getcwd()):
        return UNKNOWN, False
    clean_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    # Ignore system and user git config (re-review F5). Repo-local helpers that `status`
    # could run (fsmonitor) are switched off with -c below.
    clean_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    try:
        sha = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            env=clean_env,
            text=True,
            timeout=10,
            check=False,
        )
        dirty = subprocess.run(  # noqa: S603
            [
                git,
                "-c",
                "core.fsmonitor=false",
                "--no-optional-locks",
                "status",
                "--porcelain",
                "--untracked-files=no",
            ],
            capture_output=True,
            env=clean_env,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return UNKNOWN, False
    value = sha.stdout.strip()
    if sha.returncode or not SHA_RE.fullmatch(value):
        return UNKNOWN, False
    return value, dirty.returncode == 0 and not dirty.stdout.strip()


def load_settings() -> Settings:
    missing = tuple(n for n in ("GITHUB_TOKEN", "SANDBOX_REPO") if not os.environ.get(n))
    if missing:
        raise ConfigError("CONFIG_MISSING", missing)
    repo = os.environ["SANDBOX_REPO"].strip()
    if not REPO_RE.fullmatch(repo):
        raise ConfigError("CONFIG_INVALID", ("SANDBOX_REPO",))
    token = os.environ["GITHUB_TOKEN"].strip()
    if len(token) < 20 or any(c.isspace() for c in token):
        raise ConfigError("CONFIG_INVALID", ("GITHUB_TOKEN",))
    actor = os.environ.get("TRIALWATCH_ACTOR", "svc-trialwatch").strip() or "svc-trialwatch"
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", actor):
        raise ConfigError("CONFIG_INVALID", ("TRIALWATCH_ACTOR",))
    version, clean = code_version()
    return Settings(
        repo=repo,
        actor=actor,
        code_version=version,
        code_version_clean=clean,
        github_token=token,
    )
