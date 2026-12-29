"""How risky is an action, and which cluster would it touch?

"high" means: it changes a cluster, deletes, restarts or rewrites history. The phone
then asks for a press-and-hold instead of a tap, and shows the cluster it will hit.
"""
from __future__ import annotations

import re
import subprocess
from typing import Any

_HIGH_BASH = re.compile(
    r"""\b(kubectl|helm|kustomize|argocd|flux|terraform|ansible-playbook)\b
      | \brm\s+-[a-z]*[rf]
      | \b(reboot|shutdown|poweroff|halt|mkfs\S*|dd\s+if=|wipefs|fdisk|parted)\b
      | \bsystemctl\s+(stop|restart|disable|mask|kill|reboot|poweroff)\b
      | \bdocker\s+(rm|rmi|kill|stop|system\s+prune|volume\s+rm|network\s+rm)\b
      | \bgit\s+(push\s+.*(-f\b|--force)|reset\s+--hard|clean\s+-[a-z]*f|branch\s+-D)
      | \b(sudo|iptables|nft|ufw)\b
      | \b(chmod|chown)\s+-[a-zA-Z]*R
      | \b(curl|wget)\b[^|\n]*\|\s*(ba|z|da)?sh\b
      | \bssh\b
    """,
    re.X,
)
_HIGH_PATH = re.compile(r"(^/(etc|usr|boot|var/lib)/|(^|/)\.(ssh|aws|kube|gnupg)(/|$)|(^|/)\.config/alfredo(/|$))")
_KUBE = re.compile(r"\b(kubectl|helm)\b")
_CTX_FLAG = re.compile(r"--(?:kube-)?context[= ](\S+)")


def current_context() -> str | None:
    try:
        out = subprocess.run(["kubectl", "config", "current-context"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def assess(name: str, data: dict[str, Any]) -> tuple[str, str | None]:
    """(risk, kube context or None) for a tool call that needs approval."""
    if name == "Bash":
        cmd = data.get("command", "")
        ctx = None
        if _KUBE.search(cmd):
            m = _CTX_FLAG.search(cmd)
            ctx = m.group(1) if m else current_context()
        return ("high" if _HIGH_BASH.search(cmd) else "normal"), ctx
    if name in ("Write", "Edit", "MultiEdit"):
        path = str(data.get("file_path", "")).replace("\\", "/")
        return ("high" if _HIGH_PATH.search(path) else "normal"), None
    return "normal", None
