#!/usr/bin/env python3
"""gw_probe.py - raw latency of the magpie gateway (no pi CLI in the path).

Reads the LAN key from ~/.pi/agent/models.json and passes it to curl through
`--config -` on stdin so the key never appears in argv, logs or stdout.

    python3 gw_probe.py [--n 5] [--model group/bin] [--text 回复OK]
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile

MODELS_JSON = os.path.expanduser("~/.pi/agent/models.json")
BASE = "http://10.0.0.11:3425/v1"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import agent  # only for parse_json_commands, so we can grade replies
except Exception:
    agent = None


def key():
    d = json.load(open(MODELS_JSON))
    return d["providers"]["magpie"]["apiKey"]


def curl_once(k, model, content, sys_prompt=None):
    """curl with the key in a 0600 --config file and the body in a @file: nothing
    sensitive ever lands in argv, and no JSON escaping games in the config."""
    msgs = []
    if sys_prompt:
        msgs.append({"role": "system", "content": sys_prompt})
    msgs.append({"role": "user", "content": content})
    body = json.dumps({"model": model, "messages": msgs, "temperature": 0.2})
    cfg = "".join([
        'silent\nshow-error\nmax-time 120\n',
        'write-out "\\n__T__ %{time_total} %{time_connect} %{time_starttransfer}"\n',
        'request "POST"\n',
        'url "%s/chat/completions"\n' % BASE,
        'header "Content-Type: application/json"\n',
        'header "Authorization: Bearer %s"\n' % k,
    ])
    fd, cfg_path = tempfile.mkstemp(prefix="gwcfg.", suffix=".txt")
    body_path = cfg_path + ".body"
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(cfg)
        with open(body_path, "w") as fh:
            fh.write(body)
        p = subprocess.run(["curl", "-4", "--config", cfg_path, "--data", "@" + body_path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    finally:
        for path in (cfg_path, body_path):
            try:
                os.unlink(path)
            except OSError:
                pass
    out = p.stdout or ""
    if "__T__" not in out:
        raise RuntimeError("curl rc=%d %s" % (p.returncode, (p.stderr or "")[-200:]))
    body_out, tail = out.rsplit("__T__", 1)
    total, connect, ttfb = [float(x) for x in tail.split()]
    try:
        text = json.loads(body_out)["choices"][0]["message"]["content"]
    except Exception:
        text = body_out.strip()[:80]
    return total, connect, ttfb, text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--model", default="group/bin")
    ap.add_argument("--text", default="回复OK")
    ap.add_argument("--prompt-file", default=None, help="use file contents as the user message")
    ap.add_argument("--sys-file", default=None, help="system prompt file")
    args = ap.parse_args()

    k = key()
    content = open(args.prompt_file).read() if args.prompt_file else args.text
    sysp = open(args.sys_file).read() if args.sys_file else None

    if args.model == "LIST":
        p = subprocess.run(["curl", "-4", "-sS", "--max-time", "30", "--config", "-"],
                           input='url "%s/models"\nheader "Authorization: Bearer %s"\n' % (BASE, k),
                           capture_output=True, text=True)
        try:
            ids = [m["id"] for m in json.loads(p.stdout)["data"]]
        except Exception:
            print("[gw] LIST failed: %s" % p.stdout[:300])
            return 1
        print("[gw] %d models" % len(ids))
        for i in ids:
            print("   ", i)
        return 0

    secs = []
    for i in range(args.n):
        try:
            total, connect, ttfb, text = curl_once(k, args.model, content, sysp)
        except Exception as exc:
            print("[gw] call %d FAILED %s" % (i + 1, exc))
            continue
        secs.append(total)
        n_cmd = "?"
        if agent is not None:
            try:
                n_cmd = len([c for c in agent.parse_json_commands(text) if c])
            except Exception:
                n_cmd = "parse-err"
        print("[gw] %s call %d: total=%.2fs connect=%.3fs ttfb=%.2fs cmds=%s %r" % (
            args.model, i + 1, total, connect, ttfb, n_cmd, text.strip()[:220]))
    if secs:
        print("[gw] %s n=%d min=%.2f med=%.2f max=%.2f" % (
            args.model, len(secs), min(secs), statistics.median(secs), max(secs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
