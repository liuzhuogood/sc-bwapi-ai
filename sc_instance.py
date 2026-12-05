"""Shared per-instance settings for the two StarCraft XP VMs.

instance 1 = SC-XP-1 : 172.16.196.128, VNC 15900, agent port 2019
instance 2 = SC-XP-2 : 172.16.196.129, VNC 15901, agent port 2020
"""

import os

INSTANCES = {
    1: {"vm": "SC-XP-1", "ip": "172.16.196.128",
        "vnc_port": 15900, "agent_port": 2019},
    2: {"vm": "SC-XP-2", "ip": "172.16.196.129",
        "vnc_port": 15901, "agent_port": 2020},
}
VM_DIR = os.path.expanduser("~/sc-vm")


def conf(inst):
    return INSTANCES[int(inst)]


def from_port(agent_port):
    for inst, c in INSTANCES.items():
        if c["agent_port"] == int(agent_port):
            return inst, c
    raise SystemExit("unknown agent port %r" % (agent_port,))


def vmx(inst):
    return os.path.join(VM_DIR, conf(inst)["vm"] + ".vmx")


def vnc_port(inst):
    return conf(inst)["vnc_port"]


def agent_port(inst):
    return conf(inst)["agent_port"]


def ip(inst):
    return conf(inst)["ip"]
