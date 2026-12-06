"""BWAPI 4.1.1 shared-memory bridge for Windows XP.

Runs INSIDE the StarCraft guest and speaks the same protocol as BWAPI's own
Client (BWAPIClient/Source/Client.cpp):

  * find the game in  Local\\bwapi_shared_memory_game_list   (GameTable)
  * open the pipe    \\.\\pipe\\bwapi_pipe_<pid>
  * map the data     Local\\bwapi_shared_memory_<pid>         (GameData)
  * handshake: read an int 2 from the pipe (server grants access)
  * per frame: write int 1, read ints until 2, then read GameData

State is serialised to JSON and sent line-by-line over TCP to the host;
commands come back on the same socket as JSON lines.

    python bridge.py --host 172.16.196.1 --port 2019
"""

import argparse
import binascii
import ctypes
import errno
import json
import socket
import sys
import time

from ctypes import wintypes
import game_data_layout as L

GAME_TABLE_NAME = "Local\\bwapi_shared_memory_game_list"

# camera follow: base buildings and non-army unit types (both races).
BASE_TYPES = (131, 132, 133, 106)          # Hatchery/Lair/Hive + Command Center
NO_CREEP_TYPES = frozenset([106, 109, 110, 111, 112, 113, 114, 115, 116,
    117, 118, 120, 122, 123, 124, 125])       # all Terran buildings: no creep needed
NON_ARMY_TYPES = (35, 36, 41, 42, 7)      # Larva/Egg/Drone/Overlord + SCV

# tile footprints used to reject illegal build spots before they reach the game
BUILD_SIZES = {131: (4, 3), 132: (4, 3), 133: (4, 3),
               135: (3, 2), 141: (3, 3), 139: (2, 2), 142: (3, 2), 149: (2, 2),
               143: (2, 2),
               # Terran
               106: (3, 3), 109: (3, 2), 111: (4, 3), 113: (4, 3),
               114: (4, 3), 124: (2, 2), 125: (3, 3), 122: (3, 2), 110: (2, 2)}
GAS_BUILDINGS = (149, 110)   # Extractor / Refinery sit on a geyser

# StarCraft's map viewport at 640x480 (the bottom ~120 px is the console/HUD).
VIEW_W, VIEW_H = 640, 360

# Camera smoothing: the agent only says "look there"; the bridge walks the
# viewport toward it once per game frame (~30 fps) so the picture never jumps.
CAM_FRAC = 0.10        # share of the remaining distance covered per frame
CAM_MAX_STEP = 20.0    # px/frame cap, so a base<->army switch eases instead of cutting
CAM_ARRIVE = 2.0       # px: close enough, stop issuing commands
CAM_EMA = 0.35         # smoothing of the *target* point (kills unit jitter)
CAM = {"active": False, "mode": "base", "index": -1,
       "tx": None, "ty": None, "sx": None, "sy": None,
       "cx": None, "cy": None,
       "log_t": 0.0, "hold_t": 0.0}
CAMTRACE = {"on": True}
LAST_BUILD = {}
# last command the bridge refused locally (grid check): the host uses it to
# rotate to the next candidate immediately instead of waiting out the timeout
REJECT = {}


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.OpenFileMappingA.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCSTR]
kernel32.OpenFileMappingA.restype = wintypes.HANDLE
kernel32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.c_size_t]
kernel32.MapViewOfFile.restype = wintypes.LPVOID
kernel32.CreateFileA.argtypes = [wintypes.LPCSTR, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]
kernel32.CreateFileA.restype = wintypes.HANDLE
kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.SetCommTimeouts.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

FILE_MAP_READ = 0x0004
FILE_MAP_WRITE = 0x0002
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value


class GameTable(ctypes.Structure):
    _fields_ = [("serverProcessID", ctypes.c_uint),
                ("isConnected", ctypes.c_bool),
                ("lastKeepAliveTime", ctypes.c_uint)]


class GameTableArr(ctypes.Structure):
    _fields_ = [("gameInstances", GameTable * 8)]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [("ReadIntervalTimeout", wintypes.DWORD),
                ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
                ("ReadTotalTimeoutConstant", wintypes.DWORD),
                ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
                ("WriteTotalTimeoutConstant", wintypes.DWORD)]


