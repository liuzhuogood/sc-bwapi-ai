#!/usr/bin/env python3
"""Validate the bridge `screen` command: does SetScreenPosition really move
the viewport, and where does the clamp put it?

Runs on the host in place of agent.py (same TCP 2019 listener).
Writes /tmp/cam_*.png via the VNC screenshot helper.
"""
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SHOT = os.path.join(HERE, "..", "shot.py")
INPUT = os.path.join(HERE, "..", "input.py")


def send(conn, obj):
    conn.sendall((json.dumps(obj) + "\n").encode())


def latest(conn, buf, wait=0.4):
    end = time.time() + wait
    while time.time() < end:
        conn.settimeout(0.15)
        try:
            chunk = conn.recv(1 << 20)
        except socket.timeout:
            continue
        if not chunk:
            return None, buf
        buf += chunk
    if b"\n" in buf:
        line, buf = buf.rsplit(b"\n", 1)
        out = None
        for ln in line.split(b"\n"):
            ln = ln.strip()
            if ln:
                try:
                    out = json.loads(ln.decode())
                except Exception:
                    pass
        return out, buf
    return None, buf


def shot(path):
    subprocess.call([sys.executable, SHOT, path, "--via", "vnc"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import hashlib
    try:
        return hashlib.md5(open(path, "rb").read()).hexdigest()[:8]
    except Exception:
        return None


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 2019))
    srv.listen(1)
    print("[cam] listening 2019")
    conn, addr = srv.accept()
    conn.settimeout(0.2)
    print("[cam] bridge from", addr)
    buf = b""
    send(conn, {"cmd": "command", "type": 3, "value1": 1})
    send(conn, {"cmd": "command", "type": 3, "value1": 0})

    st = None
    t0 = time.time()
    while time.time() - t0 < 240:
        st, buf = latest(conn, buf, 0.5)
        if st and st.get("inGame"):
            break
    if not st or not st.get("inGame"):
        print("[cam] never in game")
        return 1
    print("[cam] IN_GAME frame=%s scr=%s,%s" % (st["frame"], st["screenX"], st["screenY"]))
    subprocess.call([sys.executable, INPUT, "click", "196", "262"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < 60:
        s2, buf = latest(conn, buf, 0.5)
        if s2 and s2["frame"] > 5:
            st = s2
            break
    print("[cam] RUNNING frame=%s scr=%s,%s" % (st["frame"], st["screenX"], st["screenY"]))

    tests = [
        ("raw_tl", {"cmd": "command", "type": 1, "value1": 0, "value2": 0}),
        ("raw_br", {"cmd": "command", "type": 1, "value1": 3456, "value2": 3224}),
        ("base", {"cmd": "screen", "mode": "base"}),
        ("army", {"cmd": "screen", "mode": "army"}),
    ]
    for name, cmd in tests:
        send(conn, cmd)
        time.sleep(1.5)
        s, buf = latest(conn, buf, 0.6)
        path = "/tmp/cam_%s.png" % name
        md5 = shot(path)
        print("[cam] %-7s scr=%s,%s md5=%s" % (
            name, s and s.get("screenX"), s and s.get("screenY"), md5))
    print("[cam] done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
