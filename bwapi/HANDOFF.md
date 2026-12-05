# 星际 AI 项目交接（HANDOFF）

最后更新：2026-12-04 01:30

## 目标
让 AI 通过 BWAPI 操作星际争霸，两台虚拟机各一个 AI 真 LAN 1v1，录屏可看。

## 机器与路径
- 驱动机器：`liuzhuo@10.0.0.12`（免密、`sudo -n`），Intel i7-4850HQ / 16GB / macOS 11。
- 两台 VM（VMware Fusion 13.5.2）：
  - `~/sc-vm/SC-XP-1.vmx` — IP 172.16.196.128，VNC 15900，agent 端口 2019
  - `~/sc-vm/SC-XP-2.vmx` — IP 172.16.196.129，VNC 15901，agent 端口 2020
- guest：`C:\StarCraft`（1.16.1 + BWAPI 4.1.1）、`C:\sc-ai\`（bridge）、`C:\Python34`
- 代码：`~/sc-vm/ai/bwapi/`
  - `agent.py`（决策循环 + 宏操作层；`--llm http|rules|auto`，`--follow hero|busy|army|cycle`）
  - `bridge.py`（guest 侧读 GameData / 写指令 / 镜头缓动 + 逐帧 `[cam]` trace）
  - `record.py`、`subtitles.py`（ASS 字幕烧进底部）
  - `run_chain.sh`（联机单边）、`solo_chain.sh`（单机，`--mode gas|agent`）
  - `edit_ini2.py`（ini：`solo|host|join`，会清掉重复键/被注释的键）
  - `gas_test.py`（单机采气最小验证）、`cam_analyze.py`（镜头量化）
  - `versus_run.sh`（两台 1v1 一键：建房/加入 → 双录 → 拼屏 → 烧字幕）
  - `README.md`（§12.13–12.16 是本轮改动与坑的详情）

## 已跑通（2026-12-04 更新）
1. 单机：采矿、补农民、补 Overlord、狗池、出狗、attack_move、镜头跟随、12fps 录屏
2. **采气**：气矿 → 3 农民 `gather` → gas 持续上涨（单机验证 0→8 用 4.3 s；
   整局 0→2165）。证据 `logs/i1/gas-test-20261204-001027.json`
3. **科技链**：狗池 → 气矿 → 3 农民采气 → 4 狗 → 刺蛇塔 → 6 刺蛇 → 开二矿
   （单机日志 `logs/i1/agent_run_20261204-003658.log`；1v1 里双方都出了刺蛇）
4. 真 LAN 1v1：`(2)Benzene.scx`，i1 建房 / i2 加入，双方 LLM 各 60 轮上下
   → `videos/versus3.mp4`（360 s，1280×480，左右拼屏 + 真实「想法」字幕）
5. 镜头：bridge 逐帧 trace + `cam_analyze.py` 量化，**默认 `--follow hero`**
   （busy 有 247 帧撞到 20 px/帧上限，hero 最大 7.07 px/帧从不撞顶）
6. 字幕：模型回 `{"idea":...,"cmds":[...]}`，`idea` 直接上字幕（真实推理，不是模板）

## 当前卡点
0. **东侧气矿可能整局建不起来（已修，未复验）**：480 s 那一版 i1 气一直是 0。
   两个原因：建造指令执行的那一帧矿 < 50 会被游戏静默丢弃（host 误判成坏点），
   以及候选点耗尽后永久放弃。现在按「发送时矿量」判缺钱并原地重试、气矿候选点
   扩到 60 个（14 偏移 + ±4 密集扫描）、两个气矿都失败才冷却 15 s。
   详见 README 12.16.2。需要一局完整对局复验。
1. **建造点仍要试错**：桥现在只枚举「整块足迹在 creep 上」的点，但游戏仍会拒绝
   其中一部分（东侧主矿狗池试 4 次、刺蛇塔试 10 次才建成，每次 ~3–12 s）。
   拒绝判据已经自动化（3 s 内 order 不变 30 就换点），但**为什么**这些点被拒还没定论：
   `creep[x][y]` 读法在成功点上是对的，失败点上看起来也是 1。
   下一步：抓一次拒绝时刻的足迹逐格 dump，看是否「有一格没 creep」。
2. **飞龙没跑到**：分矿 + 升二级基地 + 飞龙塔（350 矿 250 气）在 360 s 内来不及，
   1v1 录制结束时双方还在刺蛇/狗阶段。想看到飞龙需要 480–600 s 的对局。
3. 击杀统计口径不对称（自己的单位消失=损失可靠；敌方只有 750 px 内有我方单位
   才算击杀），两个数字天然不可比。
4. `record.py --persistent` 仍会出黑帧，一律用默认逐帧模式。

## 下一步建议顺序
1. 建造点：dump 拒绝时刻的足迹 creep 图，彻底定位「合法但被拒」的原因
2. 把对局拉到 600 s 录一版，让飞龙/分矿进画面
3. 战术层：现在宏层只管建造顺序，攻击由 `--attack-min` 阈值触发，没有撤退/防守
4. 击杀统计：用 game 事件或 `killedUnitCount` 交叉校验

## 常用命令
```bash
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
"$V" list

# 单机采气验证（自动切 SINGLE_PLAYER）
cd ~/sc-vm/ai/bwapi && ./solo_chain.sh --instance 1

# 单机跑建造顺序（不需要 LLM）
./solo_chain.sh --instance 1 --mode agent -- --llm rules --seconds 780

# 镜头量化（先跑一局 --follow cycle）
python3 cam_analyze.py --log logs/i1/bridge_camcycle.log \
  --agent-log logs/i1/agent_run_20261204-004953.log \
  --out logs/i1/cam_report --svg logs/i1/cam_steps.svg

# 两台 1v1 出片
./versus_run.sh --rec 360 --seconds 560 --llm http \
  --llm-model deepseek/deepseek-flash --interval 4 --camera-interval 0.5 \
  --follow hero --attack-min 6
```

## 坑（README 有详情）
- bridge 必须开局前连上，断线不可重连
- guest 跑的是 `C:\sc-ai\bridge.py`（run_chain/solo_chain 会先 push）
- `vmrun runProgramInGuest` **不能直接调 python.exe**（退出码 2），要套 `cmd.exe /c`
- VM `start` 后 ~12 s 内 VMware Tools 还没应答，`runProgramInGuest` 会静默失败
  （本轮因此把 i1 打成单机局、i2 在大厅空等）；先轮询 `listProcessesInGuest`
- 地图网格是 `[x][y]`，不是 `[y][x]`；`[y][x]` 兜底会造出「合法但建不起来」的假点
- `UnitData.id` 恒为 0，指令只能用 `index`
- `GameData.screenX/screenY` 恒为 `32000,32064`，镜头位置只能靠 bridge 自己记
- rsync 会掉 `+x`：`subtitles.py` 曾因 Permission denied 静默跳过烧字幕
