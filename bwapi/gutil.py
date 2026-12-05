"""Guest helper for the BWAPI work (Python 3.4 on XP).

  gutil.py ps                 list processes
  gutil.py kill <name>        terminate all processes whose exe name matches
  gutil.py read <path>        print a file
  gutil.py run <bat>          run a .bat synchronously, print its output
"""
import ctypes, os, subprocess, sys
from ctypes import wintypes as wt

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
TH32CS_SNAPPROCESS = 0x2
PROCESS_TERMINATE = 0x1
INVALID = ctypes.c_void_p(-1).value


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_char * 260)]


def processes():
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID:
        return []
    e = PROCESSENTRY32()
    e.dwSize = ctypes.sizeof(e)
    out = []
    if k32.Process32First(snap, ctypes.byref(e)):
        while True:
            out.append((e.th32ProcessID, e.szExeFile.decode("ascii", "replace")))
            if not k32.Process32Next(snap, ctypes.byref(e)):
                break
    k32.CloseHandle(snap)
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "ps":
        for pid, name in processes():
            print("%6d %s" % (pid, name))
        return 0
    if cmd == "kill":
        target = sys.argv[2].lower()
        if not target.endswith(".exe"):
            target += ".exe"
        n = 0
        for pid, name in processes():
            if name.lower() == target:
                h = k32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if h:
                    k32.TerminateProcess(h, 1)
                    k32.CloseHandle(h)
                    print("killed %d %s" % (pid, name))
                    n += 1
        print("matched", n)
        return 0
    if cmd == "read":
        with open(sys.argv[2], "rb") as f:
            sys.stdout.write(f.read().decode("ascii", "replace"))
        return 0
    if cmd == "run":
        out = subprocess.check_output([sys.argv[2]], shell=False,
                                      stderr=subprocess.STDOUT)
        print(out.decode("ascii", "replace"))
        return 0
    print("unknown command", cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main())