def log(msg):
    print("[bridge] %s" % msg)
    sys.stdout.flush()


class Pipe(object):
    """int32 message pipe to the BWAPI server."""

    def __init__(self, handle):
        self.handle = handle
        self.buf = ctypes.c_int(0)
        self.written = wintypes.DWORD(0)

    def send(self, value):
        self.buf.value = value
        ok = kernel32.WriteFile(self.handle, ctypes.byref(self.buf), 4,
                                ctypes.byref(self.written), None)
        return bool(ok)

    def recv(self):
        got = wintypes.DWORD(0)
        ok = kernel32.ReadFile(self.handle, ctypes.byref(self.buf), 4,
                               ctypes.byref(got), None)
        if not ok or got.value != 4:
            return None
        return self.buf.value


def process_alive(pid):
    """True if pid is a running process (stale BWAPI rows must be skipped)."""
    PROCESS_QUERY_INFORMATION = 0x0400
    STILL_ACTIVE = 259
    h = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h)


def open_game():
    """Locate a running BWAPI game and return (pdata, pipe, error)."""
    h = kernel32.OpenFileMappingA(FILE_MAP_READ | FILE_MAP_WRITE, False,
                                  GAME_TABLE_NAME.encode("ascii"))
    if not h:
        return None, None, "game table not found err=%d" % ctypes.get_last_error()
    table = ctypes.cast(kernel32.MapViewOfFile(h, FILE_MAP_READ | FILE_MAP_WRITE,
                                               0, 0, ctypes.sizeof(GameTableArr)),
                        ctypes.POINTER(GameTableArr)).contents
    pid = 0
    stale = []
    for i in range(8):
        gi = table.gameInstances[i]
        if not gi.serverProcessID:
            continue
        # A killed StarCraft leaves its row behind (pipe err=231 then err=2),
        # so only trust rows whose process is still alive.
        if not process_alive(gi.serverProcessID):
            stale.append(gi.serverProcessID)
            continue
        pid = gi.serverProcessID
    if not pid:
        if stale:
            return None, None, ("stale game instance(s) %s, waiting for a live one"
                                % stale)
        return None, None, "no game instance in shared memory table"
    log("server pid %d" % pid)

    pipe = kernel32.CreateFileA(("\\\\.\\pipe\\bwapi_pipe_%d" % pid).encode("ascii"),
                                GENERIC_READ | GENERIC_WRITE, 0, None,
                                OPEN_EXISTING, 0, None)
    if not pipe or pipe == INVALID_HANDLE:
        return None, None, "cannot open bwapi pipe err=%d" % ctypes.get_last_error()

    name = ("Local\\bwapi_shared_memory_%d" % pid).encode("ascii")
    hm = kernel32.OpenFileMappingA(FILE_MAP_READ | FILE_MAP_WRITE, False, name)
    if not hm:
        return None, None, "cannot open shared memory mapping"
    # map the whole section (size 0) - the GameData view is ~31 MB
    addr = kernel32.MapViewOfFile(hm, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, 0)
    if not addr:
        return None, None, "cannot map shared memory err=%d" % ctypes.get_last_error()

    timeout = COMMTIMEOUTS(0, 0, 3000, 0, 3000)
    kernel32.SetCommTimeouts(pipe, ctypes.byref(timeout))

    return ctypes.cast(addr, ctypes.POINTER(L.GameData)), Pipe(pipe), None


