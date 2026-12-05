#!/usr/bin/env python3
"""Measure camera smoothing from the bridge's per-frame trace.

Input: a bridge log (C:\\bridge2.log copied to the host) that contains one line
per rendered frame:

    [cam] f=1234 cx=96 cy=2880 tx=352 ty=3138 mode=unit

`cx/cy` is the viewport top-left the bridge actually pushed to the game,
`tx/ty` is the smoothed target.  From that we get, per follow mode:

    step      = distance between consecutive viewport positions (px/frame)
    jump      = distance from the viewport to that frame's target, i.e. what a
                hard cut (no easing) would have moved in a single frame
    jerk      = mean |step_t - step_{t-1}|  (lower = smoother)

A hard cut shows up as step == jump == large; an eased camera shows a small
step and a large jump.  Thresholds: CAM_MAX_STEP = 20 px/frame, so a genuine
cut (>20 px in one frame) must not exist.

    ./cam_analyze.py --log bridge2.log --out cam_report [--svg cam.svg]

Writes <out>.json + <out>.md and prints a table.  No third-party modules.
"""

import argparse
import json
import math
import re
import sys

LINE = re.compile(r"\[cam\] f=(\d+) cx=(\S+) cy=(\S+) tx=(-?\d+) ty=(-?\d+) "
                  r"mode=(\w+)")
MODES = ("unit", "point", "base", "army", "hero", "busy")


AGENT_CAM = re.compile(r"\[camera\] t=([\d.]+) frame=(\d+) follow=(\w+)")


def parse_agent(path):
    """[(frame, follow-mode)] from the agent log.

    The bridge only knows unit/point; hero/busy/army all look like "unit" from
    its side, so the mode labels come from the agent's own `[camera]` lines.
    """
    out = []
    with open(path, "r", errors="replace") as f:
        for ln in f:
            m = AGENT_CAM.search(ln)
            if m:
                out.append((int(m.group(2)), m.group(3)))
    out.sort()
    return out


def relabel(rows, marks):
    """Attach the agent's follow mode to each trace row by frame number."""
    if not marks:
        return rows
    i = 0
    for r in rows:
        while i + 1 < len(marks) and marks[i + 1][0] <= r["f"]:
            i += 1
        if marks[i][0] <= r["f"]:
            r["mode"] = marks[i][1]
    return rows


def parse(path):
    rows = []
    with open(path, "r", errors="replace") as f:
        for ln in f:
            m = LINE.search(ln)
            if not m:
                continue
            f_no, cx, cy, tx, ty, mode = m.groups()
            if cx == "None" or cy == "None":
                continue
            rows.append({"f": int(f_no), "cx": float(cx), "cy": float(cy),
                         "tx": float(tx), "ty": float(ty), "mode": mode})
    return rows


def stats(vals):
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    n = len(s)

    def pct(p):
        return s[min(n - 1, int(round(p * (n - 1))))]

    return {"n": n, "mean": round(sum(s) / n, 2), "median": round(pct(0.5), 2),
            "p95": round(pct(0.95), 2), "max": round(s[-1], 2),
            "zeros": sum(1 for v in s if v == 0),
            "over_20": sum(1 for v in s if v > 20.0)}


def analyze(rows, gap_frames=15):
    """Split by mode, drop steps across frame gaps (pauses / host stalls)."""
    segs = []
    cur = None
    prev = None
    for r in rows:
        if cur is None or r["mode"] != cur["mode"] or (
                prev and r["f"] - prev["f"] > gap_frames):
            cur = {"mode": r["mode"], "rows": []}
            segs.append(cur)
            prev = None
        cur["rows"].append(r)
        prev = r

    out = {"segments": [], "by_mode": {}}
    per_mode = {}
    for seg in segs:
        steps, jumps, jerks, frames = [], [], [], 0
        prev = None
        prev_step = None
        for r in seg["rows"]:
            jump = math.hypot(r["tx"] - r["cx"], r["ty"] - r["cy"])
            jumps.append(jump)
            if prev is not None:
                step = math.hypot(r["cx"] - prev["cx"], r["cy"] - prev["cy"])
                steps.append(step)
                if prev_step is not None:
                    jerks.append(abs(step - prev_step))
                prev_step = step
            prev = r
            frames += 1
        seg_info = {
            "mode": seg["mode"],
            "frames": frames,
            "start_frame": seg["rows"][0]["f"],
            "end_frame": seg["rows"][-1]["f"],
            "step": stats(steps), "jump_if_unsmoothed": stats(jumps),
            "jerk": round(sum(jerks) / len(jerks), 3) if jerks else 0.0,
            "travel_px": round(sum(steps), 1),
        }
        out["segments"].append(seg_info)
        per_mode.setdefault(seg["mode"], {"steps": [], "jumps": [],
                                          "jerks": [], "frames": 0,
                                          "travel": 0.0})
        per_mode[seg["mode"]]["steps"].extend(steps)
        per_mode[seg["mode"]]["jumps"].extend(jumps)
        per_mode[seg["mode"]]["jerks"].extend(jerks)
        per_mode[seg["mode"]]["frames"] += frames
        per_mode[seg["mode"]]["travel"] += seg_info["travel_px"]

    for mode, d in per_mode.items():
        out["by_mode"][mode] = {
            "frames": d["frames"],
            "step": stats(d["steps"]),
            "jump_if_unsmoothed": stats(d["jumps"]),
            "jerk": round(sum(d["jerks"]) / len(d["jerks"]), 3) if d["jerks"] else 0.0,
            "travel_px": round(d["travel"], 1),
        }
    return out


