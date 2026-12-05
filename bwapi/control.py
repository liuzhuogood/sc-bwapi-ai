#!/usr/bin/env python3
"""Host side of the StarCraft AI bridge (runs on 10.0.0.12 / 172.16.196.1).

The XP guest connects to this TCP server and streams JSON game state; we
send JSON commands back on the same socket.

    python3 control.py --seconds 30                # just watch
    python3 control.py --flags --seconds 300        # enable input, watch
    python3 control.py --demo                       # move a worker, verify
    python3 control.py --move 123 900 700           # move unit index 123
"""

import argparse
import json
import socket
import time

SCV, PROBE, DRONE = 7, 64, 41
WORKER_TYPES = (SCV, PROBE, DRONE)
ENABLE_FLAG = 3  # BWAPIC::CommandType::EnableFlag
FLAG_COMPLETE_MAP, FLAG_USER_INPUT = 0, 1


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
    return "frame=%-6d inGame=%-5s map=%-10s min=%-5d gas=%-4d supply=%d/%d units=%d" % (
        st["frame"], st["inGame"], st["map"][:10], p.get("minerals", -1),
        p.get("gas", -1), p.get("supplyUsed", -1), p.get("supplyTotal", -1),
        len(st["units"]))


def demo_move(conn, st, buf):
    """Move the first worker ~96px diagonally and watch it travel."""
    mine = [u for u in st["units"] if u["player"] == st["self"]]
    workers = [u for u in mine if u["type"] in WORKER_TYPES]
    if not workers:
        print("no worker among", sorted({u["type"] for u in mine}))
        return buf, False
    w = workers[0]
    print("worker: index=%d id=%d type=%d at (%d,%d)" % (
        w["index"], w["id"], w["type"], w["x"], w["y"]))
    tx, ty = w["x"] + 96, w["y"] + 96
    t0 = time.time()
    send(conn, {"cmd": "move", "unit": w["index"], "x": tx, "y": ty})
    print("sent move unit=%d -> (%d,%d)" % (w["index"], tx, ty))
    moved = False
    while time.time() - t0 < 8:
        st2, buf = recv_line(conn, buf)
        if st2 is None:
            return buf, moved
        u = [u for u in st2["units"] if u["index"] == w["index"]]
        if u:
            cur = u[0]
            d = abs(cur["x"] - w["x"]) + abs(cur["y"] - w["y"])
            print(summary(st2), "| unit (%d,%d) order=%d moved=%dpx" % (
                cur["x"], cur["y"], cur["order"], d))
            if d > 8:
                moved = True
        else:
            print(summary(st2), "| unit not visible")
    print("RESULT:", "MOVE APPLIED" if moved else "NO MOVEMENT SEEN")
    return buf, moved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=2019)
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--flags", action="store_true",
                    help="enable CompleteMapInformation + UserInput on connect")
    ap.add_argument("--demo", action="store_true",
                    help="once in game, move the first worker and verify")
    ap.add_argument("--move", nargs=3, metavar=("UNIT", "X", "Y"))
    ap.add_argument("--probe", nargs=2, type=int, metavar=("LO", "HI"),
                    help="ask the bridge to diff this byte window inside the game")
    ap.add_argument("--probe-after", type=float, default=45.0)
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.port))
    srv.listen(1)
    print("listening on 0.0.0.0:%d, waiting for the XP bridge..." % args.port)
    conn, addr = srv.accept()
    conn.settimeout(60)
    print("bridge connected from %s:%d" % addr)
    buf = b""
    st, buf = recv_line(conn, buf)
    if st is None:
        return 1
    print(summary(st))

    if args.flags:
        send(conn, {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_USER_INPUT})
        send(conn, {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_COMPLETE_MAP})
        print("sent EnableFlag(UserInput)+EnableFlag(CompleteMapInformation)")

    if args.move:
        unit, x, y = int(args.move[0]), int(args.move[1]), int(args.move[2])
        while not st["inGame"]:
            st, buf = recv_line(conn, buf)
            if st is None:
                return 1
        send(conn, {"cmd": "move", "unit": unit, "x": x, "y": y})
        print("sent move unit=%d -> (%d,%d)" % (unit, x, y))
        t0 = time.time()
        while time.time() - t0 < 6:
            st, buf = recv_line(conn, buf)
            u = [u for u in st["units"] if u["index"] == unit]
            print(summary(st), "|", u[0] if u else "unit gone")
        return 0

    t0 = time.time()
    probe_at = t0 + args.probe_after
    probe_sent = not args.probe
    demo_done = not args.demo
    while time.time() - t0 < args.seconds:
        st, buf = recv_line(conn, buf)
        if st is None:
            print("bridge disconnected")
            return 1
        print(summary(st))
        if not probe_sent and time.time() >= probe_at:
            send(conn, {"cmd": "probe", "lo": args.probe[0], "hi": args.probe[1],
                        "seconds": 2})
            print("sent probe %s" % (args.probe,))
            probe_sent = True
        if not demo_done and st["inGame"] and st["units"]:
            buf, ok = demo_move(conn, st, buf)
            demo_done = True
            print("DEMO", "PASS" if ok else "FAIL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
