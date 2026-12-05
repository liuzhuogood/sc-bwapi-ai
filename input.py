#!/usr/bin/env python3
"""Send mouse and keyboard input to the Windows XP guest (SC-XP-1) over VNC.

The VM's built-in VNC server (RemoteDisplay.vnc.*) receives pointer/keyboard
events and injects them as if they came from the VMware console.  One TCP
connection is reused for every action on the command line, so a whole gesture
costs a few milliseconds.

Actions (processed left to right):
    move X Y              move pointer
    click [X Y]           left click (with X Y: move first)
    rclick [X Y]          right click
    dblclick [X Y]        double click
    down [X Y]            press left button (drag start)
    up   [X Y]            release left button (drag end)
    key  COMBO            e.g. key enter, key ctrl+a, key alt+f4, key F2
    type TEXT             type text ("\\n" = Enter, "\\t" = Tab)
    sleep SECONDS         pause between actions

Examples:
    ./input.py click 20 467                      # XP Start button
    ./input.py move 320 240 click 320 240
    ./input.py key win type "notepad" key enter
    ./input.py type "show me units" key enter
"""

import argparse
import json
import os
import shlex
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import vnc  # noqa: E402

VNC_HOST = os.environ.get("SC_VNC_HOST", "127.0.0.1")
VNC_PORT = int(os.environ.get("SC_VNC_PORT", "15900"))
VNC_PASS = os.environ.get("SC_VNC_PASS", "1")
POINTER_STATE = os.environ.get("SC_POINTER_STATE", "/tmp/sc-xp-pointer.json")
sys.path.insert(0, HERE)
import sc_instance  # noqa: E402


def save_pointer(pos):
    try:
        with open(POINTER_STATE, "w") as f:
            json.dump({"x": pos[0], "y": pos[1]}, f)
    except Exception:
        pass


def run_actions(client, tokens, delay=0.03):
    i = 0
    pos = [0, 0]
    moved = False

    def num(tok):
        return int(float(tok))

    def take_xy():
        nonlocal i
        if i + 1 < len(tokens):
            tok = tokens[i].lstrip("-")
            if tok.isdigit() and tokens[i + 1].lstrip("-").isdigit():
                pos[0], pos[1] = num(tokens[i]), num(tokens[i + 1])
                i += 2
                client.move(pos[0], pos[1])
                moved = True

    while i < len(tokens):
        act = tokens[i].lower()
        i += 1
        if act == "move":
            take_xy()
        elif act in ("click", "rclick", "dblclick"):
            take_xy()
            button = 3 if act == "rclick" else 1
            client.click(pos[0], pos[1], button)
            if act == "dblclick":
                client.click(pos[0], pos[1], button)
        elif act in ("down", "up"):
            take_xy()
            if act == "down":
                client.mouse_down(pos[0], pos[1], 1)
            else:
                client.mouse_up(pos[0], pos[1], 1)
        elif act == "key":
            spec = tokens[i]
            i += 1
            # a single token may hold a comma separated list: key enter,tab
            for one in spec.split(","):
                vnc.press_combo(client, one, delay)
        elif act == "type":
            text = tokens[i]
            i += 1
            text = text.replace("\\n", "\n").replace("\\t", "\t")
            vnc.type_text(client, text, delay)
        elif act == "sleep":
            secs = float(tokens[i])
            i += 1
            time.sleep(secs)
        else:
            raise SystemExit("unknown action: %r" % act)
    if moved:
        save_pointer(pos)


def main():
    ap = argparse.ArgumentParser(
        description="Send mouse/keyboard to the XP guest over the VM's VNC channel.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    ap.add_argument("actions", nargs=argparse.REMAINDER,
                    help="action list, see description")
    ap.add_argument("--host", default=VNC_HOST)
    ap.add_argument("--instance", type=int, choices=(1, 2), default=None,
                    help="SC-XP-N instance (picks its VNC port)")
    ap.add_argument("--port", type=int, default=None, help="VNC port override")
    ap.add_argument("--password", default=VNC_PASS)
    ap.add_argument("--delay", type=float, default=0.02,
                    help="per key delay in seconds (default 0.02)")
    args = ap.parse_args()

    global POINTER_STATE
    if args.instance is not None:
        args.port = sc_instance.vnc_port(args.instance)
    if args.port is None:
        args.port = VNC_PORT
    POINTER_STATE = "/tmp/sc-xp-pointer-%d.json" % args.port

    tokens = args.actions
    if tokens and tokens[0] == "--":
        tokens = tokens[1:]
    if not tokens:
        ap.print_help()
        return 2

    t0 = time.time()
    client = vnc.VNC(args.host, args.port, args.password, timeout=10).connect()
    try:
        run_actions(client, tokens, args.delay)
    finally:
        client.close()
    print("ok  %.3fs" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
