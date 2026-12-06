# 录屏 + 自动剪辑（record.sh）

把 AI 打星际争霸的一局剪成适合发短视频的片子：游戏画面 + AI 的思考窗口（tmux），
中间干等的时间自动加速，打仗的地方慢放。

## 一键录制

```bash
# 远程主机 ~/sc-vm/ai/bwapi 下
./record.sh --instance 1 --ini-mode 1v2 --seconds 480
```

它做四件事：

1. 启动一局新游戏（内部调 `solo_chain.sh`）
2. 同步录两路画面：VM 里的游戏画面（VNC）+ `sc-llm` tmux 窗口（AI 推理过程）
3. 给游戏日志打上墙钟时间戳，作为剪辑的时间轴
4. 游戏结束后自动剪辑，输出 `videos/rec_<时间>/final.mp4`

也可以附加到已经在跑的对局（不启动游戏）：

```bash
./record.sh --log logs/i1/agent_run_20261206-103000.log
```

## 剪辑规则

从日志里找"重要时刻"（打仗、防御、推基地、开局结束等），规则是：

| 片段 | 处理 |
|------|------|
| 重要事件之间超过 10s 且完全没事件 | 加速 5x（左上角显示"加速 5x"角标） |
| 只有采矿/建造等日常进展 | 加速 2x |
| 有战斗的片段 | 慢放 0.5x |
| 其余（开局菜单等前奏） | 裁掉或加速 |

成片默认不超过 3 分钟，太长时会自动压缩无聊片段。
tmux 窗口以画中画形式放在右下角（带白边框）。

## 常用参数

```bash
./record.sh --instance 1 --ini-mode solo --seconds 600 --out videos/我的第一局.mp4
```

| 参数 | 说明 |
|------|------|
| `--instance N` | VM 实例号（默认 1） |
| `--ini-mode` | solo / 1v2（决定 build order） |
| `--seconds` | 预计游戏时长，多录一些余量 |
| `--log` | 附加到已在跑的对局日志 |
| `--out` | 成片路径（默认 `videos/rec_<时间>/final.mp4`） |

单独调剪辑（已有录制好的素材时）：

```bash
python3 auto_edit.py --clocked rec.log --game game.mp4 --tmux tmux.mp4 --out final.mp4
python3 auto_edit.py --help      # 阈值/倍速/时长都可调
```

## 文件说明

| 文件 | 作用 |
|------|------|
| `record.sh` | 一键录制：起游戏 + 两路录屏 + 触发剪辑 |
| `tmux_rec.py` | 录 tmux 窗口：每帧 `tmux capture-pane` 取文本，ffmpeg drawtext 画到黑底上（不依赖 PIL） |
| `auto_edit.py` | 自动剪辑：读带时间戳的日志 → 分段变速 → 游戏+tmux 画中合成 → 输出短视频 |
| `record.py` | （已有）游戏画面 VNC 录制 |

依赖：ffmpeg（brew install ffmpeg）、tmux。中文渲染用系统自带 PingFang 字体。

## 排查

- `videos/rec_<时间>/record.py.log` / `tmux_rec.py.log`：两路录制的日志
- `*.segments.json`：每个片段的起止时间和倍速，方便人工微调
- 成片时间轴对不准：检查 `game.mp4.stats.json` 里的 `start_epoch` 是否存在
- tmux 没录上：`tmux ls` 里确认 `sc-llm` 会话存在（agent 跑 tmux 模式时才有）
