#!/usr/bin/env python3
"""Capture ONLY the Windows XP guest screen of the SC-XP-1 virtual machine.

Two backends:
  vmrun  (default) - VMware VIX captureScreen, ~0.4 s, no macOS desktop pixels
  vnc              - read the VM's built-in VNC framebuffer, ~2.5 s per full frame

Output is the guest framebuffer only (640x480), never the macOS desktop.

Examples:
    ./shot.py /tmp/xp.png
    ./shot.py /tmp/xp.png --via vnc
"""

import argparse
import json
import os
import struct
import subprocess
import sys
import time

VMRUN = os.environ.get(
    "VMRUN", "/Applications/VMware Fusion.app/Contents/Public/vmrun")
VMX = os.environ.get("SC_VMX", os.path.expanduser("~/sc-vm/SC-XP-1.vmx"))
GUEST_USER = os.environ.get("SC_GUEST_USER", "Administrator")
GUEST_PASS = os.environ.get("SC_GUEST_PASS", "1")
VNC_HOST = os.environ.get("SC_VNC_HOST", "127.0.0.1")
VNC_PORT = int(os.environ.get("SC_VNC_PORT", "15900"))
VNC_PASS = os.environ.get("SC_VNC_PASS", "1")
# Last pointer position known to have been sent to the guest (written by input.py).
POINTER_STATE = os.environ.get("SC_POINTER_STATE", "/tmp/sc-xp-pointer.json")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sc_instance  # noqa: E402


def shot_vmrun(path, timeout=20.0):
    cmd = [VMRUN, "-gu", GUEST_USER, "-gp", GUEST_PASS,
           "-T", "ws", "captureScreen", VMX, path]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("vmrun captureScreen failed (%d): %s" % (
            proc.returncode, (proc.stderr or proc.stdout).decode(
                errors="replace").strip()))
    if not os.path.exists(path):
        raise RuntimeError("captureScreen reported success but %s is missing" % path)
    return time.time() - t0


def load_pointer():
    try:
        with open(POINTER_STATE) as f:
            d = json.load(f)
        return int(d["x"]), int(d["y"])
    except Exception:
        return 1, 1


def nudge_pointer(client, settle=0.05):
    """Force VMware's VNC server to push a fresh frame.

    The server only sends rectangles when something changes, and keeps
    answering full-frame requests with the last cached image.  A 1px
    pointer move (and immediate move back) is visually harmless, ends at
    the original position, and makes the server resend the framebuffer.
    """
    x, y = load_pointer()
    x = max(0, min(client.width - 1, x))
    y = max(0, min(client.height - 1, y))
    dx = 1 if x + 1 < client.width else -1
    client.move(x + dx, y)
    time.sleep(settle)
    client.move(x, y)
    time.sleep(settle)


def shot_vnc(path, timeout=20.0, nudge=True):
    sys.path.insert(0, HERE)
    import vnc
    t0 = time.time()
    client = vnc.VNC(VNC_HOST, VNC_PORT, VNC_PASS, timeout=timeout).connect()
    try:
        if nudge:
            nudge_pointer(client)
        client.capture_png(path)
    finally:
        client.close()
    return time.time() - t0


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("output", help="PNG path to write")
    ap.add_argument("--via", choices=("auto", "vnc", "vmrun"), default="auto")
    ap.add_argument("--instance", type=int, choices=(1, 2), default=None,
                    help="SC-XP-N instance (picks its vmx + VNC port)")
    ap.add_argument("--port", type=int, default=None, help="VNC port override")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--no-nudge", action="store_true",
                    help="skip the pointer nudge that refreshes the VNC framebuffer")
    args = ap.parse_args()

    global VMX, VNC_PORT, POINTER_STATE
    if args.instance is not None:
        VMX = sc_instance.vmx(args.instance)
        VNC_PORT = sc_instance.vnc_port(args.instance)
    if args.port is not None:
        VNC_PORT = args.port
    POINTER_STATE = "/tmp/sc-xp-pointer-%d.json" % VNC_PORT

    order = {"auto": ("vnc", "vmrun"), "vnc": ("vnc",),
             "vmrun": ("vmrun",)}[args.via]
    errors = []
    elapsed = None
    for backend in order:
        if backend == "vnc":
            fn = lambda out, t: shot_vnc(out, t, nudge=not args.no_nudge)
        else:
            fn = shot_vmrun
        try:
            elapsed = fn(args.output, args.timeout)
            break
        except Exception as exc:
            errors.append("%s: %s" % (backend, exc))
            if backend == order[-1]:
                print("ERROR: " + " | ".join(errors), file=sys.stderr)
                return 1

    size = png_size(args.output)
    dims = "%dx%d" % size if size else "unknown size"
    print("%s  %s  %.3fs" % (args.output, dims, elapsed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
