#!/usr/bin/env python3
"""Socks upstream shim for Hohai checkin.

If PROXY_URL is socks:// or socks5://, run a local SOCKS5 forwarder on
SOCKS_PORT that chains to the upstream socks server, and patch the private
checkin script's start_proxy() to a no-op (the script then uses
socks5://127.0.0.1:SOCKS_PORT as usual). Hy2 links are left untouched.
"""
import os, re, socket, struct, subprocess, sys, threading, time
from pathlib import Path
from urllib.parse import urlparse, unquote

PROXY_URL = os.environ.get("PROXY_URL", "").strip()
SOCKS_PORT = int(os.environ.get("SOCKS_PORT") or "51080")
PRIVATE_DIR = Path(os.environ["PRIVATE_DIR"])

parsed = urlparse(PROXY_URL)
if parsed.scheme not in ("socks", "socks5", "socks5h"):
    print("hy2 mode: shim skipped")
    sys.exit(0)

UP_HOST, UP_PORT = parsed.hostname, parsed.port or 1080
UP_USER = unquote(parsed.username) if parsed.username else None
UP_PASS = unquote(parsed.password) if parsed.password else None
print(f"socks mode: upstream {UP_HOST}:{UP_PORT} auth={'yes' if UP_USER else 'no'}")

FORWARDER = r'''
import socket, struct, sys, threading
UP_HOST, UP_PORT = sys.argv[1], int(sys.argv[2])
UP_USER = sys.argv[3] or None
UP_PASS = sys.argv[4] or None
LISTEN = int(sys.argv[5])

def recv_exact(c, n):
    buf = b""
    while len(buf) < n:
        chunk = c.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("eof")
        buf += chunk
    return buf

def upstream_connect(dst_host, dst_port):
    s = socket.create_connection((UP_HOST, UP_PORT), timeout=20)
    if UP_USER:
        s.sendall(b"\x05\x01\x02")
        ver, method = recv_exact(s, 2)
        if method != 2:
            raise ConnectionError("upstream auth method rejected")
        u, p = UP_USER.encode(), (UP_PASS or "").encode()
        s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        ver, status = recv_exact(s, 2)
        if status != 0:
            raise ConnectionError("upstream auth failed")
    else:
        s.sendall(b"\x05\x01\x00")
        ver, method = recv_exact(s, 2)
        if method != 0:
            raise ConnectionError("upstream no-auth rejected")
    try:
        ip = socket.inet_aton(dst_host)
        addr = b"\x01" + ip
    except OSError:
        h = dst_host.encode()
        addr = b"\x03" + bytes([len(h)]) + h
    s.sendall(b"\x05\x01\x00" + addr + struct.pack("!H", dst_port))
    head = recv_exact(s, 4)
    if head[1] != 0:
        raise ConnectionError(f"upstream connect reply {head[1]}")
    atyp = head[3]
    if atyp == 1:
        recv_exact(s, 4)
    elif atyp == 3:
        recv_exact(s, recv_exact(s, 1)[0])
    elif atyp == 4:
        recv_exact(s, 16)
    recv_exact(s, 2)
    return s

def pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for x in (a, b):
            try:
                x.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

def handle(c):
    try:
        ver, nmethods = recv_exact(c, 2)
        recv_exact(c, nmethods)
        c.sendall(b"\x05\x00")
        head = recv_exact(c, 4)
        if head[1] != 1:
            c.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
            return
        atyp = head[3]
        if atyp == 1:
            host = socket.inet_ntoa(recv_exact(c, 4))
        elif atyp == 3:
            host = recv_exact(c, recv_exact(c, 1)[0]).decode()
        elif atyp == 4:
            host = socket.inet_ntop(socket.AF_INET6, recv_exact(c, 16))
        else:
            return
        port = struct.unpack("!H", recv_exact(c, 2))[0]
        up = upstream_connect(host, port)
        c.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        threading.Thread(target=pipe, args=(c, up), daemon=True).start()
        pipe(up, c)
    except Exception as e:
        print("fwd error:", e, flush=True)
    finally:
        try:
            c.close()
        except OSError:
            pass

srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", LISTEN))
srv.listen(128)
print(f"forwarder listening 127.0.0.1:{LISTEN}", flush=True)
while True:
    conn, _ = srv.accept()
    threading.Thread(target=handle, args=(conn,), daemon=True).start()
'''

fwd_path = Path("socks_forwarder.py")
fwd_path.write_text(FORWARDER)
log = open("socks_forwarder.log", "ab")
proc = subprocess.Popen(
    [sys.executable, str(fwd_path), UP_HOST, str(UP_PORT),
     UP_USER or "", UP_PASS or "", str(SOCKS_PORT)],
    stdout=log, stderr=log, start_new_session=True)
for _ in range(50):
    try:
        with socket.create_connection(("127.0.0.1", SOCKS_PORT), timeout=1):
            break
    except OSError:
        if proc.poll() is not None:
            print(Path("socks_forwarder.log").read_text(errors="ignore"))
            sys.exit("forwarder exited early")
        time.sleep(0.2)
else:
    sys.exit("forwarder did not start listening")
print(f"forwarder up on 127.0.0.1:{SOCKS_PORT}")

# Patch private script: start_proxy() becomes no-op, guard terminate/kill.
print(f"private dir: {PRIVATE_DIR} exists={PRIVATE_DIR.exists()}")
py_files = sorted(PRIVATE_DIR.rglob("*.py")) if PRIVATE_DIR.exists() else []
print("py files:", [str(x.relative_to(PRIVATE_DIR)) for x in py_files])
patched = 0
for py in py_files:
    text = py.read_text(encoding="utf-8", errors="ignore")
    if "start_proxy" not in text:
        continue
    for line in text.splitlines():
        if "start_proxy" in line:
            print(f"{py.name}: {line.strip()[:120]}")
    def _repl(m):
        return m.group(0) + m.group(1) + "    return None  # socks shim\n"
    new = re.sub(r"(?m)^([ \t]*)(?:async )?def start_proxy\([^\n]*\):[ \t]*\n",
                 _repl, text, count=1)
    new = re.sub(r"proxy_process\.(terminate|kill)\(\)",
                 r"(proxy_process.\1() if proxy_process else None)", new)
    if new != text:
        py.write_text(new, encoding="utf-8")
        patched += 1
        print(f"patched {py}")
if not patched:
    sys.exit("start_proxy not found in private script; shim aborted")
print("socks shim ready")
