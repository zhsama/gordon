"""Path, credential, and host-identifier sanitization plus leak detection.

Contains no hardcoded machine-specific build directories; callers may pass
workspace/manifest prefixes dynamically via PathSanitizer or --redact-prefix.
"""

from __future__ import annotations

import getpass
import os
from pathlib import Path
import re
import socket
from typing import Any

SENSITIVE_ENV_RE = re.compile(
    r"(?:TOKEN|SECRET|PASS|PASSWORD|KEY|AUTH|COOKIE|CREDENTIAL|PRIVATE)",
    re.IGNORECASE,
)

GENERIC_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("home_path", re.compile(r"/home/[A-Za-z0-9._-]+")),
    ("users_path", re.compile(r"/Users/[A-Za-z0-9._-]+")),
    ("root_path", re.compile(r"/root(?:/|['\"\s,;:\)\]\}>]|$)")),
    ("tmp_path", re.compile(r"/tmp/[A-Za-z0-9._/-]+")),
    ("var_tmp_path", re.compile(r"/var/tmp/[A-Za-z0-9._/-]+")),
)


def detect_repo_root(start: Path | None = None) -> Path | None:
    """Locate repository root containing bench/ and bin/ without invoking git."""
    cur = (start or Path(__file__).resolve()).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "bench").is_dir() and (candidate / "bin").is_dir():
            return candidate
    return None


class PathSanitizer:
    """Rewrites local machine paths to portable logical placeholders."""

    def __init__(
        self,
        repo_root: Path | None = None,
        isolated_home: Path | None = None,
        isolated_tmp: Path | None = None,
        extra_replacements: list[tuple[str, str]] | None = None,
    ) -> None:
        self.repo_root = repo_root if repo_root is not None else detect_repo_root()
        self.real_home = _detect_real_home()
        self.username = _safe_username()
        self.hostname = _safe_hostname()

        pairs: list[tuple[str, str]] = []

        def add_path(p: Path | str | None, label: str) -> None:
            if not p:
                return
            raw = str(p).rstrip("/")
            if raw and raw != "/":
                pairs.append((raw, label))
            try:
                resolved = str(Path(p).resolve()).rstrip("/")
                if resolved and resolved != "/" and resolved != raw:
                    pairs.append((resolved, label))
            except OSError:
                pass

        add_path(isolated_home, "<isolated-home>")
        add_path(isolated_tmp, "<isolated-tmp>")
        if extra_replacements:
            for prefix, label in extra_replacements:
                add_path(prefix, label)
        add_path(self.repo_root, "<repo>")
        add_path(os.environ.get("TMPDIR"), "<tmpdir>")
        add_path(os.environ.get("HOME"), "<home>")
        add_path(self.real_home, "<home>")

        dedup: dict[str, str] = {}
        for prefix, label in sorted(pairs, key=lambda kv: len(kv[0]), reverse=True):
            dedup.setdefault(prefix, label)
        self.replacements: list[tuple[str, str]] = sorted(
            dedup.items(), key=lambda kv: len(kv[0]), reverse=True
        )

    def sanitize_text(self, text: str) -> str:
        out = text
        for prefix, label in self.replacements:
            if prefix in out:
                out = out.replace(prefix, label)
        if self.hostname and len(self.hostname) >= 4 and self.hostname in out:
            out = out.replace(self.hostname, "<host>")
        out = re.sub(r"/home/[A-Za-z0-9._-]+", "<home>", out)
        out = re.sub(r"/Users/[A-Za-z0-9._-]+", "<home>", out)
        out = re.sub(r"/root(?=/|['\"\s,;:\)\]\}>]|$)", "<root>", out)
        out = re.sub(r"/var/tmp/[A-Za-z0-9._/-]+", "<tmpdir>", out)
        out = re.sub(r"/tmp/grace_std_bench(?=/|['\"\s,;:\)\]\}>]|$)", "<shared-fixtures>", out)
        out = re.sub(r"/tmp/[A-Za-z0-9._-]+(?=/|['\"\s,;:\)\]\}>]|$)", "<tmpdir>", out)
        return out

    def sanitize_env(self, env: dict[str, str] | None) -> dict[str, str]:
        if not env:
            return {}
        clean: dict[str, str] = {}
        for key in sorted(env):
            val = str(env[key])
            if SENSITIVE_ENV_RE.search(key):
                clean[key] = "<redacted>"
            else:
                clean[key] = self.sanitize_text(val)
        return clean

    def sanitize_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.sanitize_text(obj)
        if isinstance(obj, Path):
            return self.sanitize_text(str(obj))
        if isinstance(obj, list):
            return [self.sanitize_obj(item) for item in obj]
        if isinstance(obj, tuple):
            return [self.sanitize_obj(item) for item in obj]
        if isinstance(obj, dict):
            result: dict[str, Any] = {}
            for k, v in obj.items():
                sk = self.sanitize_text(str(k))
                if sk == "env" and isinstance(v, dict):
                    result[sk] = self.sanitize_env(v)
                else:
                    result[sk] = self.sanitize_obj(v)
            return result
        return obj

    def scan_leaks(self, text: str) -> list[dict[str, str]]:
        """Scan exported JSON/MD/HTML text for private paths, hostnames, or usernames."""
        findings: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()

        def record(rule: str, snippet: str) -> None:
            key = (rule, snippet)
            if key not in seen:
                seen.add(key)
                findings.append({"rule": rule, "match": snippet})

        for rule, pat in GENERIC_LEAK_PATTERNS:
            for m in pat.finditer(text):
                record(rule, m.group(0).strip())

        if self.repo_root:
            rr = str(self.repo_root)
            if rr in text:
                record("repo_abs_path", rr)

        if self.real_home and self.real_home != "/" and self.real_home in text:
            record("real_home", self.real_home)

        if self.hostname and len(self.hostname) >= 4 and self.hostname in text:
            record("hostname", self.hostname)

        if self.username and len(self.username) >= 2:
            user_path_re = re.compile(rf"/{re.escape(self.username)}(?:/|['\"\s,;:\)\]}}>]|$)")
            for m in user_path_re.finditer(text):
                record("username_in_path", m.group(0).strip())

        return findings


def _detect_real_home() -> str | None:
    try:
        import pwd

        pw = pwd.getpwuid(os.getuid())
        if pw and pw.pw_dir:
            return pw.pw_dir.rstrip("/")
    except Exception:
        pass
    env_home = os.environ.get("HOME")
    return env_home.rstrip("/") if env_home else None


def _safe_username() -> str | None:
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER")


def _safe_hostname() -> str | None:
    try:
        return socket.gethostname()
    except Exception:
        return None
