"""Launch StarCraft suspended, inject BWAPI.dll, then resume it.

    python launch_sc.py <exe> <dll> [workdir]

Early injection is what the BWAPI injector plugin does: DllMain must run
before the game initialises, otherwise BWAPI never attaches and no
'Local\\bwapi_shared_memory_game_list' mapping appears.
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPSTR), ("lpDesktop", wt.LPSTR),
                ("lpTitle", wt.LPSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD),
                ("dwFillAttribute", wt.DWORD), ("dwFlags", wt.DWORD),
                ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE),
                ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


k32.CreateProcessA.argtypes = [wt.LPCSTR, wt.LPSTR, wt.LPVOID, wt.LPVOID, wt.BOOL,
                               wt.DWORD, wt.LPVOID, wt.LPCSTR,
                               ctypes.POINTER(STARTUPINFO),
                               ctypes.POINTER(PROCESS_INFORMATION)]
k32.CreateProcessA.restype = wt.BOOL
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.LPCVOID,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.GetModuleHandleA.restype = ctypes.c_void_p
k32.GetProcAddress.restype = ctypes.c_void_p
k32.CreateRemoteThread.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                                   ctypes.POINTER(wt.DWORD)]
k32.CreateRemoteThread.restype = wt.HANDLE

CREATE_SUSPENDED = 0x00000004


def inject(hproc, dll):
    buf = dll.encode("ascii") + b"\x00"
    mem = k32.VirtualAllocEx(hproc, None, len(buf), 0x3000, 0x04)
    written = ctypes.c_size_t(0)
    k32.WriteProcessMemory(hproc, ctypes.c_void_p(mem), buf, len(buf),
                           ctypes.byref(written))
    mod = k32.GetModuleHandleA(b"kernel32.dll")
    addr = k32.GetProcAddress(ctypes.c_void_p(mod), b"LoadLibraryA")
    tid = wt.DWORD(0)
    th = k32.CreateRemoteThread(hproc, None, 0, ctypes.c_void_p(addr),
                                ctypes.c_void_p(mem), 0, ctypes.byref(tid))
    if not th:
        raise OSError("CreateRemoteThread failed: %d" % ctypes.get_last_error())
    k32.WaitForSingleObject(th, 15000)
    return True


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    exe, dll = sys.argv[1], sys.argv[2]
    workdir = sys.argv[3] if len(sys.argv) > 3 else None

    si = STARTUPINFO()
    si.cb = ctypes.sizeof(si)
    pi = PROCESS_INFORMATION()
    ok = k32.CreateProcessA(exe.encode("ascii"), None, None, None, False,
                            CREATE_SUSPENDED, None,
                            workdir.encode("ascii") if workdir else None,
                            ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        print("CreateProcessA failed: %d" % ctypes.get_last_error())
        return 1
    print("created pid %d suspended" % pi.dwProcessId)
    inject(pi.hProcess, dll)
    print("injected %s" % dll)
    k32.ResumeThread(pi.hThread)
    time.sleep(1.0)
    print("resumed pid %d" % pi.dwProcessId)
    return 0


if __name__ == "__main__":
    sys.exit(main())
