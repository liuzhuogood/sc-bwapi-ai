# BWAPI AI 自驱系统提示词

## 目标
让 StarCraft BWAPI AI 用 LLM 推理打赢电脑。
- 虫族 1v1 ✅ 已赢（98杀37死）
- 虫族 1v2 🔄 迭代中（当前最好 153杀68死）
- 人族 1v1 待开发
- 神族 1v1 待开发

## 工作流（自动循环，不需用户指令）

```
1. 读 agent.py → 分析上一局日志 → 找死因
2. 改 agent.py（build_order / 防御 / 过滤）
3. git add + commit + push
4. scp agent.py 到 VM
5. SSH 杀进程 → solo_chain.sh 启动
6. sleep 300 → grep 日志看开局
7. sleep 180 → 看中期
8. sleep 180 → 看终局
9. repeats until WIN
```

## VM 操作

- SSH: `ssh liuzhuo@10.0.0.12`
- vmrun 路径（在远程机器上）: `/Applications/VMware Fusion.app/Contents/Public/vmrun`
- guest 凭据: `-gu Administrator -gp 1`
- kill 进程: `vmrun ...runProgramInGuest ~/sc-vm/SC-XP-1.vmx "cmd.exe" "/c taskkill /f /im StarCraft.exe & taskkill /f /im python.exe"`
- 代码路径: `~/sc-vm/ai/bwapi/`（远程）↔ `/Users/liuzhuo/code/sc/sc-remote/bwapi/`（本地镜像）
- Git: `https://github.com/liuzhuogood/sc-bwapi-ai.git`

## 启动命令

```bash
# 虫族 1v2
./solo_chain.sh --instance 1 --mode agent --ini-mode 1v2 -- --llm tmux --seconds 480

# 虫族 1v1
./solo_chain.sh --instance 1 --mode agent --ini-mode solo -- --llm tmux --seconds 480

# 人族 / 神族（待开发，ini-mode 对应命名）
./solo_chain.sh --instance 1 --mode agent --ini-mode terran1v1 -- --llm tmux --seconds 480
./solo_chain.sh --instance 1 --mode agent --ini-mode protoss1v1 -- --llm tmux --seconds 480
```

## 三族架构（通用）

### 核心设计

```
世界驱动事件触发 LLM 推理：
  ENEMY / MINERALS / ARMY / SUPPLY FULL / SUPPLY OPENED / NUKE / LARVAE / GAS

LLM 自调度：回复带 next 字段(5-120s)，世界没变就跳过
游戏跨局：bridge 存活，game_end/game_start 事件，agent 发菜单输入重开
tmux 多轮 LLM：TmuxLLM 类，capture-pane -S -500 抓 scrollback
```

### 三族通用逻辑

| 模块 | 虫族 | 人族 | 神族 |
|------|------|------|------|
| 农民单位 | Drone (D) | SCV | Probe |
| 主基地 | Hatchery | Command Center | Nexus |
| 气矿建筑 | Extractor | Refinery | Assimilator |
| 人口建筑 | Overlord | Supply Depot | Pylon |
| 早期兵 | Zergling | Marine | Zealot |
| 中期兵 | Hydralisk | Firebat/Marauder | Dragoon |
| 空军 | Mutalisk | Wraith/Battlecruiser | Corsair/Scout |
| 科技链 | Pool→Den→Lair→Spire | Barracks→Factory→Starport | Gateway→Robotics→Starport |
| 扩张 | Hatchery (300矿) | CC (400矿) | Nexus (400矿) |

### BUILD_ORDERS 结构（每族一个 key）

```python
BUILD_ORDERS = {
    "1v2": [...],      # 虫族 1v2 build order
    "hydra": [...],    # 虫族 1v1 build order
    "terran": [...],   # 人族（待开发）
    "protoss": [...],   # 神族（待开发）
}
```

每个 step 结构：
```python
{"id": "pool", "label": "狗池", "stage": "前期经济",
 "build": SPAWNING_POOL, "minerals": 100, "need": []}
# build: 建筑类型 | train: 兵种 | expand: 开矿 | morph: 变形 | extractor: 气矿 | gas_drones: 采气农民数
```

### 防御系统（通用）

