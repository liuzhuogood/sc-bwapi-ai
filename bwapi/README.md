# BWAPI on Windows XP — 实测记录与代码

目标：让 AI 在 XP 虚拟机里读星际争霸状态并下发指令。

结论：**BWAPI 不提供 TCP 协议**。它用 Windows 共享内存 + 命名管道，
客户端在读游戏状态、下发指令时直接读写这段内存。本目录的 `bridge.py`
就是按这个协议重写的纯 Python（3.4）客户端，跑在 XP 内，把状态序列化成
JSON 从 TCP 送到宿主，宿主用同一条 TCP 回传指令。

**当前状态（2026-12-02）：`agent.py` 已能让 LLM 自己采矿、造农民、造 Overlord，
跑满 2–3 分钟（§10）；`move`/`gather`/`return_cargo`/`train`/`build` 都跑通。**
`inGame=True`、`map=Benzene1.1`、`mapWidth=128 / mapHeight=112`、
矿物/人口正确、单位列表正确、农夫连续帧移动。

## 1. 版本核实

| BWAPI | 编译器/运行库 | 支持 StarCraft | XP 可用 |
| --- | --- | --- | --- |
| 4.4.0 | VC++2017 + UCRT（api-ms-win-crt-*） | 1.16.1 | ❌ UCRT 无 XP 版 |
| 4.2.0+ | VC++2017 | 1.16.1 | ❌ |
| **4.1.x** | **VC++2013（MSVCP120/VCRUNTIME120）** | **1.16.1** | ✅ 装 vcredist_x86(2013) |
| 3.7.x | VC++2008 | 1.16.1 | ✅ 但要另配 msvcr90 |
| 2.x | VC6/2005 | 1.13–1.15 | 理论可，但工具链更老 |

**XP 里实际装的是 BWAPI 4.1.1 beta**（`BWAPI_411B_nosetup`）：

```
C:\StarCraft\bwapi-data\BWAPI.dll
  md5 5d5128709ba714aa9c6095598bcf4624
  == ~/sc-vm/bwapi_dl/BWAPI/Starcraft/bwapi-data/BWAPI.dll
  == ~/sc-vm/bwapi_dl/stage/bwapi-data/BWAPI.dll
  server revision = 4676     (GameData 首 4 字节，游戏中实测)
```

所以配结构体用的是 **`~/sc-vm/bwapi_dl/BWAPI/include/BWAPI/Client/*.h`**
（md5 对应的那棵树），不是 `Release_Binary/`（那是 4.1.2/4.4 的二进制，
多出 `GameData::client_version`、`GameData::randomSeed`、
`UnitData::interceptorCount` 三个字段，用它算会整体错位 8 字节）。

- 注入方式：自写 `launch_sc.py`（挂起创建 + LoadLibrary 远程注入 + Resume），实测可用。
  4.x 的 `BWAPI_PluginInjector.bwl` 也能用（`Chaoslauncher.exe` 点 Start 后自己崩，但游戏已带 BWAPI 起来）。
- `bwapi-python`（C++ 扩展）要求 Python 3.6+，XP 装不上；`scbw`/`OpenBW` 是重实现，不是桥。
  XP 上能跑的最高 Python：**3.4.4**（已装在 `C:\Python34`）。

## 2. 通信协议（与 BWAPIClient/Source/Client.cpp 完全一致）

```
共享内存  Local\bwapi_shared_memory_game_list      # 游戏实例表 (GameTable, 8 行)
          Local\bwapi_shared_memory_<pid>          # GameData，VirtualQuery=33,017,856
命名管道  \\.\pipe\bwapi_pipe_<pid>                # 同步用，消息模式，一次 4 字节 int

握手：客户端 CreateFile 管道 → 读 int，直到收到 2（服务端在 Server::callOnFrame 里写）
每帧：客户端写 int 1 → 服务端回 int 2 → 客户端读 GameData
指令：把 BWAPIC::UnitCommand 写进 GameData.unitCommands[]，并把 unitCommandCount 加一
      （另有 commands[] 用于 EnableFlag / SetScreenPosition 等全局命令）
```

`Server::update()` 每帧会清空 stringCount/commandCount/unitCommandCount/shapeCount，
所以客户端只负责追加，不需要清。

关键时序：**客户端必须在比赛开始前连上**。第一帧时 `GameUpdate.cpp` 把
`startedClient` 置 true 并加载 AI 模块，之后 `checkForConnections()` 不再执行，
再连只能拿到 `ERROR_PIPE_BUSY(231)`。**中途断开 = 只能重启游戏。**

## 3. 布局校准（2026-12-02，已闭环）

### 结论

| 项 | 值 |
| --- | --- |
| `sizeof(GameData)` | **33,017,040** |
| VirtualQuery RegionSize | **33,017,856** = 8061 × 4096 |
| 差值 816 | **只是 4 KB 页对齐**，不是结构体成员 |
| `sizeof(PlayerData)` | **5,788** |
| `sizeof(UnitData)` | 336 |
| `sizeof(RegionData)` | 1,068 |
| `offsetof(mapName)` | **3,446,922** |
| `offsetof(units)` / `commands` / `unitCommands` | 69,648 / 32,242,628 / 32,482,636 |
| `offsetof(isInGame)` / `self` | 10,586,540 / 10,586,600 |

### 为什么之前的「多 1200 字节」判断是错的

- `33,019,056` 是本地 ctypes 按 **4.1.2 头文件**（末位多 3 个字段）算出来的，
  而不是和 DLL 对应的 4.1.1 头文件。
- `33,017,856` 是 `VirtualQuery` 返回的**映射区大小**，Windows 一定按 4096 页
  向上取整。拿它当 `sizeof` 去凑，就会永远差几百字节，于是有人加
  `PAD_B = 816`、有人按 `12 玩家 × 100 字节 = 1200` 去改 `PlayerData`，
  都是在凑一个不存在的目标。
- 正确的判据：`0 <= RegionSize - sizeof(GameData) < 4096`，再加上**字符串锚点命中**。

### 真正的结构体错误（全部按 4.1.1 头文件纠正）

1. `UnitTypes::Enum::MAX` = **234**（不是 227）→ `PlayerData` 里 5 个 `int` 数组
   和 1 个 `bool` 数组都按它算。
2. `UpgradeTypes::Enum::MAX` = **63**（不是 61）。
3. `TechTypes::Enum::MAX` = **47**。
4. `isUpgrading` 的长度是 **UpgradeTypes::MAX**，之前误写成 `TechTypes::MAX`。
5. `isResearchAvailable` 的长度是 **TechTypes::MAX**，之前误写成 `UnitTypes::MAX`。
6. 删掉 `PAD_A` / `PAD_B`。`sizeof(GameData)` 从 33,019,056 → 33,017,040。

