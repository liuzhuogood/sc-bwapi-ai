#!/usr/bin/env python3
"""Record the Windows XP guest screen of SC-XP-1 into an H.264 MP4.

Frames come from VMware's built-in VNC server (only the guest framebuffer,
never the macOS desktop) and are piped as raw rgb24 into ffmpeg.  A fresh VNC
connection is opened per frame, so at most one capture connection exists at a
time and a stale framebuffer can never survive a reconnect.

The capture loop runs at whatever rate the VNC server delivers (~6-9 fps at
640x480) and duplicates frames so the MP4 always plays back in real time at
--fps (default 12).

    ./record.py --out videos/demo.mp4 --seconds 240
"""

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import vnc  # noqa: E402  (~/sc-vm/ai/vnc.py)

FFMPEG = os.environ.get("FFMPEG", "/usr/local/bin/ffmpeg")


def log(msg):
    sys.stderr.write("[record] %s\n" % msg)
    sys.stderr.flush()


def grab(host, port, password, timeout):
    c = vnc.VNC(host, port, password, timeout=timeout).connect()
    try:
        return c.capture_rgb()
    finally:
        c.close()


class Grabber(object):
    """Frame source: a fresh VNC connection per frame (default, immune to stale
    framebuffers) or one persistent connection with incremental updates, which
    is far lighter on the guest when two VMs are recorded at once."""

    def __init__(self, host, port, password, timeout, persistent=False):
        self.args = (host, port, password, timeout)
        self.persistent = persistent
        self.conn = None

    def grab(self):
        if not self.persistent:
            return grab(*self.args)
        host, port, password, timeout = self.args
        if self.conn is None:
            self.conn = vnc.VNC(host, port, password, timeout=timeout).connect()
            got = self.conn.capture_rgb()
            return got
        try:
            return self.conn.capture_rgb()
        except Exception:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
            raise

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, default=240.0)
    ap.add_argument("--fps", type=int, default=12, help="output frame rate")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--instance", type=int, choices=(1, 2), default=None,
                    help="SC-XP-N instance (picks its VNC port)")
    ap.add_argument("--port", type=int, default=None, help="VNC port override")
    ap.add_argument("--passwd", default="1")
    ap.add_argument("--persistent", action="store_true",
                    help="one VNC connection for the whole run (lighter on the VM)")
    ap.add_argument("--crf", type=int, default=22)
    ap.add_argument("--preset", default="veryfast")
    ap.add_argument("--timeout", type=float, default=10.0)
    args = ap.parse_args()

    import sc_instance
    if args.instance is not None:
        args.port = sc_instance.vnc_port(args.instance)
    if args.port is None:
        args.port = 15900

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)

    # first frame decides the size (and proves the VNC server is reachable)
    w = h = None
    rgb = None
    src = Grabber(args.host, args.port, args.passwd, args.timeout,
                  args.persistent)
    t0 = time.time()
    while time.time() - t0 < 30:
        try:
            w, h, rgb = src.grab()
            break
        except Exception as exc:
            log("waiting for VNC: %s" % exc)
            time.sleep(1.0)
    if not rgb:
        log("no frame from VNC")
        return 1
    log("framebuffer %dx%d, ffmpeg %s" % (w, h, FFMPEG))

    cmd = [FFMPEG, "-hide_banner", "-loglevel", "warning", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (w, h), "-framerate", str(args.fps), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", args.preset,
           "-crf", str(args.crf), "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", args.out]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    frames = dups = errors = 0
    cap_secs = []
    start = last = time.time()
    deadline = start + args.seconds

    def emit(buf, n):
        for _ in range(n):
            ff.stdin.write(buf)

    try:
        emit(rgb, 1)
        frames += 1
        interval = 1.0 / args.fps
        next_at = start + interval
        while time.time() < deadline:
            # pace capture starts to the output rate; if a grab is slower than
            # the interval the duplicate logic below stretches it back to
            # real time
            wait = next_at - time.time()
            if wait > 0:
                time.sleep(wait)
            next_at += interval
            try:
                w2, h2, buf = src.grab()
                if (w2, h2) != (w, h):
                    log("framebuffer resized %dx%d, stopping" % (w2, h2))
                    break
            except Exception as exc:
                errors += 1
                log("frame error: %s" % exc)
                time.sleep(0.2)
                continue
            now = time.time()
            cap_secs.append(now - last)
            last = now
            # duplicate the frame to hold the output at --fps in real time
            n = max(1, min(4, int(round((now - start) * args.fps)) -
                             (frames + dups)))
            emit(buf, n)
            frames += 1
            dups += n - 1
    finally:
        src.close()
        try:
            ff.stdin.close()
        except Exception:
            pass
        rc = ff.wait()
    wall = time.time() - start
    stats = {"out": os.path.abspath(args.out), "width": w, "height": h,
             "fps": args.fps, "seconds": round(wall, 1), "captures": frames,
             "start_epoch": round(start, 3),
             "dups": dups, "write_errors": errors, "ffmpeg_rc": rc,
             "capture_median_s": round(sorted(cap_secs)[len(cap_secs) // 2], 3)
             if cap_secs else None,
             "capture_fps": round(frames / wall, 2) if wall else None}
    with open(os.path.splitext(args.out)[0] + ".stats.json", "w") as f:
        json.dump(stats, f, indent=1)
    log(json.dumps(stats))
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