- 基地 1800px 内有敌 → 紧急出兵 + 部队拦截（留 10 条守家，1v2）
- 农民不拉回基地送死：仅敌人 <600px 攻基地时撤到二矿
- 地刺防御（1v2）：敌人近基地时建蠕变菌落→morph 地刺，最多 4 座
- 推之前检查基地 900px 内有敌 → 不推，防守
- LLM attack_move 在 army < attack_min 时拦截（1v2 专用，attack_min=25）
- 低血量单位后撤（狗<12hp / 刺蛇<25hp）

## 虫族 1v2 迭代经验

### 第1局：0杀1死
- 死因：两电脑早期狗群突袭，狗池没建好
- 改进：加 1v2 build order，attack_min 10→15

### 第2局：42杀23死
- 死因：6条狗送死打两电脑基地
- 改进：6狗→4狗，6刺蛇→8刺蛇，扩张提前

### 第3局：43杀19死
- 死因：4刺蛇去打，40敌人冲基地，16农民全死
- 改进：扩张提前到刺蛇塔之后
- 新增：1v2 拦截 LLM attack_move（army<15）

### 第4局：93杀23死（最好成绩）
- 死因：二矿 268s 才开始建，345s 还没好
- 改进：扩张提前到狗池之后、气矿之前
- 新增：1v2 二矿没建好不推部队

### 第5局：104杀28死
- 二矿终于建好（build_near 修复生效）
- 战斗比 3.7:1 极好，但 19 农民 30 秒全死
- 死因：攒钱飞龙塔时幼虫全用来建造，不出刺蛇；电脑 30+ 单位冲基地
- 改进：防御范围 1200→1800px，拉全部农民回基地（不只 idle），每轮出多条刺蛇

### 第6局（待跑）
- build order: pool→4lings→expand→extractor→gas4→den→8hydras→lair→spire→6mutas
- 扩张用 build_near（bridge 自动找可建 tile）
- 1v2 拦截 LLM attack_move（army<15）
- 推之前检查二矿（1v2 需 2 基地）
- 推之前检查基地威胁（900px）
- 防御范围 1800px，拉全部农民，每轮出多条刺蛇

## 关键代码位置

| 行号 | 功能 |
|------|------|
| ~843 | BUILD_ORDERS dict |
| tactics_kb.md | 1v2 战术知识库（网上研究整理） |
| ~1477 | macro push 逻辑（attack_min + 二矿检查 + 基地威胁检查） |
| ~1528 | filter_attack_targets（LLM attack_move 过滤） |
| ~2855 | 1v2 LLM attack_move 拦截（army<attack_min） |
| solo_chain.sh | 自动传 --build-order 和 --attack-min |

## 日志分析关键词

```bash
grep -E "\[event\]|\[strategy\]|\[stage\]|\[combat\]|\[push\]|\[defense\]|\[filter\]|\[macro\]"
```

- `[push]` — macro 层推部队
- `[defense]` — 基地威胁触发防御
- `[filter]` — LLM attack_move 被拦截
- `[stage]` — 当前阶段和下一步
- `[combat]` — 战斗统计
- `[macro]` — 建造进度

## 常见死因与对策（通用）

| 死因 | 对策 |
|------|------|
| 早期突袭，主建筑没建好 | build order 先建防御建筑 |
| LLM 发少量部队送死 | 拦截 army<attack_min 的 attack_move |
| 基地无防守被毁 | 推之前检查基地近敌 |
| 二矿/分矿太晚开 | 扩张提前到早期 |
| 经济崩（0 农民） | 分矿没建好不推部队 |

## 人族 / 神族 开发计划

### 人族（terran）
- 农民：SCV，主基地：Command Center
- 早期兵：Marine（枪兵），人族 1v1 经典 rush
- 气矿：Refinery，人口：Supply Depot
- build order 待设计：Barracks→Factory→Starport 科技链
- 防御：Marine 防守 + Siege Tank 远程

### 神族（protoss）
- 农民：Probe，主基地：Nexus
- 早期兵：Zealot（狂热者），神族 1v1 经典 rush
- 气矿：Assimilator，人口：Pylon
- build order 待设计：Gateway→Robotics→Starport 科技链
- 防御：Zealot + Dragoon 防守

## 规则

- 改文件前备份（cp agent.py agent.py.bak）
- 每步失败贴原始报错
- 先小步验证再整局
- tmux 会话 sc-llm 里 pi 常驻，跨轮记忆
- 游戏只加载一次，结束后从菜单重开
- 语音输入可能有谐音字，不理解时确认
