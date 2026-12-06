"""bwapi.ini editor for the XP guest: solo / host / join.

Why a second editor: edit_ini.py only rewrites the *first* occurrence of a key,
and the guest ini already carries duplicate `game =` lines from earlier edits
(Windows takes the LAST one, so joining silently looked for BWAPISOLO).  This
one rewrites the first occurrence, comments out later duplicates, and can
configure a single-player game (auto_menu = SINGLE_PLAYER).

    C:\\Python34\\python.exe C:\\sc-ai\\edit_ini2.py solo|host|join
"""
import io
import sys

INI = r"C:\StarCraft\bwapi-data\bwapi.ini"
MAP = "maps/BroodWar/AIIDE/(2)Benzene.scx"
MAP_1V2 = "maps/BroodWar/AIIDE/(3)Aztec.scx"


def set_section(lines, sec, kv):
    """Set keys in [sec], surviving the damage earlier edit_ini.py left behind.

    i2's ini had `;game_type = ...` commented out and its key slot taken by a
    second `game = BWAPISOLO`, so a plain "rewrite the first active match" pass
    either missed the key or duplicated it (breaking the join).  Rules here:
      * match `key = ...` and `;key = ...` alike,
      * the first match becomes the live value (uncommented),
      * every later match is commented out, whatever its value,
      * keys that exist nowhere are appended to the section.
    """
    cur = None
    idx = {}
    out = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            cur = s[1:-1].strip().lower()
        if cur == sec:
            body = s[1:] if s.startswith(";") else s
            if "=" in body:
                k = body.split("=", 1)[0].strip().lower()
                if k in kv:
                    idx.setdefault(k, []).append(len(out))
        out.append(ln)
    missing = [k for k in kv if k not in idx]
    for k, positions in idx.items():
        first = positions[0]
        out[first] = "%s = %s" % (k, kv[k])
        for extra in positions[1:]:
            body = out[extra].lstrip()
            if not body.startswith(";"):
                out[extra] = ";" + body
    if missing:
        # insert right after the section header so BWAPI still parses them
        for i, ln in enumerate(out):
            if ln.strip().lower() == ("[%s]" % sec):
                add = ["%s = %s" % (k, kv[k]) for k in missing]
                out[i + 1:i + 1] = add
                missing = []
                break
    if missing:
        raise SystemExit("section [%s] not found: %s" % (sec, sorted(missing)))
    return out


def main():
    mode = sys.argv[1]
    with io.open(INI, "rb") as f:
        lines = f.read().decode("latin-1").split("\n")

    common = {
        "map": MAP if mode != "join" else "",
        "race": "Terran" if mode == "terran1v2" else "Zerg",
        "game_type": "ONE_ON_ONE",
        "wait_for_time": "5000",
        "save_replay": "",
    }
    if mode == "solo":
        auto = {"auto_menu": "SINGLE_PLAYER", "game": "BWAPI",
                "enemy_count": "1", "enemy_race": "Zerg"}
    elif mode == "1v2":
        auto = {"auto_menu": "SINGLE_PLAYER", "game": "BWAPI",
                "enemy_count": "2", "enemy_race": "Zerg"}
        common["map"] = MAP_1V2
    elif mode == "terran1v2":
        common["map"] = MAP  # use Benzene (same as solo) for testing
        auto = {"auto_menu": "SINGLE_PLAYER", "game": "BWAPI",
                "enemy_count": "2", "enemy_race": "Terran"}
        common["map"] = MAP_1V2
    elif mode == "host":
        auto = {"auto_menu": "LAN", "lan_mode": "Local Area Network (UDP)",
                "game": "BWAPI", "wait_for_min_players": "2",
                "wait_for_max_players": "2"}
    elif mode == "join":
        auto = {"auto_menu": "LAN", "lan_mode": "Local Area Network (UDP)",
                "game": "BWAPI", "wait_for_min_players": "2",
                "wait_for_max_players": "2"}
    else:
        raise SystemExit("mode must be solo|host|join|1v2|terran1v2")
    auto.update(common)

    lines = set_section(lines, "ai", {"ai": "bwapi-data/AI/dummy.dll"})
    lines = set_section(lines, "auto_menu", auto)
    lines = set_section(lines, "config", {"shared_memory": "ON"})

    with io.open(INI, "wb") as f:
        f.write("\n".join(lines).encode("latin-1"))
    print("ok", mode)


if __name__ == "__main__":
    main()
