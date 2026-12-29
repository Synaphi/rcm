"""Looks up or deletes a saved RDP credential in Windows Credential Manager.

RCM never writes a credential and never reads its password: Windows Remote
Desktop saves and uses it.  RCM only asks whether one exists, for which user
name, and removes it when the user presses Delete credential.
"""
from __future__ import annotations

import ctypes
import ipaddress
from ctypes import wintypes

_TYPE_DOMAIN_PASSWORD = 2
_ERROR_NOT_FOUND = 1168


class WindowsSecurityError(RuntimeError):
    pass


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)


def _advapi32():
    dll = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    dll.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_PCREDENTIALW)]
    dll.CredReadW.restype = wintypes.BOOL
    dll.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    dll.CredDeleteW.restype = wintypes.BOOL
    dll.CredFree.argtypes = [ctypes.c_void_p]
    dll.CredFree.restype = None
    return dll


def _target(ip: str) -> str:
    return f"TERMSRV/{ipaddress.ip_address(str(ip).strip())}"


def _missing_or_raise(what: str) -> None:
    code = int(ctypes.get_last_error())
    if code != _ERROR_NOT_FOUND:
        raise WindowsSecurityError(f"credential {what} failed (winerror={code})")


def saved_rdp_username(ip: str) -> str | None:
    """The user name of the saved credential for this address, None when there is none."""
    dll, found = _advapi32(), _PCREDENTIALW()
    if not dll.CredReadW(_target(ip), _TYPE_DOMAIN_PASSWORD, 0, ctypes.byref(found)):
        _missing_or_raise("read")
        return None
    try:
        return str(found.contents.UserName or "").strip()
    finally:
        dll.CredFree(found)


def rdp_credential_exists(ip: str) -> bool:
    return saved_rdp_username(ip) is not None


def rdp_credential_matches(ip: str, username: str) -> bool:
    saved = saved_rdp_username(ip)
    return saved is not None and saved.casefold() == str(username or "").strip().casefold()


def delete_rdp_credential(ip: str) -> bool:
    """True when a credential was removed, False when there was none."""
    if _advapi32().CredDeleteW(_target(ip), _TYPE_DOMAIN_PASSWORD, 0):
        return True
    _missing_or_raise("delete")
    return False
