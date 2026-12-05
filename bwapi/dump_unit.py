import ctypes, sys
from ctypes import wintypes as wt
import game_data_layout as L
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenFileMappingA.restype = wt.HANDLE
k32.MapViewOfFile.restype = ctypes.c_void_p
pid = int(sys.argv[1])
h = k32.OpenFileMappingA(0x04, False, ("Local\\bwapi_shared_memory_%d" % pid).encode())
a = k32.MapViewOfFile(h, 0x04, 0, 0, 0)
base = ctypes.cast(a, ctypes.c_void_p).value
for idx in (4, 5, 21):
    raw = ctypes.string_at(base + L.GameData.units.offset + idx * ctypes.sizeof(L.UnitData), 64)
    print(idx, " ".join("%d" % v for v in ctypes.cast(raw, ctypes.POINTER(ctypes.c_int * 16)).contents))
d = ctypes.cast(a, ctypes.POINTER(L.GameData)).contents
print("isInGame", d.isInGame, "frame", d.frameCount, "self", d.self, "units", d.initialUnitCount)