### 实测验证（`probe3.py`，游戏中 pid 1788）

```
section size 33017856  sizeof(GameData) 33017040  padding 816 (must be 0..4095)
prefix: revision=4676 isDebug=False instanceID=1 forceCount=5 playerCount=3 initialUnitCount=133
mapName(read)='\x06B\x05e\x06n\x05z\x06e\x05n\x06e\x051.1' mapWidth=128 mapHeight=112 isInGame=True self=1
'Benzene...' found at [3446922]  predicted mapName=3446922  match=True
  ints at hit-530 (mapWidth/mapHeight): (128, 112)  struct read: 128/112  match=True
player[1] name='[ www.iccup.com ]' minerals=50 gas=0 supply=8/18
unit[21] type=41(Zerg_Drone) hp=40 order=3
existing units: 19
```

`mapName` 里带 `\x06`/`\x05` 是星际的颜色控制符，地图真名是 **Benzene1.1**。

要点：**没有安装 mingw/PDB 工具链**。判定用的不是「编译一份 C++ 打印 sizeof」，
而是「(1) 用与 DLL 同 md5 的发行源头文件，(2) ctypes 复现 MSVC 布局，
(3) 在真实共享内存里用字符串锚点核对 offset」。字符串在预测偏移上精确命中，
是比编译更强的证据（编译只能证明头文件一致，锚点证明的是 DLL 一致）。

## 4. 目录

| 文件 | 运行位置 | 作用 |
| --- | --- | --- |
| `game_data_layout.py` | XP | BWAPI 4.1.1 `include/BWAPI/Client/*.h` 的 ctypes 镜像 |
| `bridge.py` | XP | 连共享内存/管道，JSON over TCP |
| `control.py` | 宿主 | TCP 服务端，打印状态、下发 move |
| `demo_record.py` | 宿主 | 完整 demo：开 flags → 点掉提示框 → 选农夫 → move → 记录坐标/延迟 |
| `demo.py` | 宿主 | 早期版 demo（camera/move 探测），已改用实测偏移 |
| `probe3.py` | XP | **布局验证**：区段大小/页对齐/字符串锚点/玩家/单位 |
| `probe2.py` / `table.py` | XP | 只读诊断：共享内存大小、GameTable 行、字段值 |
| `dump_unit.py` | XP | 打印 `units[i]` 前 16 个 int，核对字段顺序 |
| `gutil.py` | XP | 无参数怪癖的辅助：`ps` / `kill <exe>` / `read <file>` |
| `gexec.py` | 宿主 | 在 guest 跑命令并取回 stdout（用 `C:\gout.txt` 中转） |
| `inject.py` / `inject_sc.py` | XP | LoadLibrary 远程注入（后者按进程名找 pid） |
| `launch_sc.py` | XP | 挂起创建 + 注入 + Resume |
| `agent.py` | 宿主 | **LLM 大脑**：每轮取状态 → prompt → LLM → 白名单校验 → 下单 → 回看（见 §10） |
| `llm_probe.py` / `gw_probe.py` / `llm_ab.py` | 宿主 | 延迟测量：本机 pi CLI / 网关直连 / 两者交替 A/B（不依赖游戏） |
| `run_chain.sh` | 宿主 | 一条命令拉起 agent → bridge → 游戏 |

guest 侧脚本在 `C:\sc-ai\`：`run_bridge2.bat`（起 bridge）、
`start_ai.bat`（注入启动游戏）、`killsc.bat` 等。

## 5. 启动顺序（实测可复现）

```bash
# 0. 起 VM（当前关机状态时）
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
"$V" start ~/sc-vm/SC-XP-1.vmx nogui

# 1. 宿主：先起监听（必须在 bridge 之前，bridge 会连 172.16.196.1:2019）
cd ~/sc-vm/ai/bwapi
python3 -u demo_record.py --seconds 400      # 或 control.py --flags --seconds 900

# 2. XP：起 bridge（它在等共享内存出现）
"$V" -gu Administrator -gp 1 runProgramInGuest ~/sc-vm/SC-XP-1.vmx -noWait \
     "C:\\Windows\\system32\\cmd.exe" "/c C:\\sc-ai\\run_bridge2.bat"

# 3. XP：注入启动游戏
"$V" -gu Administrator -gp 1 runProgramInGuest ~/sc-vm/SC-XP-1.vmx -noWait \
     "C:\\Windows\\system32\\cmd.exe" "/c C:\\sc-ai\\start_ai.bat"

# 4. 等 60–120 秒，auto_menu 自己走菜单并载入地图
#    画面停在 Starcraft Tips 对话框时游戏是暂停的（frame=0），点掉 OK：
cd ~/sc-vm/ai && ./input.py click 196 262
```

`bwapi.ini` 关键项：

```ini
ai     = bwapi-data/AI/dummy.dll   ; 不能留空！空串会让 BWAPI 在开局时崩在 substr(npos)
ai_dbg =
auto_menu = SINGLE_PLAYER          ; 配合下面的 map，BWAPI 自己走单机菜单
map    = maps/BroodWar/AIIDE/(2)Benzene.scx
race   = Zerg
shared_memory = ON
```

游戏内截图确认：Zerg 起始基地，4 个 Drone、1 个 Overlord、矿 50、气 0、人口 8/18。

## 6. demo 实测（evidence/ 里有原始 JSON）

```
python3 demo_record.py --seconds 400
```

```
IN_GAME: frame=0 inGame=True map='\x06B\x05e\x06n\x05z\x06e\x05n\x06e\x051.1' min=50 gas=0 supply=8/18 units=19
RUNNING: frame=4  ...
map='Benzene1.1' w=128 h=112 self=0
players: [(0,'[ www.iccup.com ]',50,0,8,18), (1,'Garm Brood',0,0,0,0), (2,'Neutral',0,0,0,0)]
worker index=7 type=41 at (3872,482) -> move to (3968,578)
RESULT: MOVE APPLIED
```

原始状态（`evidence/demo_*.jsonl`，节选，去掉 `playersRaw*` 调试字段）：

```json
{"t":137.367,"state":{"frame":102,"inGame":true,
 "map":"\u0006B\u0005e\u0006n\u0005z\u0006e\u0005n\u0006e\u00051.1",
 "mapWidth":128,"mapHeight":112,"self":0,"playerCount":3,"fps":18,
 "players":[{"id":0,"name":"[ www.iccup.com ]","minerals":50,"gas":0,
             "supplyUsed":8,"supplyTotal":18,"isEnemy":false}],
 "units":[{"index":4,"type":35,"player":0,"x":3789,"y":505,"hp":25,"order":77},
          {"index":5,"type":131,"player":0,"x":3808,"y":464,"hp":1250,"order":23}]}}
