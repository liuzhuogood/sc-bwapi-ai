#!/usr/bin/env python3
"""Burn the two agents' plain-language strategy logs into the versus video.

The strategy logs are written by agent.py on this same host (one
`[<sec>] 阶段: ... | 想法: ... | 动作: ...` line per decision round) and the
first line of each log carries the wall clock of the agent start.  record.py
writes `start_epoch` into its `*.stats.json`, so a log line maps to video time
as `agent_start + t - record_start` (both clocks are on 10.0.0.12).

    ./subtitles.py --left  logs/i1/strategy-X.log --right logs/i2/strategy-Y.log \
                   --left-meta videos/versus_i1.stats.json \
                   --right-meta videos/versus_i2.stats.json \
                   --video videos/versus_raw.mp4 --out-video videos/versus2.mp4

Two events per moment: i1 bottom-left, i2 bottom-right, single line each,
semi-transparent black box, hugging the bottom edge.
"""

import argparse
import json
import os
import re
import subprocess
import sys

FFMPEG = os.environ.get("FFMPEG", "/usr/local/bin/ffmpeg")
LINE_RE = re.compile(r"^\[(\d+(?:\.\d+)?)s\]\s*(.*)$")


def parse_log(path):
    """[(agent_seconds, stage, idea, action, blocked)] plus the start epoch."""
    start = None
    rows = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            raw = raw.rstrip("\n")
            if raw.startswith("# start"):
                try:
                    start = float(raw.split()[2])
                except (IndexError, ValueError):
                    pass
                continue
            m = LINE_RE.match(raw)
            if not m:
                continue
            stage = idea = action = blocked = ""
            for part in m.group(2).split("|"):
                part = part.strip()
                if part.startswith("阶段:"):
                    stage = part[3:].strip()
                elif part.startswith("想法:"):
                    idea = part[3:].strip()
                elif part.startswith("动作:"):
                    action = part[3:].strip()
                elif part.startswith("卡点:"):
                    blocked = part[3:].strip()
            if stage:
                rows.append((float(m.group(1)), stage, idea, action, blocked))
    return start, rows


def compact(body):
    """Turn a raw command list into something readable in one line."""
    parts = [p.strip() for p in re.split(r"[、,，]", body) if p.strip()]
    farm = sum(1 for p in parts if "农民#" in p and "采矿" in p)
    out = ["%d 个农民采矿" % farm] if farm else []
    for p in parts:
        if "农民#" in p:
            continue
        out.append(p.replace("训练", "补").replace("建造", "造"))
    # collapse repeats: 补刺蛇、补刺蛇 -> 补刺蛇×2
    merged = []
    for item in out:
        for i, (name, n) in enumerate(merged):
            if name == item:
                merged[i] = (name, n + 1)
                break
        else:
            merged.append((item, 1))
    out = ["%s×%d" % (name, n) if n > 1 else name for name, n in merged]
    return "、".join(out) or body


def sub_text(row, use_idea, maxchars):
    _, stage, idea, action, blocked = row
    body = idea if (use_idea and idea) else action
    if body in ("", "观望（资源/兵种未就绪）"):
        body = idea
    if body in ("", "观望（资源/兵种未就绪）"):
        body = blocked or "运营中"
    body = compact(body)
    txt = "%s｜%s" % (stage, body)
    if len(txt) > maxchars:
        txt = txt[:maxchars - 1] + "…"
    return txt


def ass_time(sec):
    if sec < 0:
        sec = 0.0
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = sec % 60
    return "%d:%02d:%05.2f" % (h, m, s)


def build_events(log_path, meta_path, use_idea, maxchars, duration):
    start, rows = parse_log(log_path)
    if start is None:
        raise SystemExit("%s: no '# start <epoch>' header" % log_path)
    meta = json.load(open(meta_path))
    rec_start = meta["start_epoch"]
    events = []
    for i, row in enumerate(rows):
        t0 = start + row[0] - rec_start
        t1 = (start + rows[i + 1][0] - rec_start
              if i + 1 < len(rows) else duration)
        if t0 < 0:
            t0 = 0.0
        if t1 <= 0 or t0 >= duration:
            continue
        t1 = min(t1, duration, t0 + 8.0)
        if t1 - t0 < 0.3:
            continue
        events.append((t0, t1, sub_text(row, use_idea, maxchars)))
    return events


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: L,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H{alpha},0,0,0,0,100,100,0,0,3,5,0,1,152,0,9,1
Style: R,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H{alpha},0,0,0,0,100,100,0,0,3,5,0,3,0,10,9,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_ass(path, left, right, width, height, font, size, alpha):
    with open(path, "w", encoding="utf-8") as f:
        f.write(ASS_HEAD.format(w=width, h=height, font=font, size=size,
                                alpha=alpha))
        for t0, t1, txt in left:
            f.write("Dialogue: 0,%s,%s,L,,0,0,0,,%s\n" % (
                ass_time(t0), ass_time(t1), txt))
        for t0, t1, txt in right:
            f.write("Dialogue: 0,%s,%s,R,,0,0,0,,%s\n" % (
                ass_time(t0), ass_time(t1), txt))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--left", required=True, help="i1 strategy log")
    ap.add_argument("--right", required=True, help="i2 strategy log")
    ap.add_argument("--left-meta", required=True, help="i1 record stats json")
    ap.add_argument("--right-meta", required=True, help="i2 record stats json")
    ap.add_argument("--out", default="subs.ass")
    ap.add_argument("--video", default=None, help="input video to burn into")
    ap.add_argument("--out-video", default=None)
    ap.add_argument("--font", default="Hiragino Sans")
    ap.add_argument("--fontsize", type=int, default=19)
    ap.add_argument("--alpha", default="99000000",
                    help="ASS back colour (AABBGGRR), 99 = 60%% opaque black")
    ap.add_argument("--maxchars", type=int, default=34,
                    help="characters per side before an ellipsis")
    ap.add_argument("--fields", default="action", choices=["action", "idea"],
                    help="which part of the strategy line to show")
    ap.add_argument("--crf", type=int, default=22)
    args = ap.parse_args()

    left_meta = json.load(open(args.left_meta))
    duration = min(left_meta.get("seconds", 1e9),
                   json.load(open(args.right_meta)).get("seconds", 1e9))
    left = build_events(args.left, args.left_meta, args.fields == "idea",
                        args.maxchars, duration)
    right = build_events(args.right, args.right_meta, args.fields == "idea",
                         args.maxchars, duration)
    width, height = 1280, 480
    write_ass(args.out, left, right, width, height, args.font, args.fontsize,
              args.alpha)
    print("[subs] %d left + %d right events -> %s" % (len(left), len(right),
                                                     args.out))
    for t0, t1, txt in left[:5]:
        print("  L %6.1f-%6.1f %s" % (t0, t1, txt))
    for t0, t1, txt in right[:5]:
        print("  R %6.1f-%6.1f %s" % (t0, t1, txt))

    if args.video and args.out_video:
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "warning", "-y",
               "-i", args.video,
               "-vf", "ass=%s" % os.path.abspath(args.out),
               "-an", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", str(args.crf), "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", args.out_video]
        print("[subs] " + " ".join(cmd))
        rc = subprocess.call(cmd)
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
