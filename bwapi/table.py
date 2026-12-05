import ctypes, sys
from ctypes import wintypes as wt
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenFileMappingA.restype = wt.HANDLE
k32.OpenFileMappingA.argtypes = [wt.DWORD, wt.BOOL, wt.LPCSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]


class GI(ctypes.Structure):
    _fields_ = [("pid", ctypes.c_uint), ("connected", ctypes.c_bool),
                ("alive", ctypes.c_uint)]


class GT(ctypes.Structure):
    _fields_ = [("rows", GI * 8)]


print("sizeof GameInstance", ctypes.sizeof(GI), "GameTable", ctypes.sizeof(GT))
h = k32.OpenFileMappingA(0x04, False, b"Local\\bwapi_shared_memory_game_list")
print("handle", h, "err", ctypes.get_last_error())
addr = k32.MapViewOfFile(h, 0x04, 0, 0, ctypes.sizeof(GT))
t = ctypes.cast(addr, ctypes.POINTER(GT)).contents
for i, r in enumerate(t.rows):
    print("%d pid=%d connected=%s alive=%d" % (i, r.pid, r.connected, r.alive))