def read_state(gd, limit=300):
    data = gd.contents
    self_id = data.self
    players = []
    for i in range(min(12, max(0, data.playerCount))):
        p = data.players[i]
        players.append({
            "participating": bool(p.isParticipating),
            "id": i,
            "name": p.name.decode("ascii", "replace"),
            "race": p.race,
            "minerals": p.minerals,
            "gas": p.gas,
            "supplyUsed": p.supplyUsed[i] if i < 3 else 0,
            "supplyTotal": p.supplyTotal[i] if i < 3 else 0,
            "isEnemy": bool(p.isEnemy[self_id]) if 0 <= self_id < 12 else False,
        })

    units = []
    vis = self_id if 0 <= self_id < 9 else 0
    for i in range(10000):
        u = data.units[i]
        if not u.exists:
            continue
        if u.player != self_id and not u.isVisible[vis]:
            continue
        units.append({
            "index": i,
            "id": u.id,
            "player": u.player,
            "type": u.type,
            "x": u.positionX,
            "y": u.positionY,
            "hp": u.hitPoints,
            "order": u.order,
            "isIdle": bool(u.isIdle),
            "isMoving": bool(u.isMoving),
            "isCompleted": bool(u.isCompleted),
        })
        if len(units) >= limit:
            break

    # debug: log player supply
    for pp in players:
        if pp["id"] == self_id:
            log("player %d: supply %d/%d min=%d gas=%d" % (
                pp["id"], pp["supplyUsed"], pp["supplyTotal"],
                pp["minerals"], pp["gas"]))
    return {
        "frame": data.frameCount,
        "inGame": bool(data.isInGame),
        "self": self_id,
        "map": data.mapName.decode("ascii", "replace").rstrip("\x00"),
        "mapWidth": data.mapWidth,
        "mapHeight": data.mapHeight,
        "isMultiplayer": bool(data.isMultiplayer),
        "startLocations": [
            {"x": data.startLocations[i].x, "y": data.startLocations[i].y,
             "px": data.startLocations[i].x * 32 + 16,
             "py": data.startLocations[i].y * 32 + 16}
            for i in range(min(8, max(0, data.startLocationCount)))],
        "screenX": data.screenX,
        "screenY": data.screenY,
        "isPaused": bool(data.isPaused),
        "fps": data.fps,
        "playerCount": data.playerCount,
        "players": players,
        "playersRaw0": binascii.hexlify(ctypes.string_at(
            ctypes.cast(gd, ctypes.c_void_p).value
            + L.GameData.players.offset, 200)).decode("ascii"),
        "playersRaw1": binascii.hexlify(ctypes.string_at(
            ctypes.cast(gd, ctypes.c_void_p).value
            + L.GameData.players.offset
            + ctypes.sizeof(L.PlayerData), 200)).decode("ascii"),
        "lastBuild": LAST_BUILD,
        "lastReject": REJECT,
        "units": units,
    }


def probe(gd, c):
    """Sample the section twice from inside the game process and log ints that tick."""
    import struct
    lo = int(c.get("lo", 0))
    hi = int(c.get("hi", 3600000))
    secs = float(c.get("seconds", 2.0))
    base = ctypes.cast(gd, ctypes.c_void_p).value
    a = ctypes.string_at(base + lo, hi - lo)
    time.sleep(secs)
    b = ctypes.string_at(base + lo, hi - lo)
    rows = []
    for off in range(0, len(a) - 4, 4):
        va = struct.unpack("<i", a[off:off + 4])[0]
        vb = struct.unpack("<i", b[off:off + 4])[0]
        if va != vb:
            d = vb - va
            if 0 < d < 200000:
                rows.append((lo + off, va, vb, d))
    with open("C:\\scan_bridge.log", "w") as f:
        f.write("window %d..%d over %.1fs, %d changed ints\n" % (lo, hi, secs, len(rows)))
        for r in rows[:200]:
            f.write("@%d  %d -> %d (+%d)\n" % r)
    log("probe done: %d changed ints" % len(rows))
    return rows


def _clamp_screen(data, cx, cy):
    """Top-left of the 640x480 viewport, clamped so the map never shows a void."""
    half_w, half_h = VIEW_W // 2, VIEW_H // 2
    max_x = max(0, data.mapWidth * 32 - VIEW_W)
    max_y = max(0, data.mapHeight * 32 - VIEW_H)
    x = max(0, min(max_x, int(cx) - half_w))
    y = max(0, min(max_y, int(cy) - half_h))
    return x, y


