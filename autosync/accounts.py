"""DPAPI-encrypted multi-account store for Revelation Multi Sync.

A small per-account login manager for the user's OWN game accounts (same idea
as a password manager): account records live in memory with the password in
plaintext, but on disk each password is encrypted with the Windows Data
Protection API (DPAPI, CryptProtectData/CryptUnprotectData) and stored as a
base64 string. The DPAPI blob is bound to the current Windows user, so the file
only decrypts on this machine for this user; copied elsewhere it simply yields
an empty password instead of crashing.

Windows-only, standard library only (ctypes, json, base64, uuid, pathlib, os).
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import uuid
from ctypes import wintypes
from pathlib import Path

# config is a sibling module when imported as part of the package. When this
# file is run directly as a script (python autosync\accounts.py) the relative
# import fails; the self-test does not need config because it passes an explicit
# temp path, so we degrade gracefully instead of blowing up at import time.
try:
    from . import config  # type: ignore
except ImportError:  # pragma: no cover - only hit when run as a loose script
    try:
        import config  # type: ignore
    except ImportError:
        config = None  # type: ignore


# --------------------------------------------------------------------------- #
# Windows DPAPI via ctypes
# --------------------------------------------------------------------------- #
CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DATA_BLOB(ctypes.Structure):
    """Mirror of the Win32 DATA_BLOB used by Crypt(Un)ProtectData."""

    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_CryptProtectData = _crypt32.CryptProtectData
_CryptProtectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),   # pDataIn
    wintypes.LPCWSTR,            # szDataDescr
    ctypes.POINTER(DATA_BLOB),   # pOptionalEntropy
    ctypes.c_void_p,             # pvReserved
    ctypes.c_void_p,             # pPromptStruct
    wintypes.DWORD,              # dwFlags
    ctypes.POINTER(DATA_BLOB),   # pDataOut
]
_CryptProtectData.restype = wintypes.BOOL

_CryptUnprotectData = _crypt32.CryptUnprotectData
_CryptUnprotectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),            # pDataIn
    ctypes.POINTER(wintypes.LPWSTR),      # ppszDataDescr
    ctypes.POINTER(DATA_BLOB),            # pOptionalEntropy
    ctypes.c_void_p,                      # pvReserved
    ctypes.c_void_p,                      # pPromptStruct
    wintypes.DWORD,                       # dwFlags
    ctypes.POINTER(DATA_BLOB),            # pDataOut
]
_CryptUnprotectData.restype = wintypes.BOOL

_LocalFree = _kernel32.LocalFree
_LocalFree.argtypes = [ctypes.c_void_p]
_LocalFree.restype = ctypes.c_void_p


def _bytes_to_blob(data: bytes):
    """Build a DATA_BLOB pointing at ``data``; returns (blob, backing_buffer).

    The caller must keep the returned buffer alive until the API call returns,
    otherwise the memory the blob points at may be collected.
    """
    buf = ctypes.create_string_buffer(data, len(data))
    blob = DATA_BLOB()
    blob.cbData = len(data)
    blob.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    return blob, buf


def _blob_to_bytes(blob: DATA_BLOB) -> bytes:
    return ctypes.string_at(blob.pbData, int(blob.cbData))


def _dpapi_encrypt(plaintext: str) -> bytes:
    """Encrypt a UTF-8 string with DPAPI and return the raw blob bytes."""
    data = plaintext.encode("utf-8")
    src, _buf = _bytes_to_blob(data)
    out = DATA_BLOB()
    ok = _CryptProtectData(
        ctypes.byref(src),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return _blob_to_bytes(out)
    finally:
        _LocalFree(out.pbData)


def _dpapi_decrypt(blob_bytes: bytes) -> str:
    """Decrypt DPAPI blob bytes back to a UTF-8 string.

    Raises OSError (via WinError) if the blob cannot be decrypted, e.g. when the
    accounts file was copied to another machine or user profile.
    """
    src, _buf = _bytes_to_blob(blob_bytes)
    out = DATA_BLOB()
    ok = _CryptUnprotectData(
        ctypes.byref(src),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return _blob_to_bytes(out).decode("utf-8", "replace")
    finally:
        _LocalFree(out.pbData)


# --------------------------------------------------------------------------- #
# Account store
# --------------------------------------------------------------------------- #
class AccountStore:
    """In-memory list of account records, persisted with encrypted passwords.

    Account record keys:
        name (str)     unique label / id
        user (str)     Zing username
        password (str) plaintext in memory; encrypted at rest
        cid (int)      client slot (0, 1, 2, ...)
        tid (str)      stable per-account GUID
        proxy (str)    optional, default ""
    """

    def __init__(self, path=None):
        if path is None:
            if config is None:
                raise RuntimeError(
                    "config module unavailable; pass an explicit path to AccountStore"
                )
            path = Path(config.APP_DIR) / "accounts.dat"
        self.path = Path(path)
        self._accounts: list[dict] = []

    # -- persistence ------------------------------------------------------- #
    def load(self):
        """Load accounts from disk, decrypting each password into memory.

        A missing or unreadable file yields an empty store rather than an error.
        Returns self so callers can chain ``AccountStore(p).load()``.
        """
        self._accounts = []
        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError:
            return self
        try:
            data = json.loads(raw_text)
        except ValueError:
            return self
        if not isinstance(data, list):
            return self
        for raw in data:
            if isinstance(raw, dict):
                self._accounts.append(self._record_from_disk(raw))
        return self

    def save(self):
        """Encrypt every password and write the account list to disk as JSON."""
        payload = [self._record_for_disk(acct) for acct in self._accounts]
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")

    # -- disk <-> memory record mapping ------------------------------------ #
    @staticmethod
    def _record_for_disk(acct: dict) -> dict:
        enc = _dpapi_encrypt(acct.get("password", "") or "")
        return {
            "name": acct.get("name", ""),
            "user": acct.get("user", ""),
            "password_enc": base64.b64encode(enc).decode("ascii"),
            "cid": int(acct.get("cid", 0) or 0),
            "tid": acct.get("tid", "") or str(uuid.uuid4()),
            "proxy": acct.get("proxy", "") or "",
        }

    @staticmethod
    def _record_from_disk(raw: dict) -> dict:
        password = ""
        enc = raw.get("password_enc", "")
        if enc:
            try:
                password = _dpapi_decrypt(base64.b64decode(enc))
            except Exception:
                # Decryption failed (e.g. copied to another machine/user).
                # Don't crash: keep going with an empty password.
                password = ""
        return {
            "name": raw.get("name", ""),
            "user": raw.get("user", ""),
            "password": password,
            "cid": int(raw.get("cid", 0) or 0),
            "tid": raw.get("tid", "") or str(uuid.uuid4()),
            "proxy": raw.get("proxy", "") or "",
        }

    # -- lookups ----------------------------------------------------------- #
    def list(self) -> list:
        """Return account dicts (passwords decrypted) in insertion order."""
        return list(self._accounts)

    def get(self, name: str):
        """Return the account record with ``name``, or None if absent."""
        for acct in self._accounts:
            if acct.get("name") == name:
                return acct
        return None

    def _index(self, name: str) -> int:
        for i, acct in enumerate(self._accounts):
            if acct.get("name") == name:
                return i
        return -1

    # -- mutations --------------------------------------------------------- #
    def add(self, name: str, user: str, password: str, cid: int = 0, proxy: str = "") -> dict:
        """Add a new account; generates a tid. Raises ValueError if name exists."""
        if self._index(name) != -1:
            raise ValueError("account %r already exists" % (name,))
        acct = {
            "name": name,
            "user": user,
            "password": password,
            "cid": int(cid),
            "tid": str(uuid.uuid4()),
            "proxy": proxy or "",
        }
        self._accounts.append(acct)
        return acct

    def update(self, name: str, **fields) -> dict:
        """Update fields on an existing account. Raises KeyError/ValueError."""
        idx = self._index(name)
        if idx == -1:
            raise KeyError("no account named %r" % (name,))
        acct = self._accounts[idx]
        for key, value in fields.items():
            if key == "name":
                if value != name and self._index(value) != -1:
                    raise ValueError("account %r already exists" % (value,))
                acct["name"] = value
            elif key == "cid":
                acct["cid"] = int(value)
            elif key == "tid":
                acct["tid"] = value or str(uuid.uuid4())
            elif key in ("user", "password", "proxy"):
                acct[key] = value if value is not None else ""
            # unknown keys are ignored
        return acct

    def delete(self, name: str) -> bool:
        """Remove an account by name. Returns True if one was removed."""
        idx = self._index(name)
        if idx == -1:
            return False
        del self._accounts[idx]
        return True

    def set_password(self, name: str, password: str) -> dict:
        """Set the plaintext password for an account. Raises KeyError if absent."""
        idx = self._index(name)
        if idx == -1:
            raise KeyError("no account named %r" % (name,))
        self._accounts[idx]["password"] = password
        return self._accounts[idx]


# --------------------------------------------------------------------------- #
# Self-test: DPAPI encrypt -> save -> load -> decrypt round-trip on a temp file
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    tmp_dir = os.environ.get("TEMP") or os.environ.get("TMP") or os.getcwd()
    tmp_path = Path(tmp_dir) / ("accounts_selftest_%s.dat" % uuid.uuid4().hex)
    try:
        store = AccountStore(tmp_path)
        store.add(name="t1", user="testuser", password="S3cret!pw", cid=0)
        store.save()

        reopened = AccountStore(tmp_path)
        reopened.load()
        acct = reopened.get("t1")
        assert acct is not None, "account 't1' not found after reload"
        assert acct["password"] == "S3cret!pw", (
            "password round-trip failed: %r" % (acct.get("password"),)
        )
        assert acct["tid"], "tid is empty after reload"

        # Sanity: plaintext must NOT be present on disk.
        on_disk = tmp_path.read_text(encoding="utf-8")
        assert "S3cret!pw" not in on_disk, "plaintext password leaked to disk!"
        assert "password_enc" in on_disk, "password_enc missing from disk format"

        print("DPAPI round-trip OK")
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
