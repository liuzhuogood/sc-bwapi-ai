#!/usr/bin/env python3
"""Minimal demo: read state, find the real command buffers, move a worker.

Runs on the host (10.0.0.12).  The XP bridge connects to us on TCP 2019 and
we send JSON commands back.

    python3 demo.py --port 2019

Steps
  1. wait until inGame and the frame counter is advancing (game focused)
  2. print players/units
  3. camera test: write a SetScreenPosition game command at each candidate
     offset of commands[], and see whether screenX/screenY changes
  4. move test: write a UnitCommand::Move at each candidate offset of
     unitCommands[] and watch the unit's position
"""

import argparse
import json
import os
import sys
import socket
import struct
import subprocess
import time

SCV, PROBE, DRONE = 7, 64, 41
WORKERS = (SCV, PROBE, DRONE)

# offsets measured from the live section (see README)
# offsets of the live section, both confirmed against the 4.1.1 headers and the
# running game (see README "layout calibration"); no "+816" variant: that was
# chasing the page-rounded RegionSize, not a real struct difference.
CMD_COUNT = 32242628          # commandCount, commands[] = +4
UC_COUNT = 32482632          # unitCommandCount, unitCommands[] = +4

CMD_SET_SCREEN_POSITION = 1
UC_MOVE = 10


def send(sock, obj):
    sock.sendall((json.dumps(obj) + "\n").encode())


def recv_line(sock, buf):
    while b"\n" not in buf:
        chunk = sock.recv(1 << 20)
        if not chunk:
            return None, buf
        buf += chunk
    line, buf = buf.split(b"\n", 1)
    return json.loads(line.decode()), buf


def summary(st):
    me = [p for p in st["players"] if p["id"] == st["self"]]
    p = me[0] if me else {}
    return ("frame=%-5d screen=(%d,%d) min=%d gas=%d supply=%d/%d units=%d"
            % (st["frame"], st.get("screenX", -1), st.get("screenY", -1),
               p.get("minerals", -1), p.get("gas", -1),
               p.get("supplyUsed", -1), p.get("supplyTotal", -1),
               len(st["units"])))


def wait_running(conn, buf, timeout=120):
    """Wait until inGame and frameCount advances between two samples."""
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        st, buf = recv_line(conn, buf)
        if st is None:
            return None, buf
        if st["inGame"] and last is not None and st["frame"] > last:
            return st, buf
        last = st["frame"]
        time.sleep(0.2)
    return None, buf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=2019)
    ap.add_argument("--seconds", type=float, default=240.0)
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.port))
    srv.listen(1)
    print("listening on 0.0.0.0:%d" % args.port)
    conn, addr = srv.accept()
    conn.settimeout(120)
    print("bridge from %s:%d" % addr)
    buf = b""

    # EnableFlag(UserInput)+EnableFlag(CompleteMapInformation) before the game
    # needs any input; BWAPI swallows mouse/keyboard until UserInput is set.
    st0, buf = recv_line(conn, buf)
    if st0 is None:
        return 1
    send(conn, {"cmd": "command", "type": 3, "value1": 1})
    send(conn, {"cmd": "command", "type": 3, "value1": 0})
    print("sent EnableFlag(UserInput)+EnableFlag(CompleteMapInformation)")

    # wait for the match to exist (it stays paused on the opening tip dialog)
    t0 = time.time()
    while time.time() - t0 < 120:
        st, buf = recv_line(conn, buf)
        if st is None:
            return 1
        if st["inGame"]:
            break
    else:
        print("never reached inGame")
        return 1
    print("IN_GAME:", summary(st))
    inp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "input.py")
    subprocess.call([sys.executable, inp, "click", "196", "262"])
    time.sleep(2)

    st, buf = wait_running(conn, buf)
    if st is None:
        print("game never started running")
        return 1
    print("RUNNING:", summary(st))
    print("map=%r w=%d h=%d self=%d players=%s" % (
        st["map"], st["mapWidth"], st["mapHeight"], st["self"],
        [(p["id"], p["name"], p["race"], p["minerals"]) for p in st["players"]]))
    print("units:", json.dumps(st["units"][:6]))

    # ---- 3. camera test on the measured commands[] offset
    found_cmd = None
    for label, off in (("measured", CMD_COUNT),):
        before = (st.get("screenX"), st.get("screenY"))
        send(conn, {"cmd": "poke", "offset": off + 4, "hex": "01000000c8000000f0000000"})
        send(conn, {"cmd": "poke", "offset": off, "int32": 1})
        time.sleep(0.6)
        st2, buf = recv_line(conn, buf)
        if st2 is None:
            return 1
        after = (st2.get("screenX"), st2.get("screenY"))
        print("camera candidate %s @%d: %s -> %s %s" % (
            label, off, before, after, "CHANGED" if before != after else "same"))
        if before != after:
            found_cmd = off
            st = st2
            break

    # ---- 4. move test on the measured unitCommands[] offset
    mine = [u for u in st["units"] if u["player"] == st["self"]]
    workers = [u for u in mine if u["type"] in WORKERS]
    if not workers:
        print("no worker; owned types:", sorted({u["type"] for u in mine}))
        return 2
    w = workers[0]
    print("worker index=%d type=%d at (%d,%d)" % (w["index"], w["type"], w["x"], w["y"]))
    target = (w["x"] + 96, w["y"] + 96)

    for label, off in (("measured", UC_COUNT),):
        payload = struct.pack("<6i", UC_MOVE, w["index"], -1,
                              target[0], target[1], 0).hex()
        send(conn, {"cmd": "poke", "offset": off + 4, "hex": payload})
        send(conn, {"cmd": "poke", "offset": off, "int32": 1})
        print("move candidate %s @%d -> (%d,%d)" % (label, off, target[0], target[1]))
        t0 = time.time()
        moved = False
        while time.time() - t0 < 6:
            st2, buf = recv_line(conn, buf)
            if st2 is None:
                return 1
            u = [u for u in st2["units"] if u["index"] == w["index"]]
            if u:
                cur = u[0]
                d = abs(cur["x"] - w["x"]) + abs(cur["y"] - w["y"])
                print("  %s | unit (%d,%d) order=%d moved=%dpx" % (
                    summary(st2), cur["x"], cur["y"], cur["order"], d))
                if d > 4:
                    moved = True
            if moved:
                break
        print("candidate %s: %s" % (label, "MOVE APPLIED" if moved else "no movement"))
        if moved:
            print("RESULT: unitCommands at +%d (commands at +%s)" % (off, found_cmd))
            return 0
    print("RESULT: no candidate worked")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
