#!/usr/bin/env python3
"""Run Hohai checkin script; in socks mode neutralize hysteria startup.

The private script parses HY2_PROXY_URL as a hysteria2 link and launches a
hysteria client that opens socks5://127.0.0.1:SOCKS_PORT. In socks mode a
local forwarder already listens on that port (socks_shim.py), so:
- urlparse() gets a dummy username for socks links (script crashes on
  parsed.username being None otherwise), and
- subprocess.Popen() calls launching hysteria return a dummy process.
The script then uses the local forwarder as its socks proxy.
"""
import io
import os
import runpy
import subprocess
import sys
import urllib.parse
from urllib.parse import urlparse

script = os.environ.get("SCRIPT_NAME", "hohai_checkin.py")
# Split mode: ACCOUNT_INDEX=1..4 keeps only that line of HOHAI_BATCH,
# so each scheduled run handles one account, hours apart.
_idx = os.environ.get("ACCOUNT_INDEX", "0").strip()
if _idx.isdigit() and int(_idx) > 0:
    _lines = [l for l in os.environ.get("HOHAI_BATCH", "").splitlines() if l.strip()]
    if 1 <= int(_idx) <= len(_lines):
        os.environ["HOHAI_BATCH"] = _lines[int(_idx) - 1]
        print(f"split mode: account {_idx}/{len(_lines)} only", flush=True)
    else:
        print(f"split mode: index {_idx} out of range ({len(_lines)} accounts), running all", flush=True)
url = os.environ.get("HY2_PROXY_URL", "").strip()

if urlparse(url).scheme not in ("socks", "socks5", "socks5h"):
    runpy.run_path(script, run_name="__main__")
    sys.exit(0)

_orig_urlparse = urllib.parse.urlparse

def _patched_urlparse(u, *a, **k):
    parsed = _orig_urlparse(u, *a, **k)
    if parsed.netloc and not parsed.username:
        netloc = "dummy@" + parsed.netloc
        parsed = _orig_urlparse(
            urllib.parse.urlunparse(parsed._replace(netloc=netloc)), *a, **k)
    return parsed

urllib.parse.urlparse = _patched_urlparse

_orig_unquote = urllib.parse.unquote

def _patched_unquote(s, *a, **k):
    if s is None:
        return ""
    return _orig_unquote(s, *a, **k)

urllib.parse.unquote = _patched_unquote

class _DummyPopen:
    def __init__(self, *a, **k):
        self.args = a[0] if a else k.get("args")
        self.pid = 0
        self.returncode = None
        self.stdout = io.BytesIO(b"")
        self.stderr = io.BytesIO(b"")
        self.stdin = io.BytesIO()
    def poll(self):
        return self.returncode
    def wait(self, timeout=None):
        self.returncode = 0
        return 0
    def terminate(self):
        self.returncode = 0
    def kill(self):
        self.returncode = 0
    def communicate(self, input=None, timeout=None):
        self.returncode = 0
        return b"", b""
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False

_orig_popen = subprocess.Popen

def _patched_popen(*a, **k):
    cmd = a[0] if a else k.get("args", "")
    text = cmd if isinstance(cmd, str) else " ".join(map(str, cmd or []))
    if "hysteria" in text:
        print("socks patch: hysteria launch neutralized", flush=True)
        return _DummyPopen(*a, **k)
    return _orig_popen(*a, **k)

subprocess.Popen = _patched_popen

globals_dict = {"__name__": "__main__", "__file__": script}
with open(script, encoding="utf-8") as f:
    exec(compile(f.read(), script, "exec"), globals_dict)
