import io, os, sys

def set_section(path, sec, kv):
    with io.open(path, "rb") as f:
        text = f.read().decode("latin-1")
    lines = text.split("\n")
    out, cur, done = [], None, False
    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            cur = s[1:-1].strip().lower()
        if cur == sec and "=" in ln and not s.startswith(";"):
            k = ln.split("=", 1)[0].strip().lower()
            if k in kv:
                ln = "%s = %s" % (k, kv[k])
                del kv[k]
                done = True
        out.append(ln)
    if not done and kv:
        raise SystemExit("keys not found in [%s]: %s" % (sec, kv))
    with io.open(path, "wb") as f:
        f.write("\n".join(out).encode("latin-1"))

mode = sys.argv[1]
ini = r"C:\StarCraft\bwapi-data\bwapi.ini"
set_section(ini, "ai", {"ai": "bwapi-data/AI/dummy.dll"})
set_section(ini, "auto_menu", {
    "auto_menu": "LAN",
    "lan_mode": "Local Area Network (UDP)",
    "game": "BWAPI",
    "map": ("maps/BroodWar/AIIDE/(2)Benzene.scx" if mode == "host" else ""),
    "game_type": "ONE_ON_ONE",
    "race": "Zerg",
    "wait_for_min_players": "2",
    "wait_for_max_players": "2",
    "wait_for_time": "5000",
    "save_replay": "",
})
set_section(ini, "config", {"shared_memory": "ON"})
print("ok", mode)
