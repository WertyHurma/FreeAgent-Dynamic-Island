"""UTF-8 bridge to the FreeAgent Rust core."""
import ctypes
import json
import sys
from pathlib import Path

BIN = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent / ".check"))
DLL = BIN / "freeagent.dll" if getattr(sys, 'frozen', False) else BIN / "rust-target/release/freeagent.dll"
core = ctypes.CDLL(str(DLL))
core.freeagent_call.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
core.freeagent_call.restype = ctypes.c_void_p
core.freeagent_release.argtypes = [ctypes.c_void_p]
core.freeagent_release.restype = None


def call(action, arg="", data=b"", **values):
    q = json.dumps(dict(action=action, arg=arg, **values)).encode()
    ptr = core.freeagent_call(q, data, len(data))
    try:
        result = json.loads(ctypes.string_at(ptr))
    finally:
        core.freeagent_release(ptr)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["ok"]

