"""Settings, keys and the model list. Secrets come from files, never from os.environ."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BASE_URL = "https://chat-api.tamu.ai"
DEFAULT_DATA = Path("/Volumes/Vault/puffgpt")

_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{6,}")
_BEARER = re.compile(r"(?i)\b(bearer)\s+\S+")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


@dataclass(frozen=True)
class ApiKey:
    number: int
    secret: str = field(repr=False)

    @property
    def id(self) -> str:
        return hashlib.sha256(self.secret.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Model:
    slug: str
    gateway_id: str
    name: str
    maker: str
    efforts: dict[str, str]
    max_tokens: dict[str, int]
    effort_note: str | None = None


@dataclass(frozen=True)
class Settings:
    repo: Path
    data: Path
    mount: Path | None
    base_url: str
    keys: tuple[ApiKey, ...]
    langsearch_key: str | None = field(repr=False)
    ngrok_domain: str | None
    accounts: Path
    session_secret: str = field(repr=False)
    port: int = 8321


def scrub(text: str) -> str:
    """Remove anything shaped like a key. Use on every log line and error."""
    return _BEARER.sub(r"\1 [key]", _KEY.sub("[key]", text))


def where(error: BaseException) -> str:
    """Where an error happened, without any of the words involved."""
    trace = error.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    return f"{trace.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{trace.tb_lineno}" if trace else "?"


def _read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _LINE.match(line)
        if not match:
            continue
        name, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def _make_session_secret(path: Path) -> str:
    secret = secrets.token_urlsafe(32)
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    if before and not before.endswith("\n"):
        before += "\n"
    draft = path.with_name(path.name + ".new")
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as f:
        f.write(f"{before}SESSION_SECRET={secret}\n")
    os.chmod(draft, 0o600)
    os.replace(draft, path)
    return secret


def load_settings(repo: Path) -> Settings:
    tamu = _read_env(repo / "tamu.env")
    own = _read_env(repo / ".env")
    skip = {int(n) for n in re.findall(r"\d+", own.get("PUFFGPT_SKIP_KEYS", ""))}

    found = {}
    for name, value in tamu.items():
        match = re.fullmatch(r"TAMUS_API_KEY(\d+)", name)
        if match and value and int(match.group(1)) not in skip:
            found[int(match.group(1))] = value
    keys, seen = [], set()
    for number in sorted(found, reverse=True):
        if found[number] not in seen:
            seen.add(found[number])
            keys.append(ApiKey(number, found[number]))

    data = Path(own.get("PUFFGPT_DATA") or DEFAULT_DATA)
    mount = Path(*data.parts[:3]) if data.parts[:2] == ("/", "Volumes") else None
    return Settings(
        repo=repo,
        data=data,
        mount=mount,
        base_url=(tamu.get("TAMUS_API_BASE_URL") or DEFAULT_BASE_URL).rstrip("/"),
        keys=tuple(keys),
        langsearch_key=own.get("LANGSEARCH_API_KEY") or None,
        ngrok_domain=own.get("NGROK_DOMAIN") or None,
        accounts=repo / "accounts.json",
        session_secret=own.get("SESSION_SECRET") or _make_session_secret(repo / ".env"),
        port=int(own.get("PUFFGPT_PORT") or 8321),
    )


def load_models(path: Path) -> dict[str, Model]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = raw["defaults"]
    return {
        slug: Model(
            slug=slug,
            gateway_id=m["gateway_id"],
            name=m["name"],
            maker=m["maker"],
            efforts=m.get("efforts", defaults["efforts"]),
            max_tokens=m.get("max_tokens", defaults["max_tokens"]),
            effort_note=m.get("effort_note"),
        )
        for slug, m in raw["models"].items()
    }
