#!/bin/bash
# post-run: keyframes, 30s camera clip, scene-cut check, strategy sample
set -u
cd ~/sc-vm/ai/bwapi
TS1=${1:-$(cat /tmp/versus2_t1)}; TS2=${2:-$(cat /tmp/versus2_t2)}
V=videos/versus2.mp4
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$V")
echo "duration=$DUR"
F1=$(python3 -c "print(round($DUR*0.25,1))"); F2=$(python3 -c "print(round($DUR*0.60,1))"); F3=$(python3 -c "print(round($DUR*0.92,1))")
for n in 1 2 3; do
  t=$(eval echo \$F$n)
  ffmpeg -hide_banner -loglevel error -y -ss $t -i "$V" -frames:v 1 "videos/versus2_f$n.png"
  echo "keyframe $n at ${t}s"
done
# 30 s camera-only clip from the left (i1) half
ffmpeg -hide_banner -loglevel error -y -ss 60 -t 30 -i "$V" -vf "crop=640:480:0:0" -c:v libx264 -crf 20 -pix_fmt yuv420p videos/camera30_i1.mp4
echo "camera clip done"
# hard-cut detection on the left half (smooth pan -> low scores)
ffmpeg -hide_banner -ss 40 -t 90 -i "$V" -vf "crop=640:480:0:0,scdet=threshold=8" -f null - 2>&1 | grep -c "lavfi.scd.score" || true
echo "--- strategy sample i1"
head -21 "logs/i1/strategy-$TS1.log"
echo "--- strategy sample i2"
head -8 "logs/i2/strategy-$TS2.log"
echo "--- combat i1"
python3 -c "import json,glob;d=json.load(open(sorted(glob.glob('logs/i1/combat-*.json'))[-1]));print({k:d[k] for k in ('kills','losses','killed_by_type','lost_by_type','timeline_30s')})"
echo "--- combat i2"
python3 -c "import json,glob;d=json.load(open(sorted(glob.glob('logs/i2/combat-*.json'))[-1]));print({k:d[k] for k in ('kills','losses','killed_by_type','lost_by_type','timeline_30s')})"