```

单位移动（同一份 evidence 里 `track`，`order=6` 即 `Orders::Move`）：

| t (s) | frame | x | y | order | isMoving |
| --- | --- | --- | --- | --- | --- |
| 134.768 | 6 | 3872 | 482 | 3 (PlayerGuard) | false |
| 135.353 | 66 | 3877 | 487 | 6 (Move) | true |
| 136.461 | 126 | 3931 | 540 | 6 (Move) | true |
| 137.585 | 186 | 3956 | 553 | 3 (PlayerGuard) | false |
| 149.784 | 324 | 3956 | 553 | 3 | false |

- 终点 `(3956,553)` 距目标 `(3968,578)` 21 px：被旁边单位/地形挡住就地停下，属于正常。
- 延迟：命令在 frame 6 生效，frame 66 已看到位移，`fps=18` → **约 2 帧 / 0.1 s**；
  宿主侧测到「写完命令到看到位移」最长 0.585 s（含 10 Hz 状态采样与 TCP 缓冲）。

## 7. 剩余限制

- **别中途重启 bridge**：宿主监听一断，bridge 退出，服务端 `startedClient` 已置，
  再接不上。改完代码要重跑，就整条链路（监听 → bridge → 注入启动游戏）重来。
- **宿主必须持续读 socket**：bridge 的 TCP 是 `setblocking(False)`，旧代码用
  `sendall`，宿主几秒不读（比如在等 LLM）就会 `WinError 10035` 直接退出。现在
  bridge 侧改成"出站缓冲 + 每次尽量 send，攒够 4 MB 丢最旧的状态"，宿主侧
  `agent.py` 用独立线程一直排空，两边都做了防护。
- **unit `id` 恒为 0**：4.1.1 服务端没填 `UnitData.id`（`dump_unit.py` 确认
  `clearanceLevel=0, id=0, player, type...` 顺序正确，不是错位）。
  下指令一律用 **数组下标 `index`**（`UnitCommand.unitIndex`），别用 id。
- `mapName` 带颜色控制符（`\x06`/`\x05`），显示前要过滤。
- 开局 Starcraft Tips 对话框期间 `frameCount` 不涨（游戏真暂停），必须点掉。
- 游戏起始帧 `frame=0` 且 `auto_menu` 会停在 Loading 几十秒，耐心等，
  不要以为卡死。
- `runProgramInGuest` 的 GUI 落在隐藏桌面，但 BWAPI 与截图都正常；
  要操作菜单用 `~/sc-vm/ai/input.py`（VNC 通道）。
- vmrun 收不到 stdout；一律 `cmd /c "... > C:\out.txt 2>&1"`，本目录用
  `gexec.py` 封装。`taskkill`/`dir` 经 gexec 传参会被多塞一个空格（见
  `gexec.py` 注释），杀进程改用 `gutil.py kill <exe>`。
- 游戏内鼠标是 DirectInput 相对坐标，VNC 绝对指针会被当成大位移把镜头甩飞；
  游戏内交互一律走 BWAPI 指令。

## 8. 排障清单（都是实测踩过的）

| 现象 | 原因 / 处理 |
| --- | --- |
| 开局即 `Runtime Error` + `_Xout_of_range` | `bwapi.ini` 的 `ai` 为空，填任意非空路径即可 |
| `MSVCP120.dll was not found` | 装包内 `vcredist_x86.exe`（VC2013），XP SP3 支持 |
| `cannot open bwapi pipe err=231` | 已有客户端占着管道（进程死了但服务端没断开）→ 重启游戏 |
| `game table not found err=5` | 游戏和 bridge 不是同一用户启动的（ACL）；都用 Administrator |
| `err=2`（找不到对象） | 游戏还没注入 BWAPI，等共享内存出现即可 |
| `AttributeError: 'bytes' object has no attribute 'hex'` | XP 只有 Python 3.4，`bytes.hex()` 是 3.5+；用 `binascii.hexlify` |
| `VirtualQuery` 比 `sizeof` 大几百字节 | 正常，4096 页对齐；判据是差值 < 4096 |
| 卡在 `Loading` 画面 | auto_menu 在走单机菜单 + 载地图，等 1–2 分钟 |
| `frameCount` 一直是 0 | 开局 Starcraft Tips 对话框让游戏暂停，`input.py click 196 262` |
| vmrun 执行命令报 `The filename or extension is too long` | 必须 `cmd /c "... > C:\out.txt 2>&1"` 重定向，别指望 vmrun 收 stdout |
| Python MSI 装不上（`msiserver` STOPPED） | 先 `sc start msiserver` 再 `msiexec /i ... /qn` |

## 9. 兜底路线（截图 + 输入）

- `~/sc-vm/ai/shot.py` + `input.py` 可用：截图 0.2s，点击/按键可靠（Windows 层）。
- 视觉模型能定位单位/矿。但游戏内鼠标是 DirectInput 相对坐标（见上），
  只适合点菜单、点对话框，不适合在游戏内做指针闭环。

## 10. LLM 大脑 `agent.py`（宿主侧，2026-12-02 实测）

职责：每 `--interval` 秒取一次最新状态 → 构造紧凑 prompt → 调 LLM → 白名单
校验 → 最多 5 条指令下单 → 下一轮回看效果。状态由独立线程持续排空 socket
（bridge 是非阻塞 socket，宿主几秒不读就会 `WOULDBLOCK` 退出，这是实测踩到的坑）。

### 10.1 LLM 接入（`--llm auto` 顺序探测）

全部在本机 10.0.0.12 上跑，**不再 ssh**。

1. HTTP 直连（默认）：keep-alive 长连接到 pi 自己用的 magpie 网关
   （`http://10.0.0.11:3425/v1`）。base URL 和 key 从 `~/.pi/agent/models.json`
   的 `providers.magpie` 读，key 只在内存里用，不进日志。可用 `--http-base` /
   `--http-key` 覆盖。模型由 `--llm-model` 指定，默认 `magpie/group/bin`，
   发给网关时去掉 `magpie/` 前缀。
2. 本机 pi CLI（备用）：`pi -p -nt --no-session --model magpie/group/bin
   --system-prompt …`，prompt 走 stdin。
3. 远程 ssh（旧路，保留）：`--llm ssh --ssh-host liuzhuo@10.0.0.11`。
4. `--llm rules`：不调 LLM，纯规则。

