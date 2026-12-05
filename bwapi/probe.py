import ctypes, sys
from ctypes import wintypes as wt
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileMappingA.restype = wt.HANDLE
k32.CreateFileMappingA.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCSTR]
k32.OpenFileMappingA.restype = wt.HANDLE
k32.OpenFileMappingA.argtypes = [wt.DWORD, wt.BOOL, wt.LPCSTR]

pids = [int(x) for x in sys.argv[1:]] or []
for name in ["Local\\bwapi_shared_memory_game_list"]:
    h = k32.CreateFileMappingA(None, None, 0x04, 0, 4096, name.encode())
    print("create %s -> %r err=%d (183=already exists)" % (name, h, ctypes.get_last_error()))
    if h:
        k32.CloseHandle(h)
    h2 = k32.OpenFileMappingA(0x04, False, name.encode())
    print("open   %s -> %r err=%d" % (name, h2, ctypes.get_last_error()))
    if h2:
        k32.CloseHandle(h2)
for pid in pids:
    name = "Local\\bwapi_shared_memory_%d" % pid
    h2 = k32.OpenFileMappingA(0x04, False, name.encode())
    print("open %s -> %r err=%d" % (name, h2, ctypes.get_last_error()))
    h = k32.CreateFileMappingA(None, None, 0x04, 0, 33019056, name.encode())
    print("  create -> %r err=%d" % (h, ctypes.get_last_error()))
