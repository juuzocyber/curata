from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import stat
import sys
import tempfile

from discovery.credentials import CredentialError, _dpapi_unprotect

from .http import TrackerError
from .oauth import Tokens


class FileTokens:
    """Private token file outside the project. Windows encrypts with user DPAPI."""

    def __init__(self, path):
        path = Path(path).expanduser()
        if path.is_symlink():
            raise TrackerError("The Trakt token path must be a regular file.")
        self.path = path.resolve()
        if self.path.is_relative_to(Path(__file__).resolve().parents[1]):
            raise TrackerError("Trakt tokens must be stored outside the project directory.")

    def _check(self, path):
        if os.name == "posix":
            info = path.stat()
            if stat.S_IMODE(info.st_mode) & 0o077 or info.st_uid != os.getuid():
                raise TrackerError("The Trakt credential directory and token file must be private to their owner.")

    def load(self):
        if not self.path.exists():
            return None
        self._check(self.path.parent)
        self._check(self.path)
        try:
            blob = self.path.read_bytes()
            if sys.platform == "win32":
                blob = _dpapi_unprotect(blob)
            data = json.loads(blob)
            access, refresh, expires = (data[key] for key in ("access", "refresh", "expires_at"))
            if (not all(isinstance(s, str) and s and not any(c.isspace() for c in s) for s in (access, refresh))
                    or type(expires) not in {int, float} or not math.isfinite(expires)):
                raise ValueError("invalid token fields")
            return Tokens(access, refresh, expires)
        except (CredentialError, OSError, KeyError, TypeError, ValueError):
            raise TrackerError("Could not read the private Trakt token file.") from None

    def save(self, tokens):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self._check(self.path.parent)
        if self.path.exists():
            self._check(self.path)
        blob = json.dumps(asdict(tokens), allow_nan=False).encode()
        if sys.platform == "win32":
            blob = _dpapi_protect(blob)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as output:
                temp = Path(output.name)
                output.write(blob)
                output.flush()
                os.fsync(output.fileno())
            temp.replace(self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def _dpapi_protect(blob):
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(blob, len(blob))
    source = DataBlob(len(blob), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = DataBlob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise TrackerError("Windows could not protect the Trakt tokens.")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)
