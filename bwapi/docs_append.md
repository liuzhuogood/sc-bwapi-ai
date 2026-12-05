
## 12.13 采气打通 + 建造点被拒的真因（2026-12-04）

### 12.13.1 现象与真因

气一直是 0，但**不是采气指令的问题**：全仓库
`grep -h "\[macro\] gas:" logs/i*/agent_run_*.log | wc -l` = 0，
指派分支一次都没跑过。

真因是 `gas_miners()` 判据太松：任何「采矿类 order 且在气矿 300 px 内」的农民
都算采气农民。矿物就贴着气矿，普通经济因此让「3 农民采气」这一步显示完成，
`need = 3 - 3 = 0`，永远不会下发指派。

### 12.13.2 单机最小验证（`gas_test.py`）

单台 VM、一个农民、一个气矿（`auto_menu = SINGLE_PLAYER`）：

| 步骤 | 实测 |
| --- | --- |
| 起始 | frame=3、矿 50、气 0、4 农民 |
| 气矿位 | geyser px(288,2944) = tile(9,92)；Extractor 落在 tile(7,91)，即偏移 (-2,-1) |
| 建造 | 2.8 s 被游戏接受，18.2 s 完成（speed 30） |
| 采气 | `gather` + targetIndex，4.3 s 后 gas 0 → 8 |
| 采气时 order | 81 / 83 / 84（都落在 79..89 采矿区间，所以「order 是不是采矿」无法区分油气） |

证据：`logs/i1/gas-test-20261204-001027.json`（`verdict.ok=true`、`gas_gain=8`、
`drone_orders=[84,83,81]`）+ 截图（HUD 气量与该气矿同框）。

```bash
./solo_chain.sh --instance 1        # 自动把 guest ini 切成 SINGLE_PLAYER
```

`edit_ini2.py solo|host|join` 是新 ini 编辑器。老 `edit_ini.py` 只改第一条同名键，
i2 的 ini 因此残留 `;game_type`（被注释）+ 重复 `game = BWAPISOLO`，加入方永远
连不上——这是 12-03 联机偶发失败的隐藏原因。

**vmrun 坑**：`runProgramInGuest <VMX> C:\Python34\python.exe ...` 在这台 XP 镜像上
直接退出码 2；必须走 `cmd.exe /c ... > C:\out.txt`。之前 ini 没改成就是它。

### 12.13.3 采气的修法（`agent.py`）

- `gas_hint`（存在 `memory` 里）：只统计「我们自己派过去、仍在气矿 260 px 内、
  order 仍是采矿类」的农民；消失 / 被重派 >15 s / 走远就出列。
- 指派用 `UC_GATHER` + targetIndex（不是 `right_click_unit`）。
- `assist()` 不再把采气农民算成矿工，也不会把采气农民重新派去采矿。

### 12.13.4 建造点被游戏拒绝（12.11 #1）的真因

东侧主矿的日志证据：

```
[bridge] build type=135 tile=(119,11) creep[x][y]=1 creep[y][x]=0 buildable=1 occupied=0
[macro]  den: tile (119,11) produced nothing in 12s -> rotating
```

桥的合法性检查是「`isBuildable` 或 `hasCreep`」（逐格）再加 `[y][x]` 转置兜底，
于是一半在干地上的 3x2 足迹也算「合法」；host 每次重试又请求同一个点，35 s 一轮，
永远不前进。

修法：

1. 桥 `find_build_tiles()`：**整块足迹**必须都在 creep 上，且只按 `[x][y]` 读
   （Hatchery/Lair/Hive 例外——分矿本来就要建在无 creep 地面）。一次枚举全部
   合法点，host 用 `skip` 索引逐个试。
2. 接受判据：3 s 内无人机 order 变成 30（DroneStartBuild）或建筑出现；
   拒绝判据：3 s 后 order 仍在 79..90 → 立刻换点（不再白等 12 s）。
3. 建造顺序的步骤改成**粘性**（`memory["done"]`）：狗死光了也不会退回「4条狗」。

### 12.13.5 结果（单机一局，`logs/i1/agent_run_20261204-003658.log`）

- 狗池第 4 个候选点建成（(120,16)）；气矿 (117,8) 一次建成
- 3 农民采气：gas 0 → 2165
- 4 狗 → 刺蛇塔第 10 个候选点建成 (117,17) → 刺蛇 6 条（`hydras=6`）
- 开二矿（macro hatch）已触发；之后被电脑反推（drones 0）而结束

## 12.14 镜头平滑量化（2026-12-04）

bridge 每帧写一行 `[cam] f=<frame> cx cy tx ty mode` 到 `C:\bridge2.log`；
`cam_analyze.py` 统计每帧视口位移 step，以及「不做缓动时这一帧要跳多远」jump
（= 该帧视口到目标点的距离），并用 agent 日志里的 `follow=` 行给帧贴标签。

