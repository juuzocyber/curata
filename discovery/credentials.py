"""Local TMDB credential loading. The secret is never printed, logged, or written in plaintext.

Lookup order:
1. ``TMDB_READ_ACCESS_TOKEN`` / ``TMDB_API_KEY`` environment variables (containers, CI).
2. ``CATALOG_DISCOVERY_TMDB_CREDENTIAL`` (a path), else the default file:
   * Windows: ``%LOCALAPPDATA%\\CatalogDiscovery\\tmdb.credential`` holding the output of
     PowerShell ``ConvertFrom-SecureString``: a DPAPI blob that only this Windows user on this
     machine can decrypt. Written by ``discovery/tools/Set-TmdbCredential.ps1``.
   * POSIX: ``~/.config/catalogdiscovery/tmdb.credential`` in plaintext. Must be mode 0600 and owned by the user.

A v4 "API Read Access Token" (a JWT, sent as a Bearer header) is preferred. A v3 API key
(32 hex characters, sent as the ``api_key`` query parameter) is accepted.
"""
from __future__ import annotations

import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

ENV_PATH = "CATALOG_DISCOVERY_TMDB_CREDENTIAL"
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\Z")
_V3 = re.compile(r"[0-9a-f]{32}\Z")


class CredentialError(Exception):
    """Messages describe the problem, never the secret."""


@dataclass(frozen=True)
class Credential:
    kind: str                                   # "bearer" | "api_key"
    source: str                                 # where it came from (env name or file path)
    _secret: str = field(repr=False)

    def __repr__(self) -> str:
        return f"Credential(kind={self.kind!r}, source={self.source!r}, secret=<redacted>)"

    __str__ = __repr__

    def client_kwargs(self) -> dict[str, str]:
        return {"read_token": self._secret} if self.kind == "bearer" else {"api_key": self._secret}

    def secret(self) -> str:
        """For handing to an HTTP client only. Never log or print the return value."""
        return self._secret


OPENROUTER_ENV_PATH = "CATALOG_DISCOVERY_OPENROUTER_CREDENTIAL"
_OPENROUTER = re.compile(r"sk-or-[A-Za-z0-9_-]{20,200}\Z")


def default_path(name: str = "tmdb") -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "CatalogDiscovery" / f"{name}.credential"
    return Path.home() / ".config" / "catalogdiscovery" / f"{name}.credential"


def classify(secret: str, source: str) -> Credential:
    secret = secret.strip()
    if _JWT.fullmatch(secret):
        return Credential("bearer", source, secret)
    if _V3.fullmatch(secret):
        return Credential("api_key", source, secret)
    raise CredentialError(f"Credential from {source} is neither a TMDB read access token nor a v3 API key")


def load(path: str | Path | None = None) -> Credential:
    if path is None:
        for name in ("TMDB_READ_ACCESS_TOKEN", "TMDB_API_KEY"):
            if os.environ.get(name):
                return classify(os.environ[name], f"env:{name}")
    target = Path(path or os.environ.get(ENV_PATH) or default_path())
    if not target.is_file():
        raise CredentialError(f"No TMDB credential found (expected {target}). "
                              "Run discovery/tools/Set-TmdbCredential.ps1 in your own terminal.")
    return classify(_read_secret(target), str(target))


def classify_openrouter(secret: str, source: str) -> Credential:
    secret = secret.strip()
    if not _OPENROUTER.fullmatch(secret):
        raise CredentialError(f"Credential from {source} is not an OpenRouter API key")
    return Credential("openrouter", source, secret)


def load_openrouter(path: str | Path | None = None) -> Credential:
    """``OPENROUTER_API_KEY``, else a DPAPI file (``openrouter.credential``) like the TMDB one.
    Written by ``discovery/tools/Set-TmdbCredential.ps1 -Service openrouter``."""
    if path is None and os.environ.get("OPENROUTER_API_KEY"):
        return classify_openrouter(os.environ["OPENROUTER_API_KEY"], "env:OPENROUTER_API_KEY")
    target = Path(path or os.environ.get(OPENROUTER_ENV_PATH) or default_path("openrouter"))
    if not target.is_file():
        raise CredentialError(f"No OpenRouter credential found (expected {target}).")
    return classify_openrouter(_read_secret(target), str(target))


def _read_secret(target: Path) -> str:
    _refuse_inside_repository(target)
    raw = target.read_text(encoding="ascii").strip()
    if sys.platform == "win32":
        try:
            secret = _dpapi_unprotect(bytes.fromhex(raw)).decode("utf-16-le")
        except (ValueError, OSError):
            raise CredentialError(f"{target} is not a DPAPI credential for this Windows user") from None
    else:
        info = target.stat()
        if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO) or info.st_uid != os.getuid():
            raise CredentialError(f"{target} must be owned by you with mode 0600")
        secret = raw
    return secret


def _refuse_inside_repository(target: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    try:
        target.resolve().relative_to(repo)
    except ValueError:
        return
    raise CredentialError("Credential files must live outside the repository")


def _dpapi_unprotect(blob: bytes) -> bytes:
    """CryptUnprotectData (current user scope) via ctypes; Windows only."""
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(blob, len(blob))
    source = DataBlob(len(blob), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = DataBlob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)