def camera_set(data, c):
    """Record a new target; the actual movement happens in camera_tick()."""
    mode = c.get("mode", "base")
    CAM["active"] = True
    CAM["mode"] = mode
    CAM["index"] = int(c.get("index", -1))
    if mode == "unit" and 0 <= CAM["index"] < 10000:
        u = data.units[CAM["index"]]
        if u.exists and u.player == data.self:
            # seed directly: the easing comes from the viewport interpolation
            CAM["sx"], CAM["sy"] = float(u.positionX), float(u.positionY)
            CAM["tx"], CAM["ty"] = CAM["sx"], CAM["sy"]
        # a dead/unknown index keeps the previous target until the agent
        # retargets (camera_tick logs the wait, it does not jump home)
    elif "x" in c and "y" in c:
        CAM["tx"], CAM["ty"] = float(c["x"]), float(c["y"])
        CAM["sx"], CAM["sy"] = CAM["tx"], CAM["ty"]
    else:
        tgt = screen_target(data, mode, CAM["index"])
        if tgt is not None:
            CAM["tx"], CAM["ty"] = float(tgt[0]), float(tgt[1])
            CAM["sx"], CAM["sy"] = CAM["tx"], CAM["ty"]
    now = time.time()
    if now - CAM["log_t"] > 0.5:
        log("camera target mode=%s index=%d (%s,%s) dest=%s" % (
            mode, CAM["index"], CAM["tx"], CAM["ty"],
            _clamp_screen(data, CAM["tx"], CAM["ty"]) if CAM["tx"] is not None
            else None))
        CAM["log_t"] = now


def _issue_screen(data, x, y):
    m = data.commandCount
    if m >= L.MAX_COMMANDS:
        return False
    gcmd = L.Command()
    gcmd.type = 1              # GameCommand::SetScreenPosition
    gcmd.value1 = x
    gcmd.value2 = y
    data.commands[m] = gcmd
    data.commandCount = m + 1
    return True


def _sane_view(data, x, y):
    """Is (x,y) a plausible viewport top-left on this map?"""
    if x is None or y is None:
        return False
    return (0 <= x <= max(0, data.mapWidth * 32 - VIEW_W)
            and 0 <= y <= max(0, data.mapHeight * 32 - VIEW_H))


def camera_tick(gd):
    """One smoothing step per game frame, then one trace line.

    2026-12-04: the trace exists so camera smoothing can be *measured* instead
    of eyeballed: every frame writes "[cam] f=<frame> cx=<x> cy=<y> mode=<m>",
    and cam_analyze.py turns that into per-mode displacement stats (hard cuts,
    p95 step, total travel).  Costs ~55 bytes/frame in C:\\bridge2.log.
    """
    _camera_tick(gd)
    if not CAMTRACE["on"] or not CAM["active"]:
        return
    data = gd.contents
    print("[cam] f=%d cx=%s cy=%s tx=%s ty=%s mode=%s" % (
        data.frameCount, CAM["cx"], CAM["cy"],
        int(CAM["sx"]) if CAM["sx"] is not None else -1,
        int(CAM["sy"]) if CAM["sy"] is not None else -1, CAM["mode"]),
        flush=True)


