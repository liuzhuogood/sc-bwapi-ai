"""Verify the ctypes GameData layout against the live BWAPI shared memory.

Runs inside the XP guest (Python 3.4).  Prints:
  * section size vs sizeof(GameData) and the page-rounding explanation
  * prefix fields (revision/isDebug/forceCount/playerCount)
  * every offset of "Benzene" inside the section vs predicted mapName offset
  * map/mapWidth/mapHeight/isInGame/self
"""
import ctypes, struct, sys, time
from ctypes import wintypes as wt
import game_data_layout as L

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenFileMappingA.restype = wt.HANDLE
k32.OpenFileMappingA.argtypes = [wt.DWORD, wt.BOOL, wt.LPCSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def main():
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if not pid:
        # find pid from the game table
        h = k32.OpenFileMappingA(0x04, False, b"Local\\bwapi_shared_memory_game_list")
        class GI(ctypes.Structure):
            _fields_ = [("pid", ctypes.c_uint), ("connected", ctypes.c_bool), ("alive", ctypes.c_uint)]
        class GT(ctypes.Structure):
            _fields_ = [("rows", GI * 8)]
        t = ctypes.cast(k32.MapViewOfFile(h, 0x04, 0, 0, ctypes.sizeof(GT)), ctypes.POINTER(GT)).contents
        for i, r in enumerate(t.rows):
            print("table[%d] pid=%d connected=%s alive=%d" % (i, r.pid, r.connected, r.alive))
            if r.pid:
                pid = r.pid
    if not pid:
        print("no bwapi game instance")
        return 1
    print("pid", pid)
    h = k32.OpenFileMappingA(0x04, False, ("Local\\bwapi_shared_memory_%d" % pid).encode())
    print("handle", h, "err", ctypes.get_last_error())
    addr = k32.MapViewOfFile(h, 0x04, 0, 0, 0)
    if not addr:
        print("map failed err", ctypes.get_last_error())
        return 1
    mbi = MEMORY_BASIC_INFORMATION()
    k32.VirtualQuery(ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
    size = ctypes.sizeof(L.GameData)
    print("section size %d  sizeof(GameData) %d  padding %d (must be 0..4095)" % (
        mbi.RegionSize, size, mbi.RegionSize - size))
    print("sizeof PlayerData %d  UnitData %d  RegionData %d" % (
        ctypes.sizeof(L.PlayerData), ctypes.sizeof(L.UnitData), ctypes.sizeof(L.RegionData)))

    d = ctypes.cast(addr, ctypes.POINTER(L.GameData)).contents
    print("prefix: revision=%d isDebug=%s instanceID=%d botAPM=%d/%d forceCount=%d playerCount=%d initialUnitCount=%d"
          % (d.revision, d.isDebug, d.instanceID, d.botAPM_noselects, d.botAPM_selects,
             d.forceCount, d.playerCount, d.initialUnitCount))
    print("offsets: players=%d units=%d frameCount=%d mapName=%d isInGame=%d self=%d commandCount=%d unitCommandCount=%d"
          % (L.GameData.players.offset, L.GameData.units.offset, L.GameData.frameCount.offset,
             L.GameData.mapName.offset, L.GameData.isInGame.offset, L.GameData.self.offset,
             L.GameData.commandCount.offset, L.GameData.unitCommandCount.offset))

    # scan the whole section for the map name bytes; predicted at mapName.offset
    name = d.mapName.decode("ascii", "replace").strip("\x00")
    print("mapName(read)=%r mapWidth=%d mapHeight=%d isInGame=%s self=%d selectedUnitCount=%d"
          % (name, d.mapWidth, d.mapHeight, d.isInGame, d.self, d.selectedUnitCount))

    if name:
        needle = name.encode("ascii")
        blob = ctypes.string_at(addr, size)
        hits = []
        i = blob.find(needle)
        while i >= 0 and len(hits) < 20:
            hits.append(i)
            i = blob.find(needle, i + 1)
        print("'%s' found at %r  predicted mapName=%d  match=%s"
              % (name, hits, L.GameData.mapName.offset,
                 L.GameData.mapName.offset in hits))
        if hits:
            o = hits[0]
            woff = L.GameData.mapWidth.offset - L.GameData.mapName.offset
            w = struct.unpack_from("<ii", blob, o + woff)
            print("  ints at hit%+d (mapWidth/mapHeight): %r  struct read: %d/%d  match=%s"
                  % (woff, w, d.mapWidth, d.mapHeight,
                     w == (d.mapWidth, d.mapHeight)))
    for i in range(min(12, max(0, d.playerCount))):
        p = d.players[i]
        nm = p.name.decode("ascii", "replace").strip("\x00")
        if nm:
            print("player[%d] name=%r race=%d force=%d minerals=%d gas=%d supply=%d/%d participating=%s"
                  % (i, nm, p.race, p.force, p.minerals, p.gas, p.supplyUsed[0],
                     p.supplyTotal[0], p.isParticipating))
    n = 0
    for i in range(10000):
        u = d.units[i]
        if u.exists:
            n += 1
            if n <= 8:
                print("unit[%d] id=%d player=%d type=%d pos=(%d,%d) hp=%d order=%d idle=%s"
                      % (i, u.id, u.player, u.type, u.positionX, u.positionY,
                         u.hitPoints, u.order, u.isIdle))
    print("existing units:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
