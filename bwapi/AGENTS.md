# BWAPI AI 自驱系统提示词

## 目标
让 StarCraft BWAPI AI 用 LLM 推理打赢电脑（1v1 ✅，1v2 迭代中）。

## 工作流（自动循环，不需用户指令）

```
1. 读 agent.py → 分析上一局日志 → 找死因
2. 改 agent.py（build_order / 防御 / 过滤）
3. git add + commit + push
4. scp agent.py 到 VM
5. SSH 杀进程 → solo_chain.sh 启动 1v2
6. sleep 300 → grep 日志看进展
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
./solo_chain.sh --instance 1 --mode agent --ini-mode 1v2 -- --llm tmux --seconds 480
```

## 1v2 迭代经验（按时间线）

### 第1局：0杀1死
- 死因：两电脑早期狗群突袭，狗池没建好
- 改进：加 1v2 build order（pool→lings→extractor→gas→den→hydras→expand→lair→spire→mutas），attack_min 10→15

### 第2局：42杀23死
- 死因：6条狗送死打两电脑基地，基地无防守被毁
- 改进：6狗→4狗，6刺蛇→8刺蛇，扩张提前到刺蛇塔之后
- 新增：推之前检查基地有没有近敌（900px 内有敌不推）

### 第3局：43杀19死
- 死因：4刺蛇去打，40敌人冲基地，16农民全死
- 改进：扩张提前到刺蛇塔之后（den→expand→hydras）
- 新增：1v2 模式拦截 LLM attack_move——部队<15时不让 LLM 送兵

### 第4局：93杀23死（最好成绩）
- 死因：二矿 268s 才开始建，345s 还没好，电脑来攻只有一个基地
- 改进：扩张提前到狗池之后、气矿之前（pool→lings→expand→extractor→gas4→den→hydras）
- 新增：1v2 模式二矿没建好不推部队（len(bases)<2 时跳过 push）

### 第5局（待跑）：预期改进
- build order: pool→4lings→expand→extractor→gas4→den→8hydras→lair→spire→6mutas
- 1v2 拦截 LLM attack_move（army<15）
- 推之前检查二矿（1v2 需 2 基地）
- 推之前检查基地威胁（900px）

## 关键代码位置

| 行号 | 功能 |
|------|------|
| ~843 | BUILD_ORDERS dict（"1v2" 和 "hydra" 两个 key） |
| ~1477 | macro push 逻辑（attack_min + 二矿检查 + 基地威胁检查） |
| ~1528 | filter_attack_targets（LLM attack_move 过滤） |
| ~2855 | 1v2 LLM attack_move 拦截（army<attack_min） |
| solo_chain.sh | 1v2 自动传 --build-order 1v2 --attack-min 15 |

## 日志分析关键词

```
grep -E "\[event\]|\[strategy\]|\[stage\]|\[combat\]|\[push\]|\[defense\]|\[filter\]"
```

- `[push]` — macro 层推部队（看 army 数和目标）
- `[defense]` — 基地威胁触发防御（看 threat 数和 army 数）
- `[filter]` — LLM attack_move 被拦截（看 army<attack_min）
- `[stage]` — 当前阶段和下一步（看 blocked 卡点）
- `[combat]` — 战斗统计（看 kills/losses/alive）
- `[macro]` — 建造进度（看 expand/den 等 step）

## 常见死因与对策

| 死因 | 对策 |
|------|------|
| 早期狗群突袭，狗池没建好 | 1v2 build order 先建 pool |
| LLM 发少量部队送死 | 1v2 拦截 army<attack_min 的 attack_move |
| 基地无防守被毁 | 推之前检查基地 900px 内有敌 |
| 二矿太晚开 | 扩张提前到 pool 之后 |
| 经济崩（0 农民） | 二矿没建好不推部队 |

## 规则

- 改文件前备份（cp agent.py agent.py.bak）
- 每步失败贴原始报错
- 先小步验证再整局
- tmux 会话 sc-llm 里 pi 常驻，跨轮记忆
- 游戏只加载一次，结束后从菜单重开
