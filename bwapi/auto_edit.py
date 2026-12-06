#!/usr/bin/env python3
"""Auto-edit a recorded BWAPI AI game into a short, watchable video.

Input (produced by record.sh):
  --clocked  agent log with wall-clock stamps: "<epoch>\\t<log line>"
  --game     game video MP4 (record.py, VNC of the VM screen)
  --tmux     tmux video MP4 (tmux_rec.py, the sc-llm reasoning window)

What it does
  1. finds "important" moments in the log ([combat] [defense] [push]
     [event] [game] [restart] [filter]) and "mild" ones ([macro] [build]
     [stage] [llm] ...)
  2. gaps between important moments with NO events at all for more than
     --boring-threshold seconds are boring -> sped up to --fast x
     gaps that only have mild economic chatter -> --mild-fast x
     segments that contain combat -> slowed to --combat-speed x
  3. composes game video + tmux picture-in-picture (bottom-right),
     shows a "加速 Nx" badge while a segment is sped up
  4. caps the total length at --max-duration (15s-3min for shorts)

    python3 auto_edit.py --clocked rec.log --game game.mp4 \
        --tmux tmux.mp4 --out final.mp4
"""

import argparse
import json
import os
import re
import subprocess
import sys

FFMPEG = os.environ.get("FFMPEG", "/usr/local/bin/ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "/usr/local/bin/ffprobe")
DEFAULT_FONT = "/System/Library/Fonts/PingFang.ttc"

IMPORTANT = {"combat", "defense", "push", "event", "game", "restart",
             "filter", "nuke"}
MILD = {"macro", "build", "stage", "llm", "camera", "strategy", "expand",
        "gas", "overlord", "harass", "link"}
TAG_RE = re.compile(r"^\[([a-z_]+)\]")


def log(msg):
    sys.stderr.write("[auto_edit] %s\n" % msg)
    sys.stderr.flush()


def probe(path):
    """(duration, fps, width, height) of an mp4 via ffprobe."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=duration,r_frame_rate,width,height",
         "-of", "json", path],
        capture_output=True, text=True)
    if out.returncode != 0:
        return None, None, None, None
    try:
        st = json.loads(out.stdout)["streams"][0]
        num, den = st["r_frame_rate"].split("/")
        return (float(st.get("duration", 0)), float(num) / float(den),
                int(st.get("width", 640)), int(st.get("height", 480)))
    except Exception:
        return None, None, None, None


def read_start_epoch(video):
    """start_epoch from a recorder's .stats.json, or None."""
    try:
        with open(video + ".stats.json") as f:
            return json.load(f).get("start_epoch")
    except Exception:
        return None


def read_clocked(path):
    """[(epoch, tag, mild)] from the stamped log."""
    events = []
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            try:
                epoch = float(parts[0])
            except ValueError:
                continue
            m = TAG_RE.match(parts[1])
            tag = m.group(1) if m else "other"
            events.append((epoch, tag, tag in MILD))
    return events


def build_segments(events, t0, t1, threshold, fast, mild_fast, combat_speed):
    """[(start, end, speed, has_combat)] covering [t0, t1].

    Anchors are important moments; a gap between anchors is boring when it
    holds no events at all, mild-only when it holds only economic chatter.
    """
    anchors = [e for e in events if e[1] in IMPORTANT and t0 <= e[0] <= t1]
    if not anchors:
        return [(t0, t1, fast, False)]

    segs = []
    start = anchors[0][0] - 2.0
    if start < t0:
        start = t0
    for i, (epoch, tag, _) in enumerate(anchors):
        end = anchors[i + 1][0] if i + 1 < len(anchors) else t1
        gap = end - epoch
        inside = [e for e in events if epoch < e[0] <= end]
        has_combat = any(e[1] == "combat" for e in inside)
        if gap > threshold and not any(e[2] for e in inside):
            speed = fast                       # pure dead time
        elif gap > threshold:
            speed = mild_fast                  # only macro/llm chatter
        else:
            speed = 1.0
        if has_combat and gap > 1.0:
            speed = combat_speed               # dramatic slow-mo
        segs.append((start, end, speed, has_combat))
        start = end
    # lead-in before the first anchor (menu / loading screen)
    if segs and segs[0][0] > t0:
        segs[0] = (t0, segs[0][1], segs[0][2], segs[0][3])
    return segs


def merge(segs):
    out = []
    for s in segs:
        if out and out[-1][2] == s[2] and abs(out[-1][1] - s[0]) < 1e-6:
            out[-1][1] = s[1]
        else:
            out.append(list(s))
    return [tuple(s) for s in out]


def fit_budget(segs, max_dur):
    """Shrink boring segments until the output fits max_dur.

    ffmpeg's actual output can run a few seconds longer than the estimate
    (fps rounding in concat), so target a little under the cap."""
    target = max_dur * 0.95
    while True:
        total = sum((e - s) / sp for s, e, sp, _ in segs)
        if total <= target:
            return segs, total
        boring = [(s, e, sp) for s, e, sp, c in segs if sp > 1.0 and not c]
        if not boring:
            return segs, total
        # trim 1s off the source span of the longest boring segment
        s, e, sp = max(boring, key=lambda x: x[1] - x[0])
        if e - s <= 2.0:
            return segs, total
        segs = [list(x) for x in segs]
        for i, x in enumerate(segs):
            if x[0] == s and x[2] == sp and not x[3]:
                segs[i][1] = x[1] - 1.0
                break
        segs = merge(segs)


def speed_chain(in_idx, segs, fps, vid_dur, out_label):
    """ffmpeg filter fragment that speeds each segment and concatenates.

    in_idx is the 0-based input index ([0:v], [1:v], ...), out_label is the
    output pad name (e.g. "g_out").
    """
    parts = []
    offset = 0.0
    for s, e, sp, _ in segs:
        s = max(0.0, min(s, vid_dur))
        e = max(s + 0.05, min(e, vid_dur))
        if e <= s:
            continue
        parts.append("[%d:v]trim=start=%.3f:end=%.3f,"
                     "setpts=(PTS-STARTPTS)/%.4f+%.3f[v%d]"
                     % (in_idx, s, e, sp, offset, len(parts)))
        offset += (e - s) / sp
    if not parts:
        return None, 0.0
    n = len(parts)
    chain = ";".join(parts)
    chain += ";" + "".join("[v%d]" % i for i in range(n)) + \
        "concat=n=%d:v=1:a=0,fps=%.2f[%s]" % (n, fps, out_label)
    return chain, offset


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clocked", required=True,
                    help="stamped agent log from record.sh")
    ap.add_argument("--game", required=True)
    ap.add_argument("--tmux", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--boring-threshold", type=float, default=10.0)
    ap.add_argument("--fast", type=float, default=5.0)
    ap.add_argument("--mild-fast", type=float, default=2.0)
    ap.add_argument("--combat-speed", type=float, default=0.5)
    ap.add_argument("--max-duration", type=float, default=180.0)
    ap.add_argument("--pip", type=float, default=0.30,
                    help="PiP height as a fraction of the game video")
    ap.add_argument("--font", default=DEFAULT_FONT)
    args = ap.parse_args()

    events = read_clocked(args.clocked)
    if not events:
        log("no stamped lines found in %s" % args.clocked)
        return 1
    game_dur, game_fps, game_w, game_h = probe(args.game)
    if not game_dur:
        log("cannot probe game video %s" % args.game)
        return 1
    game_epoch = read_start_epoch(args.game)
    if game_epoch is None:
        log("warning: %s.stats.json missing start_epoch, timeline may "
            "be misaligned" % args.game)

    # everything is expressed in seconds since the game video started
    t0, t1 = 0.0, game_dur
    ev_local = [(e[0] - game_epoch, e[1], e[2]) for e in events
                if game_epoch is None or e[0] >= game_epoch]

    segs = build_segments(ev_local, t0, t1, args.boring_threshold,
                          args.fast, args.mild_fast, args.combat_speed)
    segs = merge(segs)
    segs, total = fit_budget(segs, args.max_duration)
    log("segments: %s" % "; ".join(
        "%.1f-%.1f@%.1fx%s" % (s, e, sp, " combat" if c else "")
        for s, e, sp, c in segs))
    log("output duration ~%.1fs" % total)
    if total < 1.0:
        log("nothing worth publishing")
        return 1

    game_chain, game_out_dur = speed_chain(0, segs, game_fps, game_dur, "g_out")
    if game_chain is None:
        log("empty speed chain for the game video")
        return 1

    filters = [game_chain]
    inputs = ["-i", args.game]
    out_label = "g_out"
    if args.tmux and os.path.exists(args.tmux):
        tmux_dur, tmux_fps, _, _ = probe(args.tmux)
        if tmux_dur:
            m_epoch = read_start_epoch(args.tmux)
            if m_epoch is not None:
                segs_m = merge(build_segments(
                    [(e[0] - m_epoch, e[1], e[2]) for e in events
                     if e[0] >= m_epoch], 0.0, tmux_dur,
                    args.boring_threshold, args.fast, args.mild_fast,
                    args.combat_speed))
            else:
                segs_m = segs
            tmux_chain, _ = speed_chain(1, segs_m, tmux_fps, tmux_dur, "t_out")
            if tmux_chain:
                filters.append(tmux_chain)
                inputs = ["-i", args.game, "-i", args.tmux]
                pip_h = max(90, int(game_h * args.pip))
                filters.append("[g_out]split[g1][g2]")
                filters.append(
                    "[t_out]scale=-2:%d,drawbox=x=0:y=0:w=iw:h=ih:"
                    "color=white@0.6:thickness=2,setsar=1[t_scaled]" % pip_h)
                filters.append(
                    "[g2][t_scaled]overlay=W-w-14:H-h-14:shortest=0[v_pip]")
                filters.append("[g1][v_pip]overlay=0:0[v_base]")
                out_label = "v_base"
        else:
            log("tmux video unreadable, composing game only")

    # "加速 Nx" badges while a segment runs faster than real time
    prev = out_label
    t_badge = 0.0
    for i, (s, e, sp, _) in enumerate(segs):
        if sp > 1.05:
            d = e - s
            filters.append(
                "[%s]drawtext=fontfile=%s:text='加速 %.0fx':fontsize=22:"
                "fontcolor=yellow:box=1:boxcolor=black@0.6:x=14:y=14:"
                "enable='between(t,%.3f,%.3f)'[b%d]"
                % (prev, args.font, sp, t_badge, t_badge + d / sp, i))
            prev = "b%d" % i
        t_badge += (e - s) / sp

    cmd = [FFMPEG, "-hide_banner", "-loglevel", "warning", "-y"] + inputs + [
        "-filter_complex", ";".join(filters),
        "-map", "[%s]" % prev,
        "-t", "%.3f" % total,
        "-c:v", "libx264", "-preset", "medium", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", args.out]
    log("ffmpeg -filter_complex ...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        log("ffmpeg failed:\n%s" % res.stderr[-2000:])
        return 1

    report = {"out": os.path.abspath(args.out),
              "game": args.game, "tmux": args.tmux,
              "duration_in": round(game_dur, 1),
              "duration_out": round(total, 1),
              "segments": [{"start": s, "end": e, "speed": sp,
                           "combat": c} for s, e, sp, c in segs]}
    with open(os.path.splitext(args.out)[0] + ".segments.json", "w") as f:
        json.dump(report, f, indent=1)
    log("done: %s (%.1fs)" % (args.out, total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