为什么默认走 HTTP 而不是 pi CLI：pi 每轮要起一个 node 进程，实测固定开销
0.75–1.8 s/轮（§10.7），HTTP 复用同一个 socket 把这笔开销全省掉。
`--llm-timeout` 是整轮的墙钟预算（不是单次 recv），超了就换新连接重试一次，
预算不够 2 s 就直接判本轮失败。

### 10.2 指令白名单

`move / gather / return_cargo / train / build / noop`，逐项校验后转成 bridge 命令：

| 指令 | 参数 | 校验 |
| --- | --- | --- |
| `move` | index,x,y（像素） | index 是自己的单位；0≤x<mapWidth*32、0≤y<mapHeight*32 |
| `gather` | index,mineral | index 是 Drone；mineral 是当前可见矿 |
| `return_cargo` | index | index 是 Drone |
| `train` | index,type | type ∈ {Drone 41, Overlord 42, Zergling 37}；index 是幼虫/基地；矿、补给够；Zergling 要 Spawning Pool |
| `build` | index,type,x,y（tile） | type ∈ {Spawning_Pool 142, Extractor 149, Evolution_Chamber 139}；index 是 Drone；tile 在图内；矿够 |

非法指令丢弃并写 `rejected[{cmd,why}]`；单轮上限 5 条（`--max-cmds`）。
`build` 的 x/y 是 **tile**（BWAPI `UnitCommand` 里 build 用 TilePosition，像素/32），
和 `move` 的像素坐标不同，prompt 里写明了。

### 10.3 护栏

1. 连续 3 轮 LLM 超时/报错 → 规则模式（4 农民采矿 + 人口不足造农民），
   日志打印 `[fallback]`；任意一轮成功即清零失败计数。
2. 采矿安全网（`--assist-mining 4`）：保证至少 4 个农民在采矿，LLM 没用满配额就
   补 `gather`；必要时挤掉 LLM 的低优先级指令（记 `dropped for the mining safety net`）。
3. 补给安全网：人口只剩 1、矿 ≥100 且有幼虫时补一个 Overlord，避免卡在 18/18。
   实测第 16 轮触发，人口 18/18 → 18/34，随后又能继续造农民。

### 10.4 启动

```bash
cd ~/sc-vm/ai/bwapi
./run_chain.sh --seconds 150 --interval 4     # agent → bridge → 游戏，一条命令
```

跑之前最好 `vmrun stop <vmx> hard && vmrun start <vmx> nogui` 清场：
上一局残留的 StarCraft 会占住 BWAPI 管道，新局起不来（表现为 bridge 连上了、
但 `inGame` 永远是 false，桌面截图只剩 Windows 壁纸）。
bridge 断线不能重连，**每次改 bridge.py 或重跑都要整链重来**。

### 10.5 实测（两局，地图 Benzene1.1，Zerg）

| 轮次 | t (s) | 矿物 | 人口 | 农民 | 采矿中 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1.1 | 50 | 8/18 | 4 | 0 | LLM: 4×gather + train Drone |
| 2 | 5.1 | 0 | 10/18 | 4 | 4 | 矿花光，4 农民全部采矿 |
| 5 | 21.9 | 64 | 10/18 | 5 | 4 | 第 1 个新农民出炉 |
| 10 | 49.4 | 86 | 12/18 | 6 | 4 | |
| 14 | 77.7 | 32 | 18/18 | 7 | 1 | 人口满 |
| 16 | 93.1 | 120 | 18/18 | 9 | 5 | **补给安全网补 Overlord** |
| 22 | 133.0 | 276 | 18/34 | 9 | 6 | 人口上限变 34 |
| 24 | 142.8 | 164 | 22/34 | 9 | 7 | 结束时仍在造农民 |

- 151 s / 24 轮；矿物 50 → 峰值 276 → 收尾 164（中间持续造农民、造 Overlord）
- 农民 4 → 9，采矿 0 → 7，人口上限 18 → 34
- LLM 单轮耗时：中位 **6.0 s**，最短 3.1 s，最长 12.4 s（典型 3–8 s）
- 9 条指令被校验丢弃（多为"矿不够/该单位已不是幼虫"），0 次 fallback
- 日志：`logs/agent-20261202-010706.jsonl`（24 轮全量）+ `.summary.json`

更早一局 174 s / 22 轮（当时还没有补给安全网）：矿物 50 → 560、农民 4 → 9，
第 12 轮 LLM 超时 25 s → 该轮走规则模式，之后人口卡在 18/18 无法继续造兵，
这就是补上补给安全网的原因。日志 `logs/agent-20261202-005942.jsonl`。

切到本机 keep-alive HTTP 后又各跑一局（10:54 用 group/bin，11 轮 203.6 s，矿物
50→644、农民 4→9、人口 8/18→18/34；11:02 用 deepseek/deepseek-flash，12 轮
180.5 s，矿物 50→444、农民 4→9、人口 8/18→18/34，两局都没断链、没触发
fallback），单轮中位分别 10.8 s 和 13.8 s，比基线 6.0 s 慢一倍——慢在网关上游
抖动，不在客户端（§10.7）。

### 10.6 限制 / 下一步

1. 每轮 = 一次 LLM 调用，瓶颈在网关上游而不是客户端：同一条 prompt 的耗时
   在 4–35 s 之间跳（§10.7），`--interval 4` 实际由模型耗时决定。客户端已经压到
   keep-alive HTTP（省 1.8 s/轮），再快只能换上游或换模型，`deepseek/deepseek-flash`
   是分布最紧的一个但仍受同一网关排队影响。`codex exec` 一次 30 s，不适合。
2. **坐标靠 prompt 里的数字**：模型只能看到"哪个矿更近"的前 6 个矿和坐标，
   做不了建基地这种空间决策（`build` 已经通了但没验证过合法落点）。
3. **幼虫/单位 index 会变**：模型偶尔对刚变成卵的幼虫下 train，被校验挡掉。
   可以在 prompt 里加"上轮指令结果"，或让模型只输出意图、由宿主解析成 index。
4. **没做战斗**：`attack` 在 bridge 里已支持（`UC_ATTACK_UNIT`），白名单暂未开放。
5. **断线即终局**：bridge 不能重连，agent 现在只能在 `link_error` 里记录，
   整链重启需要 `run_chain.sh` 再跑一次（约 2 分钟加载）。

## 11. 延迟拆解：一轮的时间花在哪（2026-12-02 10:29–11:12 实测）

测量脚本：`llm_probe.py`（本机 pi CLI）、`gw_probe.py`（网关直连，key 走
`--config -` 的 0600 临时文件，不进 argv/日志）、`llm_ab.py`（三者交替跑，抵消
网关漂移）。都在宿主直接跑，不需要游戏。

