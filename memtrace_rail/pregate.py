"""Narrow pre-gate: decides which terminal commands are forwarded to the router.

The pre-gate is cheap and conservative -- it skips compound and side-effect
commands before any backend contact. Enforcement classification (indexed root,
source, generated/vendor, mode floors, escape hatches) stays inside Memtrace's
router; the adapter adds no policy of its own and uses no broad shell regex.
"""

from __future__ import annotations

#: Hermes tool names the adapter forwards. Everything else gets no directive.
FORWARD_TOOLS = frozenset({"terminal"})

#: Shell constructs that make a command compound or substituting. Any hit skips
#: the command (conservative: a quoted pipe would also skip, which is fine --
#: the pre-gate only decides *what to forward*, not what enforcement applies to).
_COMPOUND_TOKENS = ("&&", "||", ";", "|", ">", "<", "$(", "`")

#: First command tokens that are side-effectful or never discovery. Skipped.
_SKIP_FIRST_TOKENS = frozenset(
    {
        "sudo", "env", "git", "rm", "mv", "cp", "mkdir", "rmdir", "make",
        "pytest", "tox", "nox", "npm", "pnpm", "yarn", "pip", "pip3",
        "python", "python3", "docker", "podman", "kubectl", "systemctl",
        "service", "chmod", "chown", "tar", "gzip", "curl", "wget", "apt",
        "apt-get", "brew", "cargo", "go", "rustc", "gcc", "cc", "bash", "sh",
        "zsh", "fish", "eval", "exec", "source", "export", "cd", "touch", "ln",
        "truncate", "dd", "kill", "pkill", "sed", "awk", "xargs", "tee",
        "watch", "nohup", "time",
    }
)


def _first_command_token(text: str) -> str:
    """First real command token, skipping leading ``NAME=value`` assignments."""
    for token in text.split():
        if "=" in token:
            continue  # leading assignment like MEMTRACE_RAW_SEARCH=allow rg x
        return token.rstrip("/")
    return ""


def should_forward(tool_name: object, command: object) -> bool:
    """True only for a plain single discovery command on a forwarded tool."""
    if tool_name not in FORWARD_TOOLS:
        return False
    if not isinstance(command, str):
        return False
    text = command.strip()
    if not text:
        return False
    for token in _COMPOUND_TOKENS:
        if token in text:
            return False
    return _first_command_token(text) not in _SKIP_FIRST_TOKENS