单机 300 s、`--follow cycle`（每 45 s 换一档）：

| 模式 | 帧数 | step 均值 | 中位 | p95 | 最大 | step>20px 的帧 | 不做缓动时 p95 跳变量 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| hero | 4506 | 1.26 | 0.00 | 5.10 | 7.07 | 0 | 417 |
| busy | 3008 | 3.54 | 0.00 | 20.25 | 20.62 | 247 | 1654 |
| army | 1788 | 0.49 | 0.00 | 3.00 | 19.10 | 0 | 387 |
| builder | 233 | 5.49 | 2.00 | 19.72 | 20.12 | 4 | 830 |

`CAM_MAX_STEP = 20` 是硬上限，所以「step > 20」必然是实现漏掉的硬切，而
`step≈20.5` 说明这一帧在**满速硬追**：busy 有 247 帧（16%）撞顶，hero 的最大
只有 7.07 px/帧、从不撞顶，army 则几乎不动（部队中心静止）。

结论：默认 `--follow hero`，这次是量化结论而不是拍脑袋。分段之间部队行为不同
（army 段是后期推进），所以横向比较应以「是否撞上限」为主，别只看均值。

```bash
python3 cam_analyze.py --log logs/i1/bridge_camcycle.log \
  --agent-log logs/i1/agent_run_20261204-004953.log \
  --out logs/i1/cam_report --svg logs/i1/cam_steps.svg
```

## 12.15 字幕「想法」接 LLM 真实推理（2026-12-04）

老实现要求模型只回 JSON 数组，`llm_intent()` 只在模型不守格式时才取正文，
所以字幕里的「想法」永远是模板（「推进『刺蛇塔』，但缺气」）。

现在模型回一个对象，`idea` 就是它自己的判断：

```json
{"idea":"补农民继续挖矿，攒兵再进攻","cmds":[{"cmd":"train","index":9,"type":41}]}
```

- `parse_llm_reply()` 拆出 `(cmds, idea)`，旧数组格式仍然接受；
- `strategy_line()` 用 `idea`（截 24 字）写字幕的「想法」；
- `subtitles.py --fields idea` 显示它。

实测（`deepseek/deepseek-flash`，单轮 7.2 s）：
`IDEA: 补农民继续挖矿，攒兵再进攻`。

## 12.16 两台 1v1 一键跑（`versus_run.sh`）

```bash
./versus_run.sh --rec 360 --seconds 560 \
  --llm http --llm-model deepseek/deepseek-flash \
  --interval 4 --camera-interval 0.5 --follow hero --attack-min 6
```

流程：硬重启两台 VM → 等 VMware Tools 应答 → `edit_ini2.py host|join` 并**读回校验**
`auto_menu = LAN` → i1 建房、25 s 后 i2 加入 → 两边都 `[game] RUNNING` 后同时录制
→ `hstack` → `subtitles.py --fields idea` 烧字。

2026-12-04 踩到的三个坑：

1. `start` 之后 12 s 就 `runProgramInGuest` 改 ini：Tools 还没应答，**命令静默失败**，
   i1 于是打成了单机局，i2 在大厅等一个不存在的游戏。现在先
   `listProcessesInGuest` 轮询到应答，并且改完读回断言。
2. 直接对 `python.exe` 用 `runProgramInGuest` 退出码 2，必须套 `cmd.exe /c`。
3. i2 的 ini 里 `;game_type` + 重复 `game` 键（老 `edit_ini.py`/`setini2.py` 的遗留），
   导致加入方找不到 `BWAPI` 局；`edit_ini2.py` 会把重复键统一注释掉。

### 12.16.1 本轮实战数字（`videos/versus3.mp4`，2026-12-04 01:19）

- 360.08 s / 1280×480 @12fps / H.264 / 30.5 MB；i1 建房在东侧主矿，i2 加入在西侧。
- 两侧都是 LLM（`deepseek/deepseek-flash`，单轮 3.9–16 s，0 fallback）：
  i1 66 轮、i2 56 轮。
- 采气：两侧都出气矿并持续采气（截图帧 HUD：左 144/529 气，右 54/373 → 后期 453）。
- 科技：两侧都造出刺蛇塔并出兵刺蛇（战斗统计里双方都击杀了对方的
  `Zerg_Hydralisk`）。分矿：i2 触发「开二矿」并建成。
- 战果（`logs/iN/combat-20261204-01*.json`，跨帧最近邻口径）：
  i1 击杀 47 / 损失 6；i2 击杀 39 / 损失 9。
  双方都把对方主基地推平过一次（击杀列表里有 `Zerg_Hatchery`、
  `Zerg_Extractor`、刺蛇塔/飞龙塔与大量农民），07:30 起 210 s 前后开始交火。
- 字幕：左右两侧「想法」全部是模型自己的短语，例如
  「狗群压向敌基地」「派两只待命小狗增援前线」「无幼虫，先补采矿等孵化」。
