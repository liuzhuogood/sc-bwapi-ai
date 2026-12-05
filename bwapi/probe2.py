import ctypes, sys, time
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


pid = int(sys.argv[1])
h = k32.OpenFileMappingA(0x04, False, ("Local\\bwapi_shared_memory_%d" % pid).encode())
print("map handle", h, "err", ctypes.get_last_error())
addr = k32.MapViewOfFile(h, 0x04, 0, 0, 0)
print("view", addr, "our sizeof(GameData)", ctypes.sizeof(L.GameData))
mbi = MEMORY_BASIC_INFORMATION()
k32.VirtualQuery(ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
print("section size", mbi.RegionSize, "delta", mbi.RegionSize - ctypes.sizeof(L.GameData))
d = ctypes.cast(addr, ctypes.POINTER(L.GameData)).contents
for i in range(4):
    print("t%d rev=%d inGame=%s frame=%d map='%s' w=%d h=%d players=%d units=%d" % (
        i, d.revision, d.isInGame, d.frameCount,
        d.mapName.decode("ascii", "replace").strip("\x00"),
        d.mapWidth, d.mapHeight, d.playerCount, d.initialUnitCount))
    time.sleep(1.0)
