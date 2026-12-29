#!/usr/bin/env python3
"""Run Hohai checkin script; in socks mode neutralize start_proxy first."""
import os
import runpy
import sys
from urllib.parse import urlparse

script = os.environ.get("SCRIPT_NAME", "hohai_checkin.py")
url = os.environ.get("HY2_PROXY_URL", "").strip()

if urlparse(url).scheme not in ("socks", "socks5", "socks5h"):
    runpy.run_path(script, run_name="__main__")
    sys.exit(0)

class _Dummy:
    def terminate(self): pass
    def kill(self): pass
    def wait(self, timeout=None): return 0
    def poll(self): return 0

globals_dict = {"__name__": "hohai_main", "__file__": script}
with open(script, encoding="utf-8") as f:
    exec(compile(f.read(), script, "exec"), globals_dict)
if "start_proxy" in globals_dict:
    globals_dict["start_proxy"] = lambda *a, **k: _Dummy()
    print("socks patch: start_proxy neutralized", flush=True)
main = globals_dict.get("main")
if main is None:
    sys.exit("main() not found in checkin script")
result = main()
sys.exit(result if isinstance(result, int) else 0)