def _camera_tick(gd):
    """One smoothing step per game frame.  Called right after the frame sync,
    so SetScreenPosition lands on every frame the game actually runs.

    The bridge keeps its own idea of where the viewport is: GameData's
    screenX/screenY field proved unreliable in LAN games (garbage values), and
    feeding those back into the easing pinched the camera at a map corner."""
    if not CAM["active"]:
        return
    data = gd.contents
    if CAM["mode"] == "unit" and 0 <= CAM["index"] < 10000:
        u = data.units[CAM["index"]]
        if u.exists and u.player == data.self:
            CAM["tx"], CAM["ty"] = float(u.positionX), float(u.positionY)
        elif CAM["tx"] is not None:
            now = time.time()
            if now - CAM["hold_t"] > 1.0:
                log("camera: unit %d gone, holding (%.0f,%.0f)" % (
                    CAM["index"], CAM["tx"], CAM["ty"]))
                CAM["hold_t"] = now
    if CAM["tx"] is None:
        return
    # smooth the *target* (single-frame jitter of a unit must not move the view)
    if CAM["sx"] is None:
        CAM["sx"], CAM["sy"] = CAM["tx"], CAM["ty"]
    else:
        CAM["sx"] += (CAM["tx"] - CAM["sx"]) * CAM_EMA
        CAM["sy"] += (CAM["ty"] - CAM["sy"]) * CAM_EMA
    dest_x, dest_y = _clamp_screen(data, CAM["sx"], CAM["sy"])
    if CAM["cx"] is None:
        sx, sy = int(data.screenX), int(data.screenY)
        if _sane_view(data, sx, sy):
            CAM["cx"], CAM["cy"] = sx, sy
        else:
            CAM["cx"], CAM["cy"] = dest_x, dest_y
    cur_x, cur_y = CAM["cx"], CAM["cy"]
    dx, dy = dest_x - cur_x, dest_y - cur_y
    dist = (dx * dx + dy * dy) ** 0.5
    if dist <= CAM_ARRIVE:
        return
    step = max(1.0, min(CAM_MAX_STEP, dist * CAM_FRAC))
    nx = cur_x + dx / dist * step
    ny = cur_y + dy / dist * step
    nx, ny = _clamp_screen(data, nx + VIEW_W // 2, ny + VIEW_H // 2)
    if _issue_screen(data, nx, ny):
        CAM["cx"], CAM["cy"] = nx, ny


def screen_target(data, mode, index):
    own = []
    for i in range(10000):
        u = data.units[i]
        if not u.exists or u.player != data.self:
            continue
        own.append((i, u))
        if len(own) >= 300:
            break
    base = None
    for _, u in own:
        if u.type in BASE_TYPES:
            base = u
            break
    if base is None and own:
        base = own[0][1]
    if mode == "unit":
        for i, u in own:
            if i == index:
                return u.positionX, u.positionY
    elif mode == "army":
        army = [u for _, u in own
                if u.type not in NON_ARMY_TYPES and u.type < 130]
        if army:
            moving = [u for u in army if u.isMoving or u.order not in (0, 3)]
            pick = moving or army
            return (sum(u.positionX for u in pick) // len(pick),
                    sum(u.positionY for u in pick) // len(pick))
    if base is None:
        return None
    return base.positionX, base.positionY


def placeable(data, tx, ty, w, h, require_creep=False, dual_grid=False):
    """Terrain/occupancy check for a building footprint (tiles)."""
    if tx < 0 or ty < 0 or tx + w > data.mapWidth or ty + h > data.mapHeight:
        return False, "outside map"
    creep_ok = 0
    for y in range(ty, ty + h):
        for x in range(tx, tx + w):
            # BWAPI's map grids are indexed [x][y]: verified against the creep
            # that surrounds our own hatchery.  Zerg buildings (except the
            # Extractor) must stand on creep - a buildable-but-dry tile is
            # rejected by the game without any error, which is exactly how the
            # Spawning Pool got lost three times in a row.
            if require_creep:
                creep = data.hasCreep[x][y]
                if dual_grid and not creep:
                    # some maps/base positions only line up with the [y][x]
                    # reading of the creep grid; accept it as a second opinion
                    creep = data.hasCreep[y][x]
                if creep:
                    creep_ok += 1
                elif not data.isBuildable[x][y]:
                    return False, "tile (%d,%d) not buildable" % (x, y)
            elif not (data.isBuildable[x][y] or data.hasCreep[x][y]):
                return False, "tile (%d,%d) not buildable" % (x, y)
            if data.isOccupied[x][y]:
                return False, "tile (%d,%d) occupied" % (x, y)
    if require_creep and creep_ok < w * h:
        return False, "not enough creep in (%d,%d)+%dx%d" % (tx, ty, w, h)
    return True, ""


def find_build_tile(data, tx, ty, w, h, radius=12):
    """Nearest legal tile around (tx,ty) for a Zerg building (creep required)."""
    tiles = find_build_tiles(data, tx, ty, w, h, radius=radius)
    return tiles[0] if tiles else None


def find_build_tiles(data, tx, ty, w, h, radius=12, need_creep=True):
    """Every legal tile around (tx,ty), nearest first.

    2026-12-04: the caller walks this list with a `skip` index instead of
    trusting one guess.  Two rules learned from the east base:
      * the creep grid must be read [x][y] only - the [y][x] fallback produced
        false positives ("legal" tile (119,16) that the game refused forever),
      * the *whole* footprint* must be on creep (a 3x2 building on a footprint
        that is half dry is silently refused), except for Hatchery/Lair/Hive,
        which legitimately go down on bare ground at an expansion.
    """
    offs = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            d = dx * dx + dy * dy
            if d <= radius * radius:
                offs.append((d, tx + dx, ty + dy))
    offs.sort()
    out = []
    for d, x, y in offs:
        ok, _why = placeable(data, x, y, w, h, require_creep=need_creep,
                             dual_grid=False)
        if not ok:
            continue
        # 2026-12-04: tiles that pass the grid check are still refused by the
        # game at the edge of the creep blob (the drone walks over and the
        # placement is rejected).  Score the surrounding creep so the host
        # tries interior tiles first; depth is worth more than proximity.
        depth = 0
        for yy in range(y - 1, y + h + 1):
            for xx in range(x - 1, x + w + 1):
                if 0 <= xx < 256 and 0 <= yy < 256 and data.hasCreep[xx][yy]:
                    depth += 1
        out.append((-depth, d, x, y))
    out.sort()
    return [(x, y) for _nd, _d, x, y in out]


def issue(gd, cmds):
    """Append BWAPIC commands / UnitCommands to the shared buffers."""
    data = gd.contents
    n = data.unitCommandCount
    applied = 0
    for c in cmds:
        if c.get("cmd") == "poke":
            base = ctypes.cast(gd, ctypes.c_void_p).value
            off = int(c["offset"])
            if "hex" in c:
                data_bytes = bytes(bytearray.fromhex(c["hex"]))
                ctypes.memmove(base + off, data_bytes, len(data_bytes))
            else:
                ctypes.c_int32.from_address(base + off).value = int(c["int32"])
            log("poke @%d %s" % (off, c.get("hex") or c.get("int32")))
            applied += 1
            continue
        if c.get("cmd") == "probe":
            probe(gd, c)
            applied += 1
            continue
        if c.get("cmd") == "screen":
            # The camera target is only recorded here; camera_tick() eases the
            # viewport toward it on every following game frame.
            camera_set(data, c)
            applied += 1
            continue
        if c.get("cmd") == "command":
            m = data.commandCount
            if m >= L.MAX_COMMANDS:
                continue
            cmd = L.Command()
            cmd.type = int(c.get("type", 0))
            cmd.value1 = int(c.get("value1", 0))
            cmd.value2 = int(c.get("value2", 0))
            data.commands[m] = cmd
            data.commandCount = m + 1
            applied += 1
            continue
        if c.get("cmd") == "build_near":
            # The host says "a Spawning Pool somewhere around (x,y)"; the bridge
            # owns the map grids, so it enumerates the legal creep tiles once
            # and the host walks them with `skip` (one build attempt per tile).
            btype = int(c.get("extra", 0))
            bw, bh = BUILD_SIZES.get(btype, (1, 1))
            need_creep = (btype not in GAS_BUILDINGS and btype not in BASE_TYPES
                          and btype not in NO_CREEP_TYPES)
            tiles = find_build_tiles(data, int(c.get("x", 0)), int(c.get("y", 0)),
                                     bw, bh, need_creep=need_creep)
            skip = int(c.get("skip", 0))
            if skip >= len(tiles):
                REJECT.update({"type": btype, "x": int(c.get("x", 0)),
                               "y": int(c.get("y", 0)), "frame": data.frameCount,
                               "why": "only %d legal tiles" % len(tiles)})
                log("build_near type=%d: %d legal tiles, skip=%d -> giving up" % (
                    btype, len(tiles), skip))
                continue
            if n >= L.MAX_UNIT_COMMANDS:
                break
            spot = tiles[skip]
            uc = L.UnitCommand()
            uc.unitIndex = int(c.get("unit", -1))
            uc.targetIndex = -1
            uc.x, uc.y = spot
            uc.extra = btype
            uc.type = L.UC_BUILD
            data.unitCommands[n] = uc
            n += 1
            applied += 1
            LAST_BUILD.update({"type": btype, "x": spot[0], "y": spot[1],
                               "frame": data.frameCount, "legal": len(tiles),
                               "skip": skip})
            log("build_near type=%d -> tile (%d,%d) [%d/%d] drone=%d" % (
                btype, spot[0], spot[1], skip + 1, len(tiles), uc.unitIndex))
            continue
        if n >= L.MAX_UNIT_COMMANDS:
            break
        kind = c.get("cmd")
        if kind == "build":
            btype = int(c.get("extra", 0))
            bw, bh = BUILD_SIZES.get(btype, (1, 1))
            tx, ty = int(c.get("x", 0)), int(c.get("y", 0))
            # Refinery/Extractor is placed *on* a geyser, which the static
            # buildability grid marks as a resource tile: skip that check.
            if btype not in GAS_BUILDINGS:
                # strict: the whole footprint must be on creep (Hatchery-class
                # buildings may go on bare ground), see find_build_tiles().
                need_creep = btype not in BASE_TYPES and btype not in NO_CREEP_TYPES
                ok, why = placeable(data, tx, ty, bw, bh,
                                    require_creep=need_creep, dual_grid=False)
                if not ok:
                    REJECT.update({"type": btype, "x": tx, "y": ty,
                                   "frame": data.frameCount, "why": why})
                    log("build rejected type=%d at (%d,%d): %s" % (
                        btype, tx, ty, why))
                    continue
            # 2026-12-04: the game refuses some tiles the grids call legal
            # (east base (119,16) was refused on every attempt).  Log both
            # readings so the next refusal is diagnosable from the guest log.
            try:
                grids = "creep[x][y]=%d creep[y][x]=%d buildable=%d occupied=%d" % (
                    int(data.hasCreep[tx][ty]), int(data.hasCreep[ty][tx]),
                    int(data.isBuildable[tx][ty]), int(data.isOccupied[tx][ty]))
            except Exception:
                grids = "grids out of range"
            log("build type=%d tile=(%d,%d) %s drone=%d" % (
                btype, tx, ty, grids, int(c.get("unit", -1))))
        uc = L.UnitCommand()
        uc.unitIndex = int(c.get("unit", -1))
        uc.targetIndex = int(c.get("target", -1))
        uc.x = int(c.get("x", 0))
        uc.y = int(c.get("y", 0))
        uc.extra = int(c.get("extra", 0))
        if kind == "move":
            uc.type = L.UC_MOVE
        elif kind == "attack_move":
            uc.type = L.UC_ATTACK_MOVE
        elif kind == "stop":
            uc.type = L.UC_STOP
        elif kind == "gather":
            uc.type = L.UC_GATHER
        elif kind == "return_cargo":
            uc.type = L.UC_RETURN_CARGO
        elif kind == "train":
            # extra = UnitTypes id (Zerg_Drone=41, Zerg_Overlord=42, ...)
            uc.type = L.UC_TRAIN
            uc.extra = int(c.get("extra", 0))
        elif kind == "build":
            # x/y are TilePositions (pixels / 32), extra = building type id
            uc.type = L.UC_BUILD
            uc.extra = int(c.get("extra", 0))
        elif kind == "attack":
            uc.type = L.UC_ATTACK_UNIT
        elif kind == "right_click_unit":
            # right-clicking a finished Extractor is the most reliable "go take
            # gas" order (Gather on a refinery was silently ignored in game)
            uc.type = L.UC_RIGHT_CLICK_UNIT
        elif kind == "morph":
            # extra = the unit type the unit morphs into (Hatchery -> Lair)
            uc.type = L.UC_MORPH
            uc.extra = int(c.get("extra", 0))
        elif kind == "right_click":
            uc.type = L.UC_RIGHT_CLICK_POSITION
        else:
            continue
        data.unitCommands[n] = uc
        n += 1
        applied += 1
    data.unitCommandCount = n
    return applied


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="172.16.196.1")
    ap.add_argument("--instance", type=int, choices=(1, 2), default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--fps", type=float, default=10.0,
                    help="max state messages per second")
    args = ap.parse_args()

    if args.port is None:
        args.port = 2018 + (args.instance or 1)

    gd = None
    while gd is None:
        gd, pipe, err = open_game()
        if gd is None:
            log("waiting: %s" % err)
            time.sleep(1.0)
    log("attached to BWAPI shared memory")

    sock = None
    while sock is None:
        try:
            sock = socket.create_connection((args.host, args.port), 5)
            sock.setblocking(False)
            log("tcp connected to %s:%d" % (args.host, args.port))
        except Exception as exc:
            log("tcp connect failed (%s), retrying" % exc)
            time.sleep(1.0)

    # Handshake: the server writes 2 when it accepts this client.
    t0 = time.time()
    while True:
        code = pipe.recv()
        if code == 2:
            break
        if code is not None:
            log("greeting code=%r" % code)
        if time.time() - t0 > 180:
            log("no greeting from server (err=%d)" % ctypes.get_last_error())
            return 1
    log("handshake complete")

    interval = 1.0 / args.fps
    last_send = 0.0
    pending = b""
    outbuf = b""
    game_num = 0
    while True:
        if not pipe.send(1):
            log("pipe write failed err=%d" % ctypes.get_last_error())
            # game ended: wait for a new game instance instead of exiting
            log("game %d ended, waiting for next game..." % game_num)
            sock.send(json.dumps({"event": "game_end", "game": game_num}).encode() + b"\n")
            sock.flush()
            time.sleep(2)
            gd, pipe, err = open_game()
            while gd is None:
                time.sleep(1.0)
                gd, pipe, err = open_game()
            log("attached to new game instance")
            game_num += 1
            # re-handshake
            t0 = time.time()
            while True:
                code = pipe.recv()
                if code == 2:
                    break
                if code is not None:
                    log("greeting code=%r" % code)
                if time.time() - t0 > 60:
                    log("no greeting from server")
                    return 1
            log("handshake complete for game %d" % game_num)
            sock.send(json.dumps({"event": "game_start", "game": game_num}).encode() + b"\n")
            sock.flush()
            last_send = 0.0
            outbuf = b""
            continue
        while True:
            code = pipe.recv()
            if code is None:
                log("pipe read failed err=%d" % ctypes.get_last_error())
                # game ended: same recovery as above
                log("game %d ended (pipe read), waiting for next..." % game_num)
                try:
                    sock.send(json.dumps({"event": "game_end", "game": game_num}).encode() + b"\n")
                    sock.flush()
                except Exception:
                    pass
                time.sleep(2)
                gd, pipe, err = open_game()
                while gd is None:
                    time.sleep(1.0)
                    gd, pipe, err = open_game()
                log("attached to new game instance")
                game_num += 1
                t0 = time.time()
                while True:
                    code = pipe.recv()
                    if code == 2:
                        break
                    if code is not None:
                        log("greeting code=%r" % code)
                    if time.time() - t0 > 60:
                        log("no greeting from server")
                        return 1
                log("handshake complete for game %d" % game_num)
                try:
                    sock.send(json.dumps({"event": "game_start", "game": game_num}).encode() + b"\n")
                    sock.flush()
                except Exception:
                    pass
                last_send = 0.0
                outbuf = b""
                break
            if code == 2:
                break
            log("unexpected code=%r" % code)

        now = time.time()
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    log("host closed the connection")
                    return 0
                pending += chunk
        except BlockingIOError:
            pass
        except OSError:
            pass

        cmds = []
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                cmds.append(json.loads(line.decode("ascii", "replace")))
            except Exception as exc:
                log("bad command %r: %s" % (line[:80], exc))
        if cmds:
            n = issue(gd, cmds)
            log("applied %d command(s): %s" % (n, cmds))
        # camera easing runs on every frame, independent of host commands
        try:
            camera_tick(gd)
        except Exception as exc:
            log("camera tick failed: %s: %s" % (type(exc).__name__, exc))

        if now - last_send >= interval:
            state = read_state(gd)
            payload = (json.dumps(state, separators=(",", ":")) + "\n").encode("ascii")
            outbuf += payload
            last_send = now
            # The socket is non-blocking: keep unsent bytes and retry next tick.
            # If the host stops reading for a while we drop the oldest states,
            # they are snapshots and only the newest one matters.
            while len(outbuf) > 4 << 20:
                cut = outbuf.find(b"\n")
                if cut < 0:
                    break
                outbuf = outbuf[cut + 1:]
        if outbuf:
            try:
                sent = sock.send(outbuf)
                outbuf = outbuf[sent:]
            except BlockingIOError:
                pass
            except OSError as exc:
                if getattr(exc, "errno", None) in (errno.EAGAIN, errno.EWOULDBLOCK, 10035):
                    pass
                else:
                    log("tcp send failed: %s" % exc)
                    return 1
        time.sleep(0.005)


if __name__ == "__main__":
    sys.exit(main())