### 11.1 固定开销：pi CLI vs 网关直连（prompt 只有「回复OK」，各 5 次）

| 方式 | 最短 | 中位 | 最长 |
| --- | --- | --- | --- |
| `pi -p -nt --model magpie/group/bin` | 1.42 s | 1.86 s | 2.27 s |
| `curl … /v1/chat/completions` | 0.81 s | 1.11 s | 1.64 s |

差值 0.75 s 就是 node 进程启动 + pi 初始化；TCP 连接只占 0.01 s（同一局域网）。
之前记的「pi 2.9 s」是冷启动那一次，热态中位 1.86 s。

### 11.2 真实决策 prompt（817 字符开局，三种方式交替各 6 次）

| 方式 | 最短 | 中位 | 最长 | 相对 keep-alive |
| --- | --- | --- | --- | --- |
| keep-alive HTTP（现在的默认） | 3.84 s | 5.25 s | 11.66 s | — |
| 每次新建连接 HTTP（旧 urllib 版） | 4.41 s | 6.76 s | 12.08 s | +1.51 s |
| pi CLI 子进程 | 5.40 s | 7.06 s | 8.58 s | +1.81 s |

结论：CLI 开销 0.75–1.8 s 确实明显（>0.8 s 的阈值），所以默认改成 HTTP；
keep-alive 比每轮新建连接又省 1.5 s。

### 11.3 换模型的延迟（同一决策 prompt，各 3 次）

| 模型 | 三次 | 中位 | 备注 |
| --- | --- | --- | --- |
| `group/free` | 46.4 / 17.3 / 120 超时 | — | 不可用 |
| `group/bin` | 5.00 / 8.23 / 15.04 | 8.23 s | 路由组，抖动大 |
| `auto/deepseek-v4.1-flash` | 7.22 / 7.56 / 9.51 | 7.56 s | 稳定 |
| `cf/glm-5.3-flash` | 77.8 / 77.9 / 78.0 | 77.9 s | CF 上游还报错，不可用 |
| `deepseek/deepseek-flash` | 4.77 / 5.10 / 5.10 | 5.10 s | 分布最紧 |

质量对照：换成中后期 prompt（1186 字符，人口 18/18、矿 228），`group/bin` 和
`deepseek/deepseek-flash` 给出的指令都是 `train Overlord`，判断一致；两边耗时
都涨到 15–53 s，说明变慢的是上游排队，不是模型不会。

### 11.4 一句话

一轮 = 网关生成（4–35 s，主导，跟着上游排队跳）+ 客户端 0.75–1.8 s（keep-alive
或复用连接可以省掉）+ 网络 0.01 s。想让每轮稳定在 3 s 以内，只能在网关侧换更快的
上游，客户端已经压到头了。

## 12. 镜头跟随 + 录屏 + 完整一局（2026-12-02 实测）

### 12.1 镜头跟随（bridge `screen` 指令）

bridge 新增三种镜头指令，落到 BWAPI 游戏指令 `SetScreenPosition`（`commands[]`，type=1）：

```
{"cmd":"screen","mode":"base"}             # 主基地（Hatchery/Lair/Hive）
{"cmd":"screen","mode":"army"}             # 主力部队中心（不含农民/宿主/幼虫）
{"cmd":"screen","mode":"unit","index":N}   # 指定单位
```

- 目标点换算成视口左上角：`x-320, y-180`（640×360 地图区，底部 120 px 是 HUD）。
- 边界 clamp：`0 <= x <= mapW*32-640`、`0 <= y <= mapH*32-360`；靠边时目标不再居中，
  但不会露出黑边（实测基地贴右边时画面仍全是地形）。
- 宿主侧 `agent.py --camera-interval 1.5` 独立线程，每 1.5 s 发一次：
  有战斗单位在移动/非 idle → `army`，否则 `base`。与决策循环解耦，LLM 慢不影响镜头。
- 实测：55 s 时基地在画面中心、农民在矿上；185 s 画面切到敌方基地（4 只狗攻击）；
  215–230 s 镜头跟着 3 只狗穿过地图。截图见 `videos/` 同批 PNG。
- **`GameData.screenX/screenY` 这个 4.1.1 版本恒为 `32000,32064`**，不能用来判断镜头
  位置，验证一律截图比对。
- **guest 实际执行的是 `C:\sc-ai\bridge.py`**，不是本目录源文件。`run_chain.sh` 现在
  先 `copyFileFromHostToGuest` 同步，否则旧 bridge 会静默丢弃 `screen`（实测踩过）。

### 12.2 录屏 `record.py`

> 2026-12-03 补：`--persistent`（复用一条 VNC 连接）看起来更省资源，但 VMware 的
> VNC 在长连接下只回「脏矩形」，整帧大部分是黑的（`versus2_first.mp4` 就是这样废的）。
> 正式录制一律用默认的「每帧一条新连接」。

```
./record.py --out videos/demo_xxx.mp4 --seconds 240
```

- 每帧新建一条 VNC 连接读 VMware guest framebuffer（640×480，只含 XP 画面），读完即断；
  同一时刻只有一条抓帧连接。实测 0.074 s/帧（13.6 fps 上限），循环按 12 fps 节流。
- 原始 rgb24 直接管道给 ffmpeg：H.264 / `-crf 22` / `-preset veryfast` / `yuv420p` /
  `+faststart`，输出 12 fps；抓帧慢于 12 fps 时按实际时间补重复帧，保证 MP4 时长 = 真实时长。
- 统计写同名 `.stats.json`。本轮：250.1 s / 3001 帧抓取 / 0 错误。
- 交付文件：`videos/demo_20261202-172618.mp4`，240.08 s、2881 帧、12 fps、640×480、
  H.264 yuv420p、8.96 MB。`ffprobe` 与抽帧均确认是 XP 游戏画面。

### 12.3 完整一局（LLM 决策 + 宏操作层）

- `agent.py --llm http --llm-model deepseek/deepseek-flash --interval 4`：每轮 LLM 出指令，
  本轮 23 轮、312.7 s、0 次 fallback。
- 宏操作层（`--macro-interval 2`，独立线程）：9 农民 → 200 矿造 Spawning Pool（候选点位
  轮换）→ 持续出 Zergling → 4 只以上 `attack_move` 到远端矿点方向，每 25 s 重发。
- 白名单新增 `attack_move`、`attack`；宏层激活时 `build` 只由宏层发，LLM 的 build 被丢弃；
  200 矿前暂扣 LLM 的 train，保证狗池不被农民花光。