def svg_chart(rows, path, width=1000, height=320, gap_frames=15):
    """Step-per-frame timeline, one colour per mode."""
    if not rows:
        return
    colors = {"unit": "#e33", "point": "#38f", "base": "#888"}
    f0, f1 = rows[0]["f"], rows[-1]["f"]
    span = max(1, f1 - f0)
    pad_l, pad_b, pad_t = 44, 26, 14
    plot_w, plot_h = width - pad_l - 10, height - pad_b - pad_t
    ymax = 21.0

    def X(f):
        return pad_l + (f - f0) / span * plot_w

    def Y(v):
        return pad_t + plot_h - min(v, ymax) / ymax * plot_h

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'font-family="Helvetica,Arial" font-size="11">' % (width, height),
             '<rect width="100%" height="100%" fill="#fff"/>']
    for v in (0, 5, 10, 15, 20):
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#eee"/>'
                     % (pad_l, Y(v), pad_l + plot_w, Y(v)))
        parts.append('<text x="6" y="%.1f" fill="#666">%d</text>' % (Y(v) + 4, v))
    parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#999"/>'
                 % (pad_l, Y(20), pad_l + plot_w, Y(20)))
    parts.append('<text x="%d" y="%.1f" fill="#999">%s</text>'
                 % (pad_l + plot_w - 120, Y(20) - 4, "CAM_MAX_STEP = 20 px/frame"))

    prev = None
    buffers = {m: [] for m in list(colors) + ["hero", "busy", "army"]}
    for r in rows:
        if prev is not None and r["f"] - prev["f"] <= gap_frames:
            step = math.hypot(r["cx"] - prev["cx"], r["cy"] - prev["cy"])
            key = r["mode"] if r["mode"] in buffers else "unit"
            buffers[key].append((X(r["f"]), Y(step)))
        prev = r
    palette = {"unit": "#e33", "point": "#38f", "base": "#888",
               "hero": "#e33", "busy": "#e90", "army": "#38f"}
    for mode, pts in buffers.items():
        if len(pts) < 2:
            continue
        d = " ".join("%.1f,%.1f" % p for p in pts)
        parts.append('<polyline fill="none" stroke="%s" stroke-width="1" '
                     'opacity="0.85" points="%s"/>' % (palette.get(mode), d))
    parts.append('<text x="%d" y="%d" fill="#333">camera step per game frame '
                 '(px) &mdash; frames %d..%d</text>'
                 % (pad_l, height - 6, f0, f1))
    parts.append("</svg>")
    with open(path, "w") as f:
        f.write("\n".join(parts))


def markdown(rep, path):
    lines = ["# 镜头平滑量化（bridge 逐帧 trace）", ""]
    lines.append("| 模式 | 帧数 | 步长均值 | 中位 | p95 | 最大 | >20px/帧 | 抖动 | 总行程 | 未平滑时的跳变量(均值/p95/最大) |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for mode, d in sorted(rep["by_mode"].items()):
        s, j = d["step"], d["jump_if_unsmoothed"]
        if not s.get("n"):
            continue
        lines.append("| %s | %d | %.2f | %.2f | %.2f | %.2f | %d | %.2f | %.0f | %.0f / %.0f / %.0f |" % (
            mode, d["frames"], s["mean"], s["median"], s["p95"], s["max"],
            s["over_20"], d["jerk"], d["travel_px"],
            j["mean"], j["p95"], j["max"]))
    lines.append("")
    lines.append("口径：step = 相邻帧视口位移；jump = 该帧视口到目标点的距离"
                 "（即不做缓动时一帧要跳多远）；jerk = |step_t - step_t-1| 均值。"
                 "CAM_MAX_STEP=20，所以 step>20 必然为硬切。")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--out", default="logs/cam_report")
    ap.add_argument("--svg", default="")
    ap.add_argument("--agent-log", default="",
                    help="agent log with [camera] follow= lines (hero/busy/army)")
    args = ap.parse_args()
    rows = parse(args.log)
    if args.agent_log:
        rows = relabel(rows, parse_agent(args.agent_log))
    rep = analyze(rows)
    rep["source"] = args.log
    with open(args.out + ".json", "w") as f:
        json.dump(rep, f, indent=1)
    markdown(rep, args.out + ".md")
    if args.svg:
        svg_chart(rows, args.svg)
    print("%-6s %6s %8s %8s %8s %8s %8s %8s" % (
        "mode", "frames", "step_mean", "median", "p95", "max", ">20", "jump_p95"))
    for mode, d in sorted(rep["by_mode"].items()):
        s = d["step"]
        if not s.get("n"):
            continue
        print("%-6s %6d %8.2f %8.2f %8.2f %8.2f %8d %8.0f" % (
            mode, d["frames"], s["mean"], s["median"], s["p95"], s["max"],
            s["over_20"], d["jump_if_unsmoothed"]["p95"]))
    print("-> %s.json / %s.md%s" % (args.out, args.out,
                                    (" / " + args.svg) if args.svg else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
