#!/bin/bash
# 录制一场 BWAPI AI 对局并自动剪成短视频（在远程主机 ~/sc-vm/ai/bwapi 下运行）。
#
#   ./record.sh --instance 1 --ini-mode 1v2 --seconds 480
#       启动 solo_chain.sh 开一局新游戏，录 VM 游戏画面 + sc-llm tmux 窗口，
#       游戏结束后自动剪辑出 final.mp4。
#
#   ./record.sh --log logs/i1/agent_run_20261206-103000.log
#       附加到已经在跑的对局（不启动游戏），从当前时刻开始录。
#
# 产出: videos/rec_<ts>/{game.mp4, tmux.mp4, final.mp4, *.segments.json}
set -u
cd "$(dirname "$0")"

INST=1
INI_MODE=solo
SECONDS_RUN=480
LOG=""
OUT=""
CHAIN_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --instance) INST="$2"; shift 2 ;;
    --instance=*) INST="${1#*=}"; shift ;;
    --ini-mode) INI_MODE="$2"; shift 2 ;;
    --ini-mode=*) INI_MODE="${1#*=}"; shift ;;
    --seconds) SECONDS_RUN="$2"; shift 2 ;;
    --seconds=*) SECONDS_RUN="${1#*=}"; shift ;;
    --log) LOG="$2"; shift 2 ;;
    --log=*) LOG="${1#*=}"; shift ;;
    --out) OUT="$2"; shift 2 ;;
    --out=*) OUT="${1#*=}"; shift ;;
    --) shift; CHAIN_ARGS+=("$@"); break ;;
    *) CHAIN_ARGS+=("$1"); shift ;;
  esac
done

command -v ffmpeg >/dev/null || { echo "record.sh: 需要 ffmpeg (brew install ffmpeg)"; exit 1; }
command -v tmux >/dev/null || { echo "record.sh: 需要 tmux"; exit 1; }

ts=$(date +%Y%m%d-%H%M%S)
rec="videos/rec_$ts"
mkdir -p "$rec"
CLOCKED="$rec/agent.clocked.log"
GAME_MP4="$rec/game.mp4"
TMUX_MP4="$rec/tmux.mp4"
[ -n "$OUT" ] || OUT="$rec/final.mp4"

echo "[record] recording dir: $rec"

# ---- 1) 启动游戏（可选） -----------------------------------------------
if [ -z "$LOG" ]; then
  echo "[record] starting game: solo_chain.sh --instance $INST --ini-mode $INI_MODE ${CHAIN_ARGS[*]+-- ${CHAIN_ARGS[*]}}"
  ./solo_chain.sh --instance "$INST" --mode agent --ini-mode "$INI_MODE" \
    "${CHAIN_ARGS[@]+${CHAIN_ARGS[@]}}" > "$rec/chain.out" 2>&1 &
  for _ in $(seq 1 60); do
    LOG=$(grep -oE 'logs/i[0-9]+/agent_run_[0-9-]+\.log' "$rec/chain.out" 2>/dev/null | head -1)
    [ -n "$LOG" ] && [ -f "$LOG" ] && break
    sleep 1
  done
  if [ -z "$LOG" ]; then
    echo "[record] solo_chain did not report a log path; aborting"
    cat "$rec/chain.out" | tail -5
    exit 1
  fi
  echo "[record] agent log: $LOG"
else
  echo "[record] attaching to existing log: $LOG"
fi

# ---- 2) 给日志打墙钟时间戳（剪辑的时间轴来源） -------------------------
( while IFS= read -r line; do
    printf '%.3f\t%s\n' "$(date +%s.%3N)" "$line"
  done < <(tail -F -n 0 "$LOG" 2>/dev/null) ) > "$CLOCKED" 2>/dev/null &
TAIL_PID=$!
echo "[record] clocked log: $CLOCKED (tail pid $TAIL_PID)"

# ---- 3) 两路录制 --------------------------------------------------------
# 游戏画面走 VMware VNC（record.py），多录 90s 余量，结束后靠 SIGINT 收尾
python3 record.py --out "$GAME_MP4" --seconds $((SECONDS_RUN + 90)) \
  --instance "$INST" > "$rec/record.py.log" 2>&1 &
GAME_PID=$!

# tmux 窗口（tmux_rec.py，drawtext 渲染 capture-pane 文本）
python3 tmux_rec.py --out "$TMUX_MP4" --seconds $((SECONDS_RUN + 60)) \
  > "$rec/tmux_rec.py.log" 2>&1 &
TMUX_PID=$!
echo "[record] recorders up: game=$GAME_PID tmux=$TMUX_PID"

# ---- 4) 等游戏结束 ------------------------------------------------------
# agent 进程消失 = 对局链结束（死亡/正常退出）；attach 模式同样适用。
deadline=$((SECONDS + SECONDS_RUN + 240))
while [ "$SECONDS" -lt "$deadline" ]; do
  if ! pgrep -f "agent\.py" >/dev/null 2>&1; then
    sleep 6   # 防止匹配到重启间隙
    if ! pgrep -f "agent\.py" >/dev/null 2>&1; then
      echo "[record] agent process gone — game over"
      break
    fi
  fi
  sleep 5
done
[ -f "$GAME_MP4" ] || { echo "[record] game video missing, see $rec/record.py.log"; kill -INT "$GAME_PID" "$TMUX_PID" 2>/dev/null; exit 1; }

# ---- 5) 收尾录制 --------------------------------------------------------
echo "[record] stopping recorders (SIGINT, 让 ffmpeg 正常封片)"
kill -INT "$GAME_PID" "$TMUX_PID" 2>/dev/null
wait "$GAME_PID" 2>/dev/null
wait "$TMUX_PID" 2>/dev/null
kill "$TAIL_PID" 2>/dev/null
sleep 1

# ---- 6) 自动剪辑 ----------------------------------------------------------
echo "[record] auto editing -> $OUT"
python3 auto_edit.py --clocked "$CLOCKED" --game "$GAME_MP4" --tmux "$TMUX_MP4" \
  --out "$OUT"
rc=$?
if [ $rc -ne 0 ]; then
  echo "[record] auto_edit failed (rc=$rc); raw recordings kept in $rec"
  exit $rc
fi

echo "[record] done:"
ls -la "$OUT" "$OUT.segments.json" 2>/dev/null
echo "[record] raw: $rec"