- 本轮数据：矿物 0 → 峰值 872，人口 8/18 → 30/34；终局 9 农民、10 狗、2 宿主、
  1 基地、1 狗池（约 t=300 s）。`attack_move` 共下发 7 批，约 185 s 打到敌方基地。
- 已知问题：LLM 偶尔把 `attack_move` 目标写成自己基地坐标，和宏层的远端目标互相拉扯，
  狗会在半路折返（视频 200–240 s 能看到）。下一步：宏层已攻击后过滤 LLM 的
  `attack_move`，并给 LLM 提供敌方基地坐标而不是全部矿点。

### 12.4 启动

```bash
cd ~/sc-vm/ai/bwapi
./demo_run.sh --rec 240 --seconds 300 --interval 4 \
    --llm http --llm-model deepseek/deepseek-flash
```

`demo_run.sh` 会先 hard stop/start VM，再 `run_chain.sh`；检测到日志里的
`[game] RUNNING` 后开始录制。XP 上星际有时以最小化状态启动、intro/菜单不获得焦点不前进，
脚本在加载阶段每 10 s 点一次 (300,462)（任务栏项/控制台空白处），直到 RUNNING。

### 12.5 第二轮：攻击仲裁 + 经济扩张（2026-12-02 22:00）

**折返修复**
- prompt 增加敌基地坐标框：`ENEMY BASE near (x,y), attack_move MUST be inside x=.. .., y=.. ..`。
- 宏层已发起进攻后（`last_attack > 0`），LLM 的 `attack_move` 走仲裁
  `filter_attack_targets()`：目标距自家主基地 < 800 px，或距自家基地比距敌基地更近，
  直接丢弃并打 `[filter] attack_move->own base dropped target=(x,y) d_own=.. d_enemy=..`。
- 本轮 46 条 `attack_move` 全部落在敌方半场（40 条 (3808,464)，6 条敌基地 800 px 内），
  `[filter]` 0 条——prompt 约束已经让 LLM 不再指自家基地，折返消失；过滤逻辑另有
  单测覆盖（自家基地/自家半场目标均被丢弃）。

**经济扩张**
- `矿 > 400 且基地 < 2`，或 `幼虫 < 2 且矿 > 300` → 造第二个 Hatchery；
  先找 600–2600 px 内的自然分矿，Benzene1.1 只有两个主矿、没有分矿，
  自动退回“主场旁 macro hatch”（日志写明 `no natural -> macro hatch`）。
- 每次决策打日志：`[macro] expand -> Hatchery tile (14,97) minerals=304 bases=1 larva=0 reason=larva<2, no natural -> macro hatch`。
- 补 Overlord 移进宏层（不再等 LLM 轮次）：`supply_left <= 2 && 矿 >=100` 且有幼虫即补。
- 出手门槛从 4 只狗降到 2 只，第一波推进提前到约 t=200–225 s。

**本轮数据**（`demo2.mp4`，240.08 s / 2881 帧 / 12 fps / 9.13 MB）
- 29 轮 LLM（deepseek-flash），344.1 s，0 fallback；矿物峰值 618、终值 618。
- 终局自有：2 个 Hatchery（主基地 + 512,3248 macro hatch）、8 狗、10 农民、2 宿主、
  1 狗池；`attack_move` 46 条全部指向敌方半场。
- 关键帧：`demo2_f1.png`（100 s 经济）、`demo2_f2.png`（225 s 部队集结）、
  `demo2_f3.png`（232 s 镜头跟随部队向敌方推进）。


### 12.6 镜头平滑 + 单单位跟随（2026-12-03）

**问题**：老实现每 1.5 s 直接 `SetScreenPosition`，画面是硬跳；目标点来自单帧
平均，单位增减/抖动会让镜头来回抽。

**改法（agent 只给目标，bridge 每帧插值）**
- `agent.py --camera-interval 0.5` 只负责「看哪儿」：
  `--follow hero|busy|army|cycle`
  - `hero`：固定跟第一个出场的战斗单位，死了自动换下一个（最稳，推荐默认）
  - `busy`：跟当前在移动/攻击的单位里最早出场的那个
  - `army`：跟部队中心（旧行为），目标点做 EMA(0.25) 平滑
  - `cycle`：三档每 45 s 轮换，用于对比
- bridge `camera_tick()` 每个游戏帧执行：目标点 EMA(0.35) → 视口位置按
  `remaining × 10%/帧` 逼近，单帧最多 20 px；距离 ≤2 px 停止发指令。
  即「基地↔部队」是一条 1.5–3 s 的缓动，不是瞬移。
- 单位跟随由 bridge 每帧直接读 `units[index]` 的实时坐标（agent 不用重发）；
  单位消失时保持最后位置并打日志，agent 在下一轮（≤0.5 s）换目标。
- **`GameData.screenX/screenY` 恒为 `32000,32064`**，不能作为「当前镜头」反馈；
  bridge 自己维护视口位置（`CAM["cx"/"cy"]`），只在首帧用一次合法性判断。
- 验证：抽帧看位移连续（见 12.10），`[camera]` 日志每 2 s 一条
  `follow=<模式> unit=<index> center=(x,y)`。

### 12.7 击杀 / 损失统计（不靠 HP 估算）

`agent.py` 里 `CombatTracker`：BWAPI 4.1.1 的 `UnitData.id` 恒为 0，所以用
**跨帧最近邻关联**做身份：
- 每个 10 Hz 快照按 `(type, x, y)` 与上一帧匹配，同类型、距离 < 140 px，
  全局最小距离优先；两侧分别匹配（我方 / 敌方）。
- 轨迹连续 6 s 没再出现即判定消失：我方单位消失 = 损失；敌方单位消失且消失时
  750 px 内有我方战斗单位 = 击杀，否则记为「离开视野」不计。
- 输出 `logs/iN/combat-<ts>.json`：`kills / losses`、`killed_by_type`、
  `lost_by_type`、`timeline_30s`（每 30 s 的累计击杀/损失/存活）、`events`
  （逐条击杀/损失时间点）；同时每 30 s 在运行日志打
  `[combat] 30s kills=.. losses=.. alive=../..`。

### 12.8 建造顺序状态机（发展）

`BUILD_ORDERS["hydra"]` 是一张可配置表，宏层每次 tick 只推进「第一个未完成」的
一步；LLM 只做高层选择（`--build-order hydra`），不逐步问：

```
狗池 200 → 气矿(Extractor) 50 → 3 农民采气 → 4 条狗 → 刺蛇塔 100/100
→ 6 条刺蛇 75/25 → 开二矿 300 → 升二级基地 150/100 → 飞龙塔 200/150 → 6 飞龙
```

