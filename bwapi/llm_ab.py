#!/usr/bin/env python3
"""llm_ab.py - where does the time actually go, measured on one prompt.

Variants, interleaved round-robin so gateway drift hits all of them equally:
  cli        = pi CLI subprocess per call (what agent.py --llm cli does)
  http       = agent.KeepAliveHttp, one reused socket (agent.py --llm http)
  http-fresh = urllib, a new socket per call (what the old --llm http did)
  pi-ok      = pi CLI with a trivial '回复OK' (isolates node startup vs model time)

    python3 llm_ab.py --n 6
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent  # noqa: E402


def latest_prompt():
    names = sorted(f for f in os.listdir(agent.LOG_DIR)
                   if f.startswith("agent-") and f.endswith(".jsonl"))
    for name in reversed(names):
        for line in open(os.path.join(agent.LOG_DIR, name)):
            rec = json.loads(line)
            if rec.get("prompt"):
                return name, rec["prompt"]
    raise SystemExit("no real prompt found in logs")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--model", default="magpie/group/bin")
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args()

    src, prompt = latest_prompt()
    base, key = agent.pi_gateway()
    gmodel = agent.gateway_model(args.model)
    print("[ab] prompt=%s (%d chars) gateway=%s model=%s" % (src, len(prompt), base, gmodel))

    pi_argv = ["pi", "-p", "-nt", "--no-session", "--model", args.model,
               "--system-prompt", agent.SYSTEM_PROMPT]
    keep = agent.KeepAliveHttp(base, key, gmodel)

    def fresh(p):
        body = json.dumps({"model": gmodel, "temperature": 0.2, "messages": [
            {"role": "system", "content": agent.SYSTEM_PROMPT},
            {"role": "user", "content": p}]}).encode()
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions", body,
                                     {"Content-Type": "application/json",
                                      "Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=args.timeout) as r:
            return json.loads(r.read().decode())["choices"][0]["message"]["content"]

    variants = [
        ("cli", lambda p: subprocess.run(pi_argv, input=p, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, timeout=args.timeout,
                                          text=True).stdout),
        ("http", lambda p: keep(p, args.timeout)),
        ("http-fresh", fresh),
    ]
    res = dict((v[0], []) for v in variants)
    errs = dict((v[0], 0) for v in variants)
    for i in range(args.n):
        for name, fn in variants:
            t = time.time()
            try:
                out = fn(prompt)
                sec = time.time() - t
                res[name].append(sec)
                print("[ab] %-10s %d: %5.2fs cmds=%s" % (name, i + 1, sec,
                      len(agent.parse_json_commands(out))))
            except Exception as exc:
                sec = time.time() - t
                errs[name] += 1
                print("[ab] %-10s %d: %5.2fs FAIL %s: %s" % (name, i + 1, sec,
                      type(exc).__name__, str(exc)[:160]))
    print("[ab] http socket reconnects=%d calls=%d" % (keep.stats["reconnects"],
                                                       keep.stats["calls"]))
    ref = statistics.median(res["http"]) if res["http"] else None
    for name, _ in variants:
        s = res[name]
        if not s:
            print("[ab] %-10s all failed" % name)
            continue
        med = statistics.median(s)
        delta = "%+.2fs" % (med - ref) if ref and name != "http" else "  baseline"
        print("[ab] %-10s n=%d err=%d min=%.2f med=%.2f max=%.2f  (med vs http %s)" % (
            name, len(s), errs[name], min(s), med, max(s), delta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
