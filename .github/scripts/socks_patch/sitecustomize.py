"""Socks mode: neutralize start_proxy() in any imported module.

The private checkin script starts a hysteria client in start_proxy() and
then uses socks5://127.0.0.1:SOCKS_PORT. In socks mode a local forwarder
already listens on that port (started by socks_shim.py), so start_proxy
must become a no-op. The script file may only appear at runtime, so patch
at import time instead of on disk.
"""
import os
from urllib.parse import urlparse

_url = os.environ.get("HY2_PROXY_URL", "").strip()
if urlparse(_url).scheme in ("socks", "socks5", "socks5h"):
    import importlib.abc
    import importlib.machinery
    import sys

    class _WrapLoader(importlib.abc.Loader):
        def __init__(self, loader):
            self._loader = loader

        def create_module(self, spec):
            if hasattr(self._loader, "create_module"):
                return self._loader.create_module(spec)
            return None

        def exec_module(self, module):
            module.__loader__ = self._loader
            self._loader.exec_module(module)
            if hasattr(module, "start_proxy"):
                class _Dummy:
                    def terminate(self): pass
                    def kill(self): pass
                    def wait(self, timeout=None): return 0
                    def poll(self): return 0
                module.start_proxy = lambda *a, **k: _Dummy()
                print(f"socks patch: start_proxy neutralized in {module.__name__}",
                      flush=True)

    class _Finder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            for finder in sys.meta_path:
                if finder is self or not hasattr(finder, "find_spec"):
                    continue
                try:
                    spec = finder.find_spec(fullname, path, target)
                except Exception:
                    continue
                if spec is not None and spec.loader is not None:
                    origin = getattr(spec, "origin", "") or ""
                    if (isinstance(spec.loader,
                                   importlib.machinery.SourceFileLoader)
                            and origin.endswith(("checkin_hohai.py",
                                                 "hohai_checkin.py"))):
                        spec.loader = _WrapLoader(spec.loader)
                    return spec
            return None

    sys.meta_path.insert(0, _Finder())