- 采气：Extractor 建在气矿上（bridge 对气矿跳过静态可建造判定，改用
  `UC_MORPH/GATHER` 原生指令）；完成后 3 个农民 `gather` 到 Extractor。
- 每个 tick 记录 `[stage] 阶段 | next=下一步 | blocked=原因`，原因区分为
  `缺矿 a/b`、`缺气 a/b`、`缺幼虫`、`缺农民`、`缺人口`、`看不到气矿`、
  `等建造中`、`建造超时，换位置重试`。
- **一次只发一条建造指令**（`build_gate`，45/30/25 s 超时）：老代码每 2 s 重发，
  农民的走路进度被反复打断，气矿永远建不成（实测 8 分钟 0 气）。
- 宿主血量：`--attack-min 8` 才推；有 4 条刺蛇也推；推完继续补兵，30 s 重发一次。
- 宿主补 Overlord 加 22 s 冷却，修掉「供给没到账就再买一个」的连买。

### 12.9 策略日志 + 视频字幕

- `agent.py` 每轮写一行人话 + 同一文本进 jsonl：
  ```
  [65.2s] 阶段: 前期经济 | 想法: 按建造顺序推进到「气矿」 | 动作: 采集|建造气矿 | 卡点: 缺气 40/100
  ```
- `logs/iN/strategy-<ts>.log` 第一行是 `# start <epoch>`，供字幕对齐。
- `record.py` 在 `*.stats.json` 写 `start_epoch`；`subtitles.py` 用
  `agent_start + t - record_start` 把日志变成 ASS，**左 i1 / 右 i2**，单行、
  贴最底部、半透明黑底白字，再 `ffmpeg -vf ass=` 烧进 1280×480 双画面。
  ```
  ./subtitles.py --left logs/i1/strategy-A.log --right logs/i2/strategy-B.log \
     --left-meta videos/versus_i1.stats.json --right-meta videos/versus_i2.stats.json \
     --video videos/versus_raw.mp4 --out-video videos/versus2.mp4 \
     --font "Hiragino Sans" --fontsize 20 --alpha 99000000 --maxchars 34
  ```
  参数：`--fontsize 19`（≈画面高 4%），`--alpha 99000000`（AA=0x99，约 60% 黑底），
  `MarginV 2` 贴底；左侧字幕 `MarginL 152` 让开小地图，右侧 `MarginR 10`；
  `--maxchars 26` 控制每侧字数（超出截断加 …）；`--fields idea` 改显示「想法」而不是
  「动作」；`--font "Hiragino Sans"` 是 fontconfig 认到的中文字体。

### 12.11 还没解决的问题（2026-12-03）

1. **东侧主矿的狗池建不出来**：`build_near` 在 (119,16) 找到的「合法」位游戏一律拒绝；
   西侧主矿 (9,99) 一次就成。怀疑 `hasCreep` 在 x 较大处按 `[x][y]` 读到的是假阳性
   （`dual_grid=True` 的兜底会接受转置读法才成立的格子）。下一步：把网格读法做一次
   「用自家 Hatchery 的 creep bbox 自检」的启动期校验，再决定索引顺序。
2. **气矿位语义不一致**：西侧主矿 Extractor 落在 `(px-64, py-32)/32`（偏移 -2,-1）能建成；
   东侧主矿连试 (-2,-1)、(-1,-1)、(-2,0)、(-1,0) 都不成。因为气矿位建错会被游戏直接拒绝，
   只能逐个试 + 超时轮换，代价大。
3. **击杀统计**：早期版本用「6 秒没再看到」判定消失，宿主卡顿（LLM/录制）会让整队
   单位同时过期，损失被放大到 100+；已改为按**游戏时间**判定。敌方身份也不能用
   `isEnemy/participating`（LAN 人类槽位不可靠），改为「非我 + 非资源」。见 12.12。

### 12.12 最终一局的数字（`versus2.mp4`，2026-12-03 01:01）

- 300.08 s / 2881 帧/侧 / 12 fps / 1280×480 / 24.6 MB；两侧都跑 LLM（http 网关，
  单轮 2.6–24.6 s），i1 28 轮、i2 31 轮，0 fallback。
- 击杀/损失（`logs/iN/combat-*.json`）：
  - i1（西侧主矿）：击杀 7（农民×6、气矿×1），损失 1 农民；终局只剩 10 狗 + 4 宿主，
    基地与农民被推平。
  - i2（东侧主矿）：击杀 43（狗×24、农民×18、气矿×1），损失 69 狗；终局 1 基地 +
    狗池 + 气矿 + 14 狗 + 16 农民。
  - 30 s 时间线：0–180 s 双方 0 击杀（各自运营、狗还没碰面），210 s 起 i2 一波狗
    打进 i1 主矿，击杀集中在 210–270 s，与画面一致。
  - 口径说明：自己的单位消失=损失（可靠）；敌方要看「消失瞬间我方 750 px 内有兵」
    才算击杀，所以远距离补刀/视野外的战果不会计入，两边数字天然不对称。
- 发展：狗池双方都建成；i1 气矿两次尝试未成，i2 气矿建出来了但 **gas 仍是 0**，
  没走到刺蛇塔/刺蛇。卡点见 12.11。
- 镜头：`--follow hero`，硬切 0 次；`camera30_i1.mp4` 是从 60 s 起 30 s 的左侧画面。


- 300 s、1280×480@12fps、两台各 2881 帧；左侧 i1、右侧 i2，底部双语字幕。
- 镜头平滑**只做了实现，没有做定量验证**：`scdet` 的输出没有被正确解析（计数 0 不代表
  没有硬切），`camera30_i1.mp4` 也还没逐帧核对；`hero/busy/army` 三种模式的观感对比
  **没有跑**，下面不给推荐结论，默认值暂定 `hero`（理由只是逻辑上最稳）。
- 关键帧 `versus2_f1/f2/f3.png` = 75 s 经济期 / 180 s 双方基地 / 245 s 交战。
- 仍然没解决：`SC-XP-2`（东侧主矿）的狗池 `build_near` 落在 (119,16) 反复被游戏
  拒绝，气矿位在不同主矿上语义不一致（西侧 (-2,-1) 正确、东侧四次失败），
  因此这一局 **gas 仍为 0**，没走到刺蛇塔/刺蛇。见 12.11。


## 11. 两台 VM 真联机 1v1（LAN，2026-12-02 跑通）

`SC-XP-1` 建房、`SC-XP-2` 加入，同一局 Benzene，两个 agent 各控一方。

### 11.1 前置：guest 之间要通

