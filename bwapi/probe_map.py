#!/usr/bin/env python3
"""Check the loaded map and its mineral clusters before a full demo run."""
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
INPUT = os.path.join(HERE, "..", "input.py")
sys.path.insert(0, HERE)
import agent  # noqa: E402


def send(c, o):
    c.sendall((json.dumps(o) + "\n").encode())


def latest(c, buf, wait=0.5):
    end = time.time() + wait
    while time.time() < end:
        c.settimeout(0.15)
        try:
            chunk = c.recv(1 << 20)
        except socket.timeout:
            continue
        if not chunk:
            return None, buf
        buf += chunk
    out = None
    for ln in buf.split(b"\n")[:-1]:
        ln = ln.strip()
        if ln:
            try:
                out = json.loads(ln.decode())
            except Exception:
                pass
    return out, buf[buf.rfind(b"\n") + 1:]


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 2019))
    srv.listen(1)
    print("[probe] listening", flush=True)
    c, addr = srv.accept()
    c.settimeout(0.2)
    send(c, {"cmd": "command", "type": 3, "value1": 1})
    send(c, {"cmd": "command", "type": 3, "value1": 0})
    buf = b""
    st, t0 = None, time.time()
    while time.time() - t0 < 300:
        st, buf = latest(c, buf)
        if st and st.get("inGame"):
            break
    if not st:
        print("[probe] never in game")
        return 1
    subprocess.call([sys.executable, INPUT, "click", "196", "262"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < 90:
        s2, buf = latest(c, buf)
        if s2:
            st = s2
            if st.get("frame", 0) > 5:
                break
    print("[probe] map=%r %dx%d" % (st["map"], st["mapWidth"], st["mapHeight"]))
    clusters = agent.mineral_clusters(st)
    for i, cl in enumerate(sorted(clusters, key=lambda x: -x["n"])):
        print("[probe] cluster %d: (%d,%d) patches=%d" % (
            i, cl["x"], cl["y"], cl["n"]))
    nat = agent.natural_target(st)
    print("[probe] natural=%s" % (nat and (nat[0]["x"], nat[0]["y"],
                                           nat[0]["n"])))
    print("[probe] enemy=%s" % (agent.enemy_center(st),))
    print("[probe] main_patches=%d" % agent.main_patch_count(st))
    return 0


if __name__ == "__main__":
    sys.exit(main())
