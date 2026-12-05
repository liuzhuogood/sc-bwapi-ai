"""Inject a DLL into a running Windows process (XP-safe, ctypes only).

    python inject.py <pid> <full-path-to-dll>

Uses the classic CreateRemoteThread + LoadLibraryA technique.  Works with
32-bit Python into a 32-bit process, which is all we need for StarCraft.
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.VirtualAllocEx.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD, wt.DWORD]
k32.VirtualAllocEx.restype = wt.LPVOID
k32.WriteProcessMemory.argtypes = [wt.HANDLE, wt.LPVOID, wt.LPCVOID,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.restype = wt.BOOL
k32.GetModuleHandleA.argtypes = [wt.LPCSTR]
k32.GetModuleHandleA.restype = wt.HMODULE
k32.GetProcAddress.argtypes = [wt.HMODULE, wt.LPCSTR]
k32.GetProcAddress.restype = wt.LPVOID
k32.CreateRemoteThread.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.LPVOID,
                                   wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD)]
k32.CreateRemoteThread.restype = wt.HANDLE
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.VirtualFreeEx.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD]
advapi = ctypes.WinDLL("advapi32", use_last_error=True)


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wt.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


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


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    pid = int(sys.argv[1])
    dll = sys.argv[2]
    enable_debug_privilege()

    h = k32.OpenProcess(0x1F0FFF, False, pid)
    if not h:
        print("OpenProcess failed: %d" % ctypes.get_last_error())
        return 1

    buf = dll.encode("ascii") + b"\x00"
    mem = k32.VirtualAllocEx(h, None, len(buf), 0x3000, 0x04)
    if not mem:
        print("VirtualAllocEx failed: %d" % ctypes.get_last_error())
        return 1
    written = ctypes.c_size_t(0)
    if not k32.WriteProcessMemory(h, mem, buf, len(buf), ctypes.byref(written)):
        print("WriteProcessMemory failed: %d" % ctypes.get_last_error())
        return 1

    k32.GetModuleHandleA.restype = ctypes.c_void_p
    mod = ctypes.c_void_p(k32.GetModuleHandleA(b"kernel32.dll"))
    k32.GetProcAddress.restype = ctypes.c_void_p
    addr = ctypes.c_void_p(k32.GetProcAddress(mod, b"LoadLibraryA"))
    print("LoadLibraryA @ 0x%08x, dll buffer @ 0x%08x" % (addr.value, mem))

    tid = wt.DWORD(0)
    th = k32.CreateRemoteThread(h, None, 0, addr, mem, 0, ctypes.byref(tid))
    if not th:
        print("CreateRemoteThread failed: %d" % ctypes.get_last_error())
        return 1
    k32.WaitForSingleObject(th, 15000)
    time.sleep(0.3)
    k32.VirtualFreeEx(h, mem, 0, 0x8000)
    print("injected into pid %d" % pid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
