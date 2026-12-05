"""Inject BWAPI.dll into the running StarCraft.exe process.

    python inject_sc.py <dll-path> [exe-name]

Finds the process by name with CreateToolhelp32Snapshot so the pid never
has to be hard-coded.
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG),
                ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_char * 260)]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wt.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


advapi = ctypes.WinDLL("advapi32", use_last_error=True)


def enable_debug_privilege():
    tok = wt.HANDLE()
    advapi.OpenProcessToken(k32.GetCurrentProcess(), 0x28, ctypes.byref(tok))
    luid = LUID()
    advapi.LookupPrivilegeValueA(None, b"SeDebugPrivilege", ctypes.byref(luid))
    tp = TOKEN_PRIVILEGES()
    tp.PrivilegeCount = 1
    tp.Privileges[0].Luid = luid
    tp.Privileges[0].Attributes = 0x2
    advapi.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)


k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.Process32First.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k32.Process32Next.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                               wt.DWORD, wt.DWORD]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.LPCVOID,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.GetModuleHandleA.restype = ctypes.c_void_p
k32.GetProcAddress.restype = ctypes.c_void_p
k32.CreateRemoteThread.restype = wt.HANDLE
k32.CreateRemoteThread.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                                   ctypes.POINTER(wt.DWORD)]


def find_pid(name):
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    e = PROCESSENTRY32()
    e.dwSize = ctypes.sizeof(e)
    ok = k32.Process32First(snap, ctypes.byref(e))
    while ok:
        if e.szExeFile.decode("latin-1").lower() == name.lower():
            return e.th32ProcessID
        ok = k32.Process32Next(snap, ctypes.byref(e))
    return 0


def inject(pid, dll):
    h = k32.OpenProcess(0x1F0FFF, False, pid)
    if not h:
        raise OSError("OpenProcess %d: %d" % (pid, ctypes.get_last_error()))
    buf = dll.encode("ascii") + b"\x00"
    mem = k32.VirtualAllocEx(h, None, len(buf), 0x3000, 0x04)
    written = ctypes.c_size_t(0)
    k32.WriteProcessMemory(h, ctypes.c_void_p(mem), buf, len(buf),
                           ctypes.byref(written))
    mod = k32.GetModuleHandleA(b"kernel32.dll")
    addr = k32.GetProcAddress(ctypes.c_void_p(mod), b"LoadLibraryA")
    tid = wt.DWORD(0)
    th = k32.CreateRemoteThread(h, None, 0, ctypes.c_void_p(addr),
                                ctypes.c_void_p(mem), 0, ctypes.byref(tid))
    if not th:
        raise OSError("CreateRemoteThread: %d" % ctypes.get_last_error())
    k32.WaitForSingleObject(th, 15000)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    dll = sys.argv[1]
    name = sys.argv[2] if len(sys.argv) > 2 else "StarCraft.exe"
    enable_debug_privilege()
    pid = find_pid(name)
    if not pid:
        print("%s not running" % name)
        return 1
    inject(pid, dll)
    time.sleep(0.5)
    print("injected %s into pid %d" % (dll, pid))
    return 0


if __name__ == "__main__":
    sys.exit(main())