两台都是 `hostonly`（宿主 `bridge100` = 172.16.196.1），默认 XP 防火墙开着，
互相 ping 不通。放开 LAN 端口与 ICMP：

```bat
netsh firewall set portopening protocol=UDP port=6112 name=StarCraftUDP mode=enable
netsh firewall set portopening protocol=TCP port=6112 name=StarCraftTCP mode=enable
netsh firewall set icmpsetting 8 enable
netsh firewall add allowedprogram program=C:\StarCraft\StarCraft.exe name=StarCraft mode=enable
```

验证：`ping 172.16.196.129` 通 + 宿主 `tcpdump -i bridge100 udp port 6112`
能看到两台互发 19 字节同步包（说明真的进了同一局）。

### 11.2 bwapi.ini：host / join 只差一个 `map`

BWAPI 4.1.1 的 auto_menu 原生支持 LAN，`[auto_menu]` 关键项：

| 项 | 建房方 (i1) | 加入方 (i2) |
| --- | --- | --- |
| `auto_menu` | `LAN` | `LAN` |
| `lan_mode` | `Local Area Network (UDP)` | 同左（必须完全一致） |
| `game` | `BWAPI` | `BWAPI`（游戏名，加入方靠它找局） |
| `map` | `maps/BroodWar/AIIDE/(2)Benzene.scx` | **留空**（留空=加入，非空=建房） |
| `game_type` | `ONE_ON_ONE` | 同左 |
| `race` | `Zerg` | 同左 |
| `wait_for_min_players` / `wait_for_max_players` | `2` / `2` | 同左 |
| `speed_override`（`[starcraft]`） | `30` | 被忽略，只有建房方生效 |

`~/sc-vm/ai/bwapi/edit_ini.py` 一条命令写好一边：`C:\Python34\python.exe C:\sc-ai\edit_ini.py host|join`。
改注释掉的键用 `setini2.py`（它匹配 `;key =`）。

### 11.3 启动顺序（run_chain.sh 已内置）

```bash
cd ~/sc-vm/ai/bwapi
./run_chain.sh --instance 1 --llm rules --seconds 600 --click ""   # 建房
sleep 12
./run_chain.sh --instance 2 --llm rules --seconds 600 --click ""   # 加入
```

`--click ""` 必须加：LAN 局没有 Tips 框，agent 默认会在 frame=0 时反复点
(196,262)，那正好是菜单/大厅按钮，会把开局点歪。

### 11.4 这次踩到的三个坑（都已修）

1. **bridge 连到「上一个还没死透的 StarCraft」**
   `Local\bwapi_shared_memory_game_list` 里残留旧 pid，旧 bridge 会挑中它，
   于是新局永远停在 `frame=0`（BWAPI 等客户端，客户端在等一个死进程）。
   - `bridge.py: open_game()` 现在用 `OpenProcess`+`GetExitCodeProcess` 过滤掉已死 pid；
   - `run_chain.sh` 先跑 `prepare_sc.bat`（taskkill 后轮询直到进程真没了）再起 bridge。
2. **地图网格下标是 `[x][y]` 不是 `[y][x]`**
   `placeable()` 用 `isBuildable[y][x]` 读，结果基地周围全被判「not buildable」，
   Spawning Pool 反复重试、矿堆到 1000+ 也出不了狗。
   判据：`hasCreep` 转置后正好落在自己主基地周围（bbox 与 hatch tile 对齐）。
   现在 `isBuildable[x][y] or hasCreep[x][y]`，Zerg 在 creep 上也能建。
3. **加入方找不到局就停在 LAN 大厅**：`map` 留空时 BWAPI 只加入不建房，
   列表里没有同名局就一直等着（截图确认）。单独调试一边时要么先起另一台，
   要么给它换一个独立 `game` 名。

### 11.5 联机后的实测状态

```
i1: frame=... inGame=True self=0 players=3 map='Benzene1.1' 128x112 fps=33
i2: frame=... inGame=True self=1 players=3 map='Benzene1.1' 128x112 fps=33
startLocations = [(117,13), (7,96)]
```

`players=3` = 两个真人 + Neutral；`self` 一边 0 一边 1，说明是同一局。
`enemy_center()` 现在优先用 `startLocations` 里离自己最远的那个（战争迷雾下
看不到对面矿，靠固定出生点才靠得住）。

### 11.6 双画面视频

```bash
./record.py --instance 1 --out videos/versus_i1.mp4 --seconds 200 &
./record.py --instance 2 --out videos/versus_i2.mp4 --seconds 200 &
ffmpeg -i videos/versus_i1.mp4 -i videos/versus_i2.mp4 \
  -filter_complex "[0:v][1:v]hstack=inputs=2[v]" -map "[v]" \
  -c:v libx264 -preset veryfast -crf 22 -pix_fmt yuv420p -movflags +faststart videos/versus.mp4
```

实测 200s、1280x480@12fps、两台各 2401 帧、0 丢帧。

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

证据：
- `logs/i1/gas-test-20261204-012243.json`（**一个农民**：`verdict.ok=true`、
  `gas 0→8` 用 5 s、`drone_orders=[81]`、`extractor=50`）
- `logs/i1/gas_proof.png`：同一次运行结束时的截图，HUD 气量 8，画面里就是那个
  气矿（Hatchery 上的绿色 Extractor）
- `logs/i1/gas-test-20261204-001027.json`：3 农民版本（4.3 s，最早那次打通）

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

### 12.16.2 第二版（480 s）暴露的东侧气矿问题（已修，未复验）

`versus3_take2` 里 i1（东侧主矿）整局气 = 0：60 多个气矿候选点全部被游戏拒绝。
两条原因都出在「一次拒绝就换点」的策略上：

1. **钱不够时游戏静默拒绝**：16 个农民在不停训练，矿在 50 附近抖动；建造指令
   真正执行的那一帧如果矿 < 50，游戏直接丢弃指令，无人机继续采矿。host 只能看到
   「3 s 后 order 还是采矿」，于是把好点当成坏点烧掉了。
   现在 `try_build_step` 记下发送时的矿量，`mins < cost` 时判为「钱不够」并**原地重试**。
2. **候选点耗尽就永久放弃**：老逻辑 `n >= len(tiles)` 后写「没有可用建造点」，
   这一局剩下的时间再也不会试。现在气矿点用 60 个候选（14 个经典偏移 + ±4 密集
   扫描），一轮失败先换另一个气矿，两个都失败才冷却 15 s 再来。
3. 顺手把 `block_reason` 命中时清空 `build_try` 的行为去掉，否则矿量抖动会让尝试
   计数反复归零、永远停在 attempt 1。
