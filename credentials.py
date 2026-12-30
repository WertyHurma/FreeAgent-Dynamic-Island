"""User-scoped, machine-local generic credentials in Windows Credential Manager."""
import ctypes as c
from ctypes import wintypes as w
import hashlib

class Credential(c.Structure):
    _fields_ = [("Flags", w.DWORD), ("Type",w.DWORD), ("TargetName",w.LPWSTR),
                ("Comment",w.LPWSTR), ("LastWritten",w.FILETIME), ("Size",w.DWORD),
                ("Blob",c.c_void_p), ("Persist",w.DWORD), ("Count",w.DWORD),
                ("Attributes",c.c_void_p), ("Alias",w.LPWSTR), ("User",w.LPWSTR)]

api = c.WinDLL("advapi32", use_last_error=True)

def target(endpoint):
    return "FreeAgent/API/" + hashlib.sha256(endpoint.encode()).hexdigest()

def load_key(endpoint):
    ptr = c.POINTER(Credential)()
    if not api.CredReadW(target(endpoint), 1, 0, c.byref(ptr)):
        return ""
    try:
        return c.string_at(ptr.contents.Blob, ptr.contents.Size).decode("utf-8")
    finally:
        api.CredFree(ptr)

def save_key(endpoint, key):
    if not key:
        if not api.CredDeleteW(target(endpoint), 1, 0) and c.get_last_error() != 1168:
            raise c.WinError(c.get_last_error())
        return
    raw = key.encode()
    buf = c.create_string_buffer(raw)
    item = Credential(Type=1, TargetName=target(endpoint), Size=len(raw), Blob=c.addressof(buf),
                      Persist=2, User="FreeAgent")
    if not api.CredWriteW(c.byref(item), 0):
        raise c.WinError(c.get_last_error())
