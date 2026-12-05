#!/usr/bin/env python3
"""llm_probe.py - latency of the local pi backend, no game needed.

Takes a real prompt from the last agent run's jsonl so the payload size matches
what the decision loop actually sends.

    python3 llm_probe.py [--n 5] [--llm-model magpie/group/bin]
"""
import argparse
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")


def latest_prompt():
    """Newest real prompt from logs/agent-*.jsonl (falls back to a synthetic one)."""
    names = sorted(f for f in os.listdir(LOG_DIR) if f.startswith("agent-") and f.endswith(".jsonl"))
    for name in reversed(names):
        with open(os.path.join(LOG_DIR, name)) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("prompt"):
                    return name, rec["prompt"]
    return None, ("My minerals=50 supply=8/18 drones=4 larvas=3. Reply with a JSON array "
                  "of commands, e.g. [{\"cmd\":\"noop\"}]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--llm", default="cli", choices=["cli", "ssh", "auto"])
    ap.add_argument("--ssh-host", default="liuzhuo@10.0.0.11")
    ap.add_argument("--llm-model", default="magpie/group/bin")
    ap.add_argument("--llm-timeout", type=float, default=25.0)
    args = ap.parse_args()

    src, prompt = latest_prompt()
    print("[probe] prompt from %s (%d chars)" % (src, len(prompt)))

    class A(object):
        pass
    A.llm = args.llm
    A.llm_model = args.llm_model
    A.llm_timeout = args.llm_timeout
    A.ssh_host = args.ssh_host if args.llm == "ssh" else ""

    t0 = time.time()
    llm = agent.detect_llm(A())
    if llm is None:
        print("[probe] FAILED: no local backend")
        return 1
    print("[probe] backend=%s handshake=%.1fs" % (llm.name, time.time() - t0))

    secs = []
    for i in range(args.n):
        out, sec, err = llm.ask(prompt)
        secs.append(sec)
        head = (out or "").strip().replace("\n", " ")[:120]
        print("[probe] call %d: %.2fs ok=%s %s" % (i + 1, sec, err is None, err or head))

    print("[probe] n=%d min=%.2f med=%.2f max=%.2f mean=%.2f" % (
        len(secs), min(secs), statistics.median(secs), max(secs),
        sum(secs) / len(secs)))
    print("[probe] first(cold)=%.2f rest-med=%.2f" % (
        secs[0], statistics.median(secs[1:]) if len(secs) > 1 else 0.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
