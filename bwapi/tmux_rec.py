#!/usr/bin/env python3
"""Record the sc-llm tmux session (the AI's LLM reasoning) to an MP4.

Each frame: `tmux capture-pane` text is written to a text file and drawn
onto a black canvas by ffmpeg's drawtext filter (reload=1 re-reads the
file on every frame).  No PIL / no extra deps, pure ffmpeg + tmux.

    python3 tmux_rec.py --out videos/tmux.mp4 --seconds 480

Writes <out>.stats.json (start_epoch etc.) so auto_edit.py can align this
video's timeline with the game video.
"""

import argparse
import json
import os
import subprocess
import sys
import time

FFMPEG = os.environ.get("FFMPEG", "/usr/local/bin/ffmpeg")
DEFAULT_FONT = "/System/Library/Fonts/PingFang.ttc"


def log(msg):
    sys.stderr.write("[tmux_rec] %s\n" % msg)
    sys.stderr.flush()


def capture(session):
    """Visible pane of the tmux session as text (top to bottom)."""
    out = subprocess.run(["tmux", "capture-pane", "-p", "-t", session],
                         capture_output=True, text=True, timeout=10)
    if out.returncode != 0:
        raise RuntimeError("tmux capture-pane failed: %s"
                           % out.stderr.strip()[:200])
    return out.stdout


def render_text(lines, wrap):
    """Wrap + trim the pane into drawtext-friendly text."""
    import textwrap
    out = []
    for ln in lines:
        ln = ln.rstrip()
        if not ln:
            continue
        for piece in textwrap.wrap(ln, width=wrap) or [ln]:
            out.append(piece)
        out.append("")  # blank line between pane rows
    while out and not out[-1]:
        out.pop()
    # keep the newest rows at the bottom: drop from the top
    return out[-40:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", default="sc-llm")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, default=480.0)
    ap.add_argument("--fps", type=float, default=4.0,
                    help="pane updates per second (2-6 is plenty)")
    ap.add_argument("--font", default=DEFAULT_FONT)
    ap.add_argument("--fontsize", type=int, default=16)
    ap.add_argument("--wrap", type=int, default=70,
                    help="chars per line before wrapping")
    ap.add_argument("--crf", type=int, default=23)
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args()

    if subprocess.run(["tmux", "has-session", "-t", args.session],
                      capture_output=True).returncode != 0:
        log("tmux session %r not found" % args.session)
        return 1

    # first capture decides the canvas size (like record.py does for VNC)
    try:
        raw = capture(args.session)
    except Exception as exc:
        log("first capture failed: %s" % exc)
        return 1
    textfile = os.path.join(os.path.dirname(os.path.abspath(args.out)),
                            ".tmux_text_%d.txt" % os.getpid())
    rows = min(len(render_text(raw.splitlines(), args.wrap)), 40)
    w, h = 900, rows * (args.fontsize + 6) + 16
    log("pane rows=%d canvas=%dx%d fps=%.1f" % (rows, w, h, args.fps))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    vf = ("drawtext=fontfile=%(f)s:textfile=%(t)s:reload=1:"
          "fontsize=%(s)d:fontcolor=white:box=1:boxcolor=0x101418@0.92:"
          "line_spacing=4:x=10:y=8" % {"f": args.font, "t": textfile,
                                       "s": args.fontsize})
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "warning", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (w, h), "-framerate", str(args.fps), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", str(args.crf), "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", args.out]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    black = bytearray(w * h * 3)

    stop = {"flag": False}

    def on_signal(signum, frame):
        stop["flag"] = True

    import signal
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_signal)

    frames = errors = 0
    start = time.time()
    deadline = start + args.seconds
    interval = 1.0 / args.fps
    next_at = start
    try:
        while time.time() < deadline and not stop["flag"]:
            wait = next_at - time.time()
            if wait > 0:
                time.sleep(wait)
            next_at += interval
            try:
                txt = render_text(capture(args.session).splitlines(),
                                  args.wrap)
                with open(textfile, "w") as f:
                    f.write("\n".join(txt) + "\n")
            except Exception as exc:
                errors += 1
                log("capture error: %s" % exc)
                time.sleep(0.2)
                continue
            try:
                ff.stdin.write(bytes(black))
                frames += 1
            except Exception:
                break
    finally:
        try:
            ff.stdin.close()
        except Exception:
            pass
        rc = ff.wait()
        try:
            os.unlink(textfile)
        except OSError:
            pass
    wall = time.time() - start
    stats = {"out": os.path.abspath(args.out), "width": w, "height": h,
             "fps": args.fps, "seconds": round(wall, 1),
             "start_epoch": round(start, 3), "frames": frames,
             "capture_errors": errors, "ffmpeg_rc": rc}
    with open(args.out + ".stats.json", "w") as f:
        json.dump(stats, f, indent=1)
    log(json.dumps(stats))
    return 0 if rc == 0 and frames > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
