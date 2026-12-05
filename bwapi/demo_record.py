#!/usr/bin/env python3
"""Host-side demo recorder for the BWAPI<->XP bridge (runs on 10.0.0.12).

  python3 demo_record.py --seconds 300

Flow
  1. listen on TCP 2019, accept the bridge
  2. EnableFlag(UserInput) + EnableFlag(CompleteMapInformation)
  3. wait for inGame, dismiss the opening tip dialog (input.py click)
  4. wait until frameCount advances, dump the first raw JSON state
  5. pick a worker of ours, send UnitCommand::Move to a nearby point,
     record position/order every state until it moves (or 15 s)
  6. write evidence/demo_<ts>.jsonl (all raw lines) and demo_<ts>.json (summary)
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EVID = os.path.join(HERE, "evidence")
WORKERS = (7, 64, 41)  # SCV, Probe, Drone
ENABLE_FLAG = 3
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
    return ("frame=%-5d inGame=%-5s map=%-14r min=%-4d gas=%-3d supply=%d/%d units=%d"
            % (st["frame"], st["inGame"], st["map"], p.get("minerals", -1),
               p.get("gas", -1), p.get("supplyUsed", -1),
               p.get("supplyTotal", -1), len(st["units"])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=2019)
    ap.add_argument("--seconds", type=float, default=300.0)
    ap.add_argument("--click", default="196,262",
                    help="x,y of the tip-dialog OK button (empty to skip)")
    args = ap.parse_args()
    os.makedirs(EVID, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    raw_path = os.path.join(EVID, "demo_%s.jsonl" % ts)
    sum_path = os.path.join(EVID, "demo_%s.json" % ts)
    raw = open(raw_path, "w")
    t_start = time.time()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.port))
    srv.listen(1)
    print("listening on 0.0.0.0:%d" % args.port, flush=True)
    conn, addr = srv.accept()
    conn.settimeout(120)
    print("bridge from %s:%d" % addr, flush=True)

    def take(buf):
        st, buf = recv_line(conn, buf)
        if st is not None:
            raw.write(json.dumps({"t": round(time.time() - t_start, 3), "state": st}) + "\n")
            raw.flush()
        return st, buf

    buf = b""
    st, buf = take(buf)
    if st is None:
        return 1
    send(conn, {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_USER_INPUT})
    send(conn, {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_COMPLETE_MAP})
    print("sent EnableFlag(UserInput)+EnableFlag(CompleteMapInformation)", flush=True)

    # wait for the match
    t0 = time.time()
    clicked = False
    while time.time() - t0 < 180:
        st, buf = take(buf)
        if st is None:
            print("bridge disconnected")
            return 1
        if st["inGame"]:
            break
    else:
        print("never reached inGame")
        return 1
    print("IN_GAME:", summary(st), flush=True)

    if args.click:
        for _ in range(3):
            x, y = args.click.split(",")
            subprocess.call([sys.executable, os.path.join(HERE, "..", "input.py"),
                             "click", x, y])
            time.sleep(1.5)
            st, buf = take(buf)
            if st and st["frame"] > 0:
                break
    t0 = time.time()
    while time.time() - t0 < 60:
        prev = st["frame"]
        st, buf = take(buf)
        if st is None:
            return 1
        if st["inGame"] and st["frame"] > prev:
            break
    print("RUNNING:", summary(st), flush=True)
    print("map=%r w=%d h=%d self=%d frame=%d"
          % (st["map"], st["mapWidth"], st["mapHeight"], st["self"], st["frame"]),
          flush=True)
    print("players:", [(p["id"], p["name"], p["minerals"], p["gas"],
                        p["supplyUsed"], p["supplyTotal"]) for p in st["players"]],
          flush=True)

    result = {"map": st["map"], "mapWidth": st["mapWidth"],
              "mapHeight": st["mapHeight"], "frame_start": st["frame"],
              "self": st["self"], "inGame": st["inGame"],
              "players": st["players"], "units_before": st["units"],
              "raw_log": raw_path}

    mine = [u for u in st["units"] if u["player"] == st["self"]]
    workers = [u for u in mine if u["type"] in WORKERS]
    if not workers:
        print("no worker; owned types:", sorted({u["type"] for u in mine}))
        json.dump(result, open(sum_path, "w"), indent=1)
        return 2
    w = workers[0]
    tx, ty = w["x"] + 96, w["y"] + 96
    print("worker index=%d id=%d type=%d at (%d,%d) -> move to (%d,%d)"
          % (w["index"], w["id"], w["type"], w["x"], w["y"], tx, ty), flush=True)
    result["worker"] = w
    result["move_to"] = [tx, ty]
    send(conn, {"cmd": "move", "unit": w["index"], "x": tx, "y": ty})
    t_move = time.time() - t_start
    result["t_move_sent"] = round(t_move, 3)

    track = []
    moved = False
    t0 = time.time()
    while time.time() - t0 < 15:
        st, buf = take(buf)
        if st is None:
            break
        u = [u for u in st["units"] if u["index"] == w["index"]]
        if not u:
            track.append({"t": round(time.time() - t_start, 3), "frame": st["frame"],
                          "note": "unit not visible"})
            continue
        cur = u[0]
        d = abs(cur["x"] - w["x"]) + abs(cur["y"] - w["y"])
        track.append({"t": round(time.time() - t_start, 3), "frame": st["frame"],
                      "x": cur["x"], "y": cur["y"], "order": cur["order"],
                      "isMoving": cur["isMoving"], "delta": d})
        if d > 8:
            moved = True
    result["track"] = track
    result["moved"] = moved
    result["first_delta"] = next((r for r in track if r.get("delta", 0) > 8), None)
    result["minerals_after"] = [p for p in st["players"] if p["id"] == st["self"]]
    result["frame_end"] = st["frame"]
    json.dump(result, open(sum_path, "w"), indent=1)
    print("RESULT:", "MOVE APPLIED" if moved else "NO MOVEMENT SEEN", flush=True)
    print("evidence:", sum_path, raw_path, flush=True)
    return 0 if moved else 3


if __name__ == "__main__":
    sys.exit(main())
