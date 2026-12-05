#!/usr/bin/env python3
"""Gas probe: one VM, one geyser, one drone -> Extractor -> gas > 0.

This is the controlled experiment behind HANDOFF "打通采气".  It never guesses:
every attempt is logged with the raw state (unit order ids, isCompleted, gas).

    ./gas_test.py --instance 1 --seconds 420 --click 196,262

Phases
  1. wait for the game (click the Tips dialog while frameCount stays 0)
  2. dump the initial state: start locations, geysers, drones, minerals
  3. try Extractor placements one candidate tile at a time (8 s each) until an
     Extractor of ours exists
  4. wait for isCompleted
  5. try gas orders in four variants, 45 s each, stop at the first one where
     the player's gas counter rises:
        gather      (UC_GATHER + targetIndex)
        rclick      (UC_RIGHT_CLICK_UNIT + targetIndex)
        move+gather (walk to the Extractor, then gather)
        gather_pos  (UC_GATHER with x/y, no targetIndex)
  6. write logs/iN/gas-test-<ts>.json (timeline + verdict) and print a verdict

Exit code 0 only when gas actually increased.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
INPUT_PY = os.path.join(HERE, "..", "input.py")

DRONE, EXTRACTOR, GEYSER = 41, 149, 188
ENABLE_FLAG = 3
FLAG_COMPLETE_MAP, FLAG_USER_INPUT = 0, 1
UC_BUILD, UC_MOVE, UC_GATHER, UC_RIGHT_CLICK_UNIT = 2, 10, 15, 32

# candidate offsets from the geyser tile; the Extractor is 3x2 in BWAPI's
# BUILD_SIZES (4x2 on screen), so the footprint top-left is left/up of it
OFFSETS = [(-2, -1), (0, 0), (-1, -1), (-2, 0), (-1, 0),
           (-3, -1), (-2, -2), (-1, -2), (0, -1), (-3, 0), (-2, 1), (-1, 1)]


class Link(object):
    def __init__(self, port):
        self.port = port
        self.conn = None
        self.buf = b""
        self.last = None

    def accept(self, timeout=180.0):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.port))
        srv.listen(1)
        srv.settimeout(timeout)
        print("[gas] listening on 0.0.0.0:%d" % self.port, flush=True)
        self.conn, addr = srv.accept()
        self.conn.setblocking(False)
        srv.close()
        print("[gas] bridge connected from %s:%d" % addr, flush=True)

    def send(self, *cmds):
        payload = "".join(json.dumps(c) + "\n" for c in cmds)
        self.conn.sendall(payload.encode())

    def poll(self):
        try:
            while True:
                chunk = self.conn.recv(1 << 20)
                if not chunk:
                    return None
                self.buf += chunk
        except BlockingIOError:
            pass
        except OSError:
            pass
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            line = line.strip()
            if line:
                try:
                    self.last = json.loads(line.decode("ascii", "replace"))
                except Exception:
                    pass
        return self.last

    def wait(self, timeout, step=0.1):
        """Sleep `timeout` seconds while draining, return the newest state.

        It must really sleep: the bridge streams 10 states/s, so a "return on
        the first poll" version turned every pacing loop into a busy loop and
        wrote a 100k-line timeline into the evidence JSON.
        """
        t0 = time.time()
        st = self.poll()
        while time.time() - t0 < timeout:
            time.sleep(step)
            st = self.poll() or st
        return st if st is not None else self.last


def mine(st):
    return [u for u in st.get("units", []) if u["player"] == st["self"]]


def me(st):
    for p in st.get("players", []):
        if p["id"] == st["self"]:
            return p
    return {}


def d2(a, b):
    return (a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2


def dump(st, link, tag=""):
    p = me(st)
    mine_u = mine(st)
    gys = [u for u in st.get("units", []) if u["type"] == GEYSER]
    print("[gas] %s frame=%s inGame=%s min=%s gas=%s sup=%s/%s units=%d "
          "geysers=%s drones=%d" % (
              tag, st.get("frame"), st.get("inGame"), p.get("minerals"),
              p.get("gas"), p.get("supplyUsed"), p.get("supplyTotal"),
              len(st.get("units", [])), [(u["index"], u["x"], u["y"]) for u in gys],
              len([u for u in mine_u if u["type"] == DRONE])), flush=True)


def click(instance, x, y):
    subprocess.call([sys.executable, INPUT_PY, "--instance", str(instance),
                     "click", str(x), str(y)], stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", type=int, default=1, choices=(1, 2))
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--seconds", type=float, default=420.0)
    ap.add_argument("--click", default="196,262",
                    help="screen position of the Tips dialog OK button")
    ap.add_argument("--out", default="")
    ap.add_argument("--drones", type=int, default=1,
                    help="how many drones to put on gas (1 = the minimal proof)")
    ap.add_argument("--shot", default="",
                    help="save a screenshot next to the JSON when gas rises")
    args = ap.parse_args()
    if args.port is None:
        args.port = 2018 + args.instance
    out_dir = os.path.join(HERE, "logs", "i%d" % args.instance)
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out_path = args.out or os.path.join(out_dir, "gas-test-%s.json" % ts)
    events = []

    def record(kind, **kw):
        ev = {"t": round(time.time() - t_start, 2), "kind": kind}
        ev.update(kw)
        events.append(ev)
        return ev

    t_start = time.time()
    link = Link(args.port)
    link.accept()

    # --- phase 1: flags + in game ---------------------------------------
    link.send({"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_USER_INPUT},
              {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_COMPLETE_MAP})
    click_xy = None
    if args.click.strip():
        a, b = args.click.split(",")
        click_xy = (int(a), int(b))
    st = None
    last_click = 0.0
    t0 = time.time()
    # The Tips dialog leaves frameCount at 0 *and* keeps the BWAPI handshake
    # from finishing, so there is no state to react to: click on wall clock
    # from the very first second, otherwise the bridge never gets a greeting.
    while time.time() - t0 < 300:
        st = link.wait(0.5)
        if st is not None and st.get("inGame") and st.get("frame", 0) > 0:
            break
        if click_xy and time.time() - last_click > 3.0:
            click(args.instance, *click_xy)
            last_click = time.time()
            print("[gas] click %s (frame=%s)" % (
                click_xy, st.get("frame") if st else "no-state"), flush=True)
    if not st or not st.get("inGame") or st.get("frame", 0) <= 0:
        raise SystemExit("[gas] never entered the game (last frame=%s)" % (
            st.get("frame") if st else None))
    record("in_game", frame=st["frame"], map=st.get("map"),
           startLocations=st.get("startLocations"))
    dump(st, link, "start")

    mine_u = mine(st)
    hives = [u for u in mine_u if u["type"] in (131, 132, 133)]
    gys = [u for u in st.get("units", []) if u["type"] == GEYSER]
    if not hives or not gys:
        raise SystemExit("[gas] no hatchery or no geyser in state")
    h = hives[0]
    g = min(gys, key=lambda u: d2(u, h))
    record("geometry", hatch={"x": h["x"], "y": h["y"]},
           geyser={"index": g["index"], "x": g["x"], "y": g["y"],
                   "tile": [g["x"] // 32, g["y"] // 32]},
           other_geysers=[{"x": u["x"], "y": u["y"]} for u in gys])
    print("[gas] hatch=(%d,%d) geyser=(%d,%d) tile=(%d,%d)" % (
        h["x"], h["y"], g["x"], g["y"], g["x"] // 32, g["y"] // 32), flush=True)

    # --- phase 2: place the Extractor -----------------------------------
    gx, gy = g["x"] // 32, g["y"] // 32
    placed = None
    for k, (ox, oy) in enumerate(OFFSETS):
        if time.time() - t_start > args.seconds - 60:
            break
        st = link.wait(0.2)
        mine_u = mine(st)
        ex = [u for u in mine_u if u["type"] == EXTRACTOR]
        if ex:
            placed = ex[0]
            break
        drones = [u for u in mine_u if u["type"] == DRONE]
        if not drones:
            time.sleep(1)
            continue
        p = me(st)
        if p.get("minerals", 0) < 50:
            time.sleep(1)
            continue
        dr = min(drones, key=lambda u: d2(u, {"x": gx * 32, "y": gy * 32}))
        tx, ty = gx + ox, gy + oy
        link.send({"cmd": "build", "unit": dr["index"], "x": tx, "y": ty,
                   "extra": EXTRACTOR})
        record("build_sent", try_idx=k, offset=[ox, oy], tile=[tx, ty],
               drone=dr["index"], minerals=p.get("minerals"))
        print("[gas] build try=%d offset=(%d,%d) tile=(%d,%d) drone=%d" % (
            k, ox, oy, tx, ty, dr["index"]), flush=True)
        # watch this attempt for 8 s: does an Extractor appear at all?
        t_try = time.time()
        while time.time() - t_try < 8.0:
            st = link.wait(0.5)
            ex = [u for u in mine(st) if u["type"] == EXTRACTOR]
            d = [u for u in mine(st) if u["index"] == dr["index"]]
            if ex:
                placed = ex[0]
                break
            print("[gas]   try=%d %.1fs drone=(%s) order=%s" % (
                k, time.time() - t_try,
                (d[0]["x"], d[0]["y"]) if d else None,
                d[0]["order"] if d else None), flush=True)
        if placed:
            record("build_accepted", try_idx=k, offset=[ox, oy], tile=[tx, ty],
                   extractor={"index": placed["index"], "x": placed["x"],
                              "y": placed["y"], "isCompleted": placed.get("isCompleted")})
            break
        record("build_rejected", try_idx=k, offset=[ox, oy], tile=[tx, ty])

    if not placed:
        record("verdict", ok=False, why="extractor never placed")
        dump(st, link, "end")
        with open(out_path, "w") as f:
            json.dump({"verdict": {"ok": False, "why": "extractor never placed"},
                       "events": events}, f, indent=1)
        print("[gas] FAIL: extractor never placed -> %s" % out_path)
        return 1

    # --- phase 3: wait until the Extractor is completed ------------------
    ex_index = placed["index"]
    t0 = time.time()
    completed = False
    while time.time() - t0 < 150:
        st = link.wait(0.5)
        cur = [u for u in mine(st) if u["index"] == ex_index]
        gas = me(st).get("gas", 0)
        print("[gas] building %.1fs extractor=%s gas=%d" % (
            time.time() - t0, (cur[0]["isCompleted"] if cur else "gone"), gas),
            flush=True)
        if cur and cur[0].get("isCompleted"):
            completed = True
            break
        if not cur and time.time() - t0 > 20:
            break
    record("extractor_completed", ok=completed, index=ex_index,
           seconds=round(time.time() - t0, 1))
    if not completed:
        dump(st, link, "end")
        with open(out_path, "w") as f:
            json.dump({"verdict": {"ok": False, "why": "extractor never completed"},
                       "events": events}, f, indent=1)
        print("[gas] FAIL: extractor never completed -> %s" % out_path)
        return 1

    # --- phase 4: four gas-order variants -------------------------------
    st = link.wait(0.5)
    ex = [u for u in mine(st) if u["index"] == ex_index][0]
    variants = ["gather", "rclick", "move_gather", "gather_pos"]
    verdict = {"ok": False, "why": "no variant produced gas"}
    gas0 = me(st).get("gas", 0)

    for variant in variants:
        st = link.wait(0.5)
        mine_u = mine(st)
        drones = sorted([u for u in mine_u if u["type"] == DRONE],
                        key=lambda u: d2(u, ex))
        if not drones:
            break
        pick = drones[:max(1, args.drones)]
        gas_before = me(st).get("gas", 0)
        record("variant_start", variant=variant, gas=gas_before,
               drones=[{"index": d["index"], "order": d["order"]} for d in pick])
        print("[gas] === variant %s gas=%d drones=%s" % (
            variant, gas_before, [d["index"] for d in pick]), flush=True)

        if variant == "move_gather":
            for d in pick:
                link.send({"cmd": "move", "unit": d["index"],
                           "x": ex["x"], "y": ex["y"]})
            time.sleep(6)
            st = link.wait(0.5)
            for d in pick:
                link.send({"cmd": "gather", "unit": d["index"], "target": ex_index})
        else:
            for d in pick:
                if variant == "gather":
                    link.send({"cmd": "gather", "unit": d["index"], "target": ex_index})
                elif variant == "rclick":
                    link.send({"cmd": "right_click_unit", "unit": d["index"],
                               "target": ex_index})
                elif variant == "gather_pos":
                    link.send({"cmd": "gather", "unit": d["index"],
                               "target": -1, "x": ex["x"], "y": ex["y"]})

        t_var = time.time()
        got = False
        timeline = []
        while time.time() - t_var < 45:
            st = link.wait(1.0)
            p = me(st)
            gas = p.get("gas", 0)
            rows = []
            for d in pick:
                cur = [u for u in mine(st) if u["index"] == d["index"]]
                if cur:
                    rows.append({"i": d["index"], "order": cur[0]["order"],
                                 "x": cur[0]["x"], "y": cur[0]["y"],
                                 "d": int(d2(cur[0], ex) ** 0.5)})
            timeline.append({"t": round(time.time() - t_var, 1), "gas": gas,
                             "minerals": p.get("minerals", 0), "drones": rows})
            print("[gas] %s %.0fs gas=%d min=%d drones=%s" % (
                variant, time.time() - t_var, gas, p.get("minerals", 0),
                [(r["i"], r["order"], r["d"]) for r in rows]), flush=True)
            if gas > gas_before:
                got = True
                break
        record("variant_result", variant=variant, gas_before=gas_before,
               gas_after=me(st).get("gas", 0), ok=got, timeline=timeline)
        if got:
            verdict = {"ok": True, "variant": variant,
                       "gas": me(st).get("gas", 0),
                       "gas_gain": me(st).get("gas", 0) - gas0,
                       "drone_orders": [r["order"] for r in rows],
                       "extractor": ex_index}
            break

    if verdict.get("ok") and args.shot:
        # proof shot: the HUD counter and the Extractor in one frame
        subprocess.call([sys.executable, os.path.join(HERE, "..", "shot.py"),
                         "--instance", str(args.instance), args.shot],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[gas] screenshot -> %s" % args.shot, flush=True)

    dump(st, link, "end")
    final = {"verdict": verdict, "start_gas": gas0,
             "final_state": {"frame": st.get("frame"), "minerals": me(st).get("minerals"),
                             "gas": me(st).get("gas"),
                             "supply": [me(st).get("supplyUsed"),
                                        me(st).get("supplyTotal")],
                             "units": [{"index": u["index"], "type": u["type"],
                                        "order": u["order"], "x": u["x"], "y": u["y"],
                                        "isCompleted": u.get("isCompleted")}
                                       for u in mine(st)]},
             "events": events}
    with open(out_path, "w") as f:
        json.dump(final, f, indent=1)
    print("[gas] verdict: %s" % json.dumps(verdict, ensure_ascii=False), flush=True)
    print("[gas] evidence -> %s" % out_path)
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
