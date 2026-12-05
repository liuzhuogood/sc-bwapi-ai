#!/usr/bin/env python3
"""Run a command inside the XP guest and print its output.

Usage: gexec.py "dir C:\\"
Runs as Administrator via vmrun; stdout+stderr go to C:\\gout.txt and
are copied back. A leading `cd /d C:\\ & ` is added because the guest
process starts in a directory whose path trips cmd's MAX_PATH check.
"""
import os
import subprocess
import sys
import time

VMRUN = "/Applications/VMware Fusion.app/Contents/Public/vmrun"
VMX = os.path.expanduser("~/sc-vm/SC-XP-1.vmx")
A = ["-gu", "Administrator", "-gp", "1"]
GUEST_OUT = "C:\\gout.txt"
LOCAL_OUT = "/tmp/gout.txt"


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = " ".join(sys.argv[1:])
    full = "cd /d C:\\ & %s > %s 2>&1" % (cmd, GUEST_OUT)
    subprocess.run([VMRUN] + A + ["deleteFileInGuest", VMX, GUEST_OUT],
                   capture_output=True)
    subprocess.run([VMRUN] + A + ["runProgramInGuest", VMX,
                    "C:\\WINDOWS\\system32\\cmd.exe", "/c " + full],
                   capture_output=True)
    for _ in range(10):
        if os.path.exists(LOCAL_OUT):
            os.unlink(LOCAL_OUT)
        c = subprocess.run([VMRUN] + A + ["copyFileFromGuestToHost", VMX,
                            GUEST_OUT, LOCAL_OUT], capture_output=True)
        if c.returncode == 0:
            print(open(LOCAL_OUT, errors="replace").read())
            return 0
        time.sleep(0.5)
    print("could not fetch output", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
