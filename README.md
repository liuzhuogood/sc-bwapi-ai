# SC-XP-1 AI 控制通道

Windows XP 虚拟机 `SC-XP-1`（星际争霸 + BWAPI）的自动化工具集。
所有脚本在宿主 `10.0.0.12` 的 `~/sc-vm/ai/` 下运行。

## 1. 截图 / 输入 / VNC

| 文件 | 作用 |
| --- | --- |
| `shot.py <out.png>` | 截 XP 画面，640x480，`~0.18s` |
| `input.py click x y` `key win+r` `type "..."` | 向 XP 发送鼠标/键盘 |
| `vnc.py` | 纯标准库 RFB 客户端，连 VM 内置 VNC `127.0.0.1:15900`，密码 `1` |

```bash
./shot.py /tmp/xp.png              # 默认 vnc 后端
./shot.py /tmp/xp.png --via vmrun  # 0.4s 兜底（VIX captureScreen）
./input.py click 20 467            # XP 开始按钮
./input.py key win+r type "notepad" key enter
```

### 陈旧帧问题（已修）

VMware 内置 VNC 只在有画面变化时才推送矩形，纯静态桌面下重复请求
全屏会拿到上一次缓存的图。`shot.py` 现在在取帧前做一次**指针微动**：

1. 读取 `/tmp/sc-xp-pointer.json`（`input.py` 每次 move/click 后写入最后坐标，
   未知时用 `(1,1)`）；
2. 用同一条 VNC 连接把指针移到 `x+1`，再移回 `x`（两次 pointer 事件，净位置不变）；
3. 再发 FramebufferUpdateRequest。

注意点：

- 微动确实会移动真实指针（VNC 没有「查询当前指针」的接口），所以坐标靠
  `input.py` 记录；直接用手在 VMware 窗口里点过之后，记录会过期，微动会
  把指针挪到旧位置。需要精确悬停时先 `input.py move x y` 校准一次。
- 微动会让被悬停的控件产生一次 hover 重绘，属于正常现象，不是截到别的窗口。
- 截图本身是实时的：打字后立刻可见（已实测）；任务栏时钟/输入框光标闪烁会
  让连续截图的 MD5 不完全相同，比对时应忽略这些小区域或比对「是否有变化」。
  实测（2026-11-30）：连续 5 张里只有命令提示符的闪烁光标区域（24 像素）在变，
  `win+r` 打开记事本后下一张立即出现记事本窗口，关闭后下一张也立即回到桌面。
- 不要用 `--no-nudge` 做常规截图，只有调试时才用。

## 2. 游戏内自动化

`bwapi/` 子目录：星际 1.16.1 + BWAPI 4.1.1 的共享内存桥接，
XP 内 Python 3.4 读游戏状态，TCP 送到宿主。见 `bwapi/README.md`。

## 3. 宿主机上的辅助

- `vmrun`：`/Applications/VMware Fusion.app/Contents/Public/vmrun`
- `vmrun -gu sc1 -gp 1` 只有在 `sc1` 交互登录时才可用；`-gu Administrator -gp 1`
  用于后台执行命令（注意它落在 session 0，**GUI 程序可能不出现在可见桌面**，
  要显示窗口请在可见控制台里启动）。
- 往 guest 传文件：`vmrun -gu Administrator -gp 1 copyFileFromHostToGuest`。
- 从 guest 取文件：`copyFileFromGuestToHost`。
- 在 guest 执行命令：`runProgramInGuest` + `cmd.exe /c "... > C:\out.txt 2>&1"`，
  再把 `C:\out.txt` 取回。**必须重定向 stdout**，否则 vmrun 会报
  `The filename or extension is too long.`（guest 进程的初始工作目录很长）。
