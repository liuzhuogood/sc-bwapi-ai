#!/usr/bin/env python3
"""agent.py - LLM "brain" for the BWAPI XP bridge (runs on the host, 10.0.0.12).

The XP guest bridge connects to us over TCP 2019 and streams JSON state; we
answer on the same socket with a handful of UnitCommands every few seconds.

    python3 agent.py --seconds 180                 # LLM plays (auto, keep-alive HTTP)
    python3 agent.py --seconds 180 --llm rules     # no LLM, rule bot only
    python3 agent.py --seconds 180 --llm http      # magpie gateway over one socket
    python3 agent.py --seconds 180 --llm cli       # local pi CLI on this host
    python3 agent.py --seconds 180 --llm ssh --ssh-host liuzhuo@10.0.0.11  # old path

Everything runs on THIS host (10.0.0.12): no ssh. The brain prefers a direct
keep-alive connection to the magpie gateway the pi CLI itself uses (base URL and
key are read from ~/.pi/agent/models.json), because spawning a node process per
round costs ~0.8s of pure startup; the local pi CLI is the backup backend.

Design
  * one decision round every --interval seconds (default 4); state is sampled
    continuously and the newest snapshot is used, so LLM latency never blocks
    state reading
  * every round: compact prompt -> LLM -> strict whitelist validation ->
    at most 5 commands -> execute -> verify the effect on the next round
  * 3 consecutive LLM failures switch to rules mode; the log says [fallback]
  * every round is appended to logs/agent-<ts>.jsonl (prompt summary, raw LLM
    text, parsed commands, rejects, execution result)

Command whitelist (see --help): move, gather, return_cargo, train, build, noop.
Anything else is dropped with a reason.
"""

import argparse
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")
INPUT_PY = os.path.join(HERE, "..", "input.py")
INSTANCE = 1  # set from --instance in main(), forwarded to input.py

ENABLE_FLAG = 3
FLAG_COMPLETE_MAP, FLAG_USER_INPUT = 0, 1

# --- Brood War ids we care about (verified against UnitType.h + live game) ---
DRONE, LARVA, EGG = 41, 35, 36
OVERLORD, ZERGLING = 42, 37
HYDRALISK, MUTALISK = 38, 43
HATCHERY, LAIR, HIVE = 131, 132, 133
SPAWNING_POOL, EVOLUTION_CHAMBER, EXTRACTOR = 142, 139, 149
HYDRALISK_DEN, SPIRE = 135, 141
CREEP_COLONY, SUNKEN_COLONY = 143, 146   # BWAPI 4.1.1 UnitTypes (verified)
MINERAL_TYPES = (176, 177, 178)
GEYSER_TYPES = (188,)

# --- Terran unit / building ids (verified against BWAPI 4.1.1 UnitType.h) ---
SCV = 7
MARINE = 0
FIREBAT = 32
MEDIC = 34
VULTURE = 2
GOLIATH = 3
SIEGE_TANK_TANK = 5
SIEGE_TANK_SIEGE = 30
COMMAND_CENTER = 106
SUPPLY_DEPOT = 109
REFINERY = 110
BARRACKS = 111
FACTORY = 113
STARPORT = 114
MISSILE_TURRET = 124
BUNKER = 125
ENGINEERING_BAY = 122

# RACE: "zerg" (default) or "terran".  Set once at startup; all race-specific
# logic branches on this single variable.
RACE = "zerg"

TYPE_NAMES = {
    35: "Zerg_Larva", 36: "Zerg_Egg", 37: "Zerg_Zergling", 38: "Zerg_Hydralisk",
    41: "Zerg_Drone", 42: "Zerg_Overlord", 43: "Zerg_Mutalisk",
    131: "Zerg_Hatchery", 132: "Zerg_Lair", 133: "Zerg_Hive",
    135: "Zerg_Hydralisk_Den", 139: "Zerg_Evolution_Chamber",
    141: "Zerg_Spire", 142: "Zerg_Spawning_Pool", 149: "Zerg_Extractor",
    143: "Zerg_Creep_Colony", 146: "Zerg_Sunken_Colony",
    176: "Mineral_Field", 177: "Mineral_Field", 178: "Mineral_Field",
    188: "Vespene_Geyser",
    # Terran
    7: "Terran_SCV", 0: "Terran_Marine", 32: "Terran_Firebat",
    34: "Terran_Medic", 2: "Terran_Vulture", 3: "Terran_Goliath",
    5: "Terran_Siege_Tank_Tank", 30: "Terran_Siege_Tank_Siege",
    106: "Terran_Command_Center", 109: "Terran_Supply_Depot",
    110: "Terran_Refinery", 111: "Terran_Barracks",
    113: "Terran_Factory", 114: "Terran_Starport",
    124: "Terran_Missile_Turret", 125: "Terran_Bunker",
    122: "Terran_Engineering_Bay",
}
TRAINABLE = {DRONE: (50, 1), OVERLORD: (100, 2), ZERGLING: (50, 1),
             HYDRALISK: (75, 25), MUTALISK: (100, 100),
             SCV: (50, 1), MARINE: (50, 1), FIREBAT: (50, 2),
             MEDIC: (50, 1), VULTURE: (75, 2), GOLIATH: (200, 2)}
ZH_NAMES = {DRONE: "农民", ZERGLING: "狗", HYDRALISK: "刺蛇",
            MUTALISK: "飞龙", OVERLORD: "宿主", LARVA: "幼虫",
            SPAWNING_POOL: "狗池", EXTRACTOR: "气矿", HATCHERY: "基地",
            LAIR: "二级基地", HYDRALISK_DEN: "刺蛇塔", SPIRE: "飞龙塔",
            EVOLUTION_CHAMBER: "进化腔", CREEP_COLONY: "蠕变菌落",
             SUNKEN_COLONY: "地刺",
             # Terran
             SCV: "SCV", MARINE: "枪兵", FIREBAT: "火兵",
             MEDIC: "医疗兵", VULTURE: "蜘蛛雷", GOLIATH: "歌利亚",
             SIEGE_TANK_TANK: "坦克", SIEGE_TANK_SIEGE: "攻城坦克",
             COMMAND_CENTER: "指挥中心", SUPPLY_DEPOT: "补给站",
             REFINERY: "精炼厂", BARRACKS: "兵营",
             FACTORY: "工厂", STARPORT: "太空港",
             MISSILE_TURRET: "导弹塔", BUNKER: "地堡",
             ENGINEERING_BAY: "工程湾"}
BUILDABLE = {SPAWNING_POOL: 200, EXTRACTOR: 50, EVOLUTION_CHAMBER: 75,
             HYDRALISK_DEN: 100, SPIRE: 200,
             # Terran
             SUPPLY_DEPOT: 150, BARRACKS: 150, REFINERY: 100,
             FACTORY: 150, STARPORT: 150, MISSILE_TURRET: 125,
             BUNKER: 100, ENGINEERING_BAY: 75, COMMAND_CENTER: 400}
HIVES = (HATCHERY, LAIR, HIVE)

# race-derived convenience tuples (after all constants are defined)
if RACE == "terran":
    WORKER = SCV
    BASE_TYPES_SET = (COMMAND_CENTER,)
    GAS_BUILDING = REFINERY
    NON_COMBAT = (SCV,)
    ARMY_TYPES = (MARINE, FIREBAT, VULTURE, GOLIATH, MEDIC)
else:
    WORKER = DRONE
    BASE_TYPES_SET = HIVES
    GAS_BUILDING = EXTRACTOR
    NON_COMBAT = (DRONE, OVERLORD, LARVA, EGG)
    ARMY_TYPES = (ZERGLING, HYDRALISK, MUTALISK)

MINING_ORDERS = set(range(79, 90))  # Harvest1..ReturnMinerals
IDLE_ORDERS = {3}                   # PlayerGuard

# experience.md lessons are appended to SYSTEM_PROMPT at startup so the model
# starts every game knowing what went wrong last time.
def _load_experience_suffix():
    exp = os.path.join(HERE, "experience", "experience.md")
    if not os.path.exists(exp):
        return ""
    try:
        with open(exp, "r") as f:
            txt = f.read().strip()
        if not txt or txt.startswith("#"):
            lines = [l for l in txt.split("\n") if l.strip().startswith("- ")]
            if lines:
                return "\n\nPast lessons (from previous games):\n" + "\n".join(lines[:8])
    except Exception:
        pass
    return ""

SYSTEM_PROMPT = (
    "You control a Zerg base in StarCraft: Brood War. Reply with ONLY one "
    "JSON object, no prose, no markdown:\n"
    '{"idea":"<your actual reasoning, Chinese, at most 18 characters>",'
    '"cmds":[<at most 5 commands>]}\n'
    "The idea is your own decision in one short Chinese phrase (what you are "
    "doing and why now); it is shown on screen as the subtitle, so it must "
    "describe THIS decision, not a fixed template. Command shapes:\n"
    '{"cmd":"gather","index":<drone index>,"mineral":<mineral index>}\n'
    '{"cmd":"move","index":<unit index>,"x":<pixel 0-4095>,"y":<pixel 0-3583>}\n'
    '{"cmd":"return_cargo","index":<drone index>}\n'
    '{"cmd":"train","index":<larva index>,"type":41}\n'
    '{"cmd":"build","index":<drone index>,"type":142,"x":<tile>,"y":<tile>}\n'
    '{"cmd":"attack_move","index":<unit index>,"x":<pixel>,"y":<pixel>}\n'
    '{"cmd":"noop"}\n'
    "Ids: Drone=41 Overlord=42 Zergling=37 Spawning_Pool=142 Hydralisk=38 "
    "Mutalisk=43. build x/y are map tiles (32 px each). Never invent unit "
    "indices. Build order: 16 drones, Pool, Extractor, 4 gas, Zerglings; "
    "Hydralisk Den, 6 Hydralisks, Lair, Spire, 6 Mutalisks, expansion. "
    "You decide WHEN to attack (not a fixed threshold). Use attack_move "
    "to push enemy base, attack to focus-fire a specific enemy unit, "
    "move to kite or retreat. If enemy units are visible near your base, "
    "defend: pull drones, train defenders, attack the threat."
    + _load_experience_suffix())


def log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------
# state helpers
# --------------------------------------------------------------------------
def clean_name(s):
    return re.sub(r"[\x00-\x1f]", "", s or "")


def my_player(st):
    for p in st.get("players", []):
        if p["id"] == st["self"]:
            # fallback: compute supply from units if bridge reports 0
            if p.get("supplyTotal", 0) == 0:
                my = [u for u in st.get("units", []) if u["player"] == st["self"]]
                # buildings don't use supply; only units do
                unit_types = set()
                for ut in (MARINE, FIREBAT, MEDIC, VULTURE, GOLIATH,
                           SIEGE_TANK_TANK, SIEGE_TANK_SIEGE, SCV,
                           ZERGLING, HYDRALISK, DRONE, OVERLORD,
                           MUTALISK, SCV_MINERAL if False else 0):
                    if ut:
                        unit_types.add(ut)
                # simpler: count units that are not buildings
                if RACE == "terran":
                    depots = len([u for u in my if u["type"] == SUPPLY_DEPOT])
                    p["supplyTotal"] = depots * 8
                    # only SCVs and army units use supply, not buildings
                    p["supplyUsed"] = len([u for u in my
                                          if u["type"] not in
                                          (COMMAND_CENTER, SUPPLY_DEPOT, REFINERY,
                                           BARRACKS, FACTORY, STARPORT,
                                           MISSILE_TURRET, BUNKER,
                                           ENGINEERING_BAY)])
                else:
                    ol = len([u for u in my if u["type"] == OVERLORD])
                    p["supplyTotal"] = ol * 8
                    p["supplyUsed"] = len([u for u in my
                                           if u["type"] not in
                                           (HATCHERY, LAIR, HIVE,
                                            SPAWNING_POOL, HYDRALISK_DEN,
                                            SPIRE, EXTRACTOR,
                                            CREEP_COLONY, SUNKEN_COLONY,
                                            OVERLORD)])
            return p
    return {}


def my_units(st):
    return [u for u in st.get("units", []) if u["player"] == st["self"]]


def minerals(st):
    return [u for u in st.get("units", []) if u["type"] in MINERAL_TYPES]


def drones(st):
    """Workers: Drone for Zerg, SCV for Terran."""
    if RACE == "terran":
        return [u for u in my_units(st) if u["type"] == SCV]
    return [u for u in my_units(st) if u["type"] == DRONE]


def larvas(st):
    """Larvae for Zerg; empty for Terran (trains from Barracks instead)."""
    if RACE == "terran":
        return []
    return [u for u in my_units(st) if u["type"] == LARVA]


def hives(st):
    """Main bases: Hatchery/Lair/Hive for Zerg, Command Center for Terran."""
    if RACE == "terran":
        return [u for u in my_units(st) if u["type"] == COMMAND_CENTER]
    return [u for u in my_units(st) if u["type"] in HIVES]


def dist2(a, b):
    return (a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2


def nearest_mineral(unit, st):
    ms = minerals(st)
    if not ms:
        return None
    return min(ms, key=lambda m: dist2(unit, m))


def mining_count(st):
    return len([d for d in drones(st) if d["order"] in MINING_ORDERS])


def state_brief(st):
    p = my_player(st)
    return {
        "frame": st["frame"], "fps": st.get("fps"), "map": clean_name(st["map"]),
        "minerals": p.get("minerals"), "gas": p.get("gas"),
        "supply": "%s/%s" % (p.get("supplyUsed"), p.get("supplyTotal")),
        "units": len(my_units(st)), "drones": len(drones(st)),
        "larvas": len(larvas(st)), "mining": mining_count(st),
        "screen": [st.get("screenX"), st.get("screenY")],
        "minerals_patches": len(minerals(st)),
    }


def prompt_state(st, memory):
    p = my_player(st)
    lines = [
        "Map %s, frame %d. Resources: minerals=%d gas=%d supply=%d/%d." % (
            clean_name(st["map"]), st["frame"], p.get("minerals", 0),
            p.get("gas", 0), p.get("supplyUsed", 0), p.get("supplyTotal", 0)),
    ]
    own = sorted(my_units(st), key=lambda u: (u["type"], u["index"]))
    lines.append("My units (index type hp at x,y order):")
    for u in own:
        state = "mining" if u["order"] in MINING_ORDERS else (
            "idle" if u["order"] in IDLE_ORDERS else "busy")
        lines.append("  %d %s(%d) hp=%d (%d,%d) order=%d %s" % (
            u["index"], TYPE_NAMES.get(u["type"], "?"), u["type"], u["hp"],
            u["x"], u["y"], u["order"], state))
    ms = minerals(st)
    if ms and own:
        base = own[0]
        near = sorted(ms, key=lambda m: dist2(base, m))[:6]
        lines.append("Mineral fields: " + ", ".join(
            "%d@(%d,%d)" % (m["index"], m["x"], m["y"]) for m in near))
    if memory["recent"]:
        lines.append("Recent actions: " + " | ".join(memory["recent"][-6:]))
    eb = enemy_center(st)
    if eb:
        r = 1200
        lines.append(
            "ENEMY BASE is near (%d,%d). attack_move x,y MUST be inside "
            "x=%d..%d, y=%d..%d (a 1200 px box around it); never send the "
            "army back to your own base." % (
                eb[0], eb[1], max(0, eb[0] - r), min(st["mapWidth"] * 32, eb[0] + r),
                max(0, eb[1] - r), min(st["mapHeight"] * 32, eb[1] + r)))
    # visible enemy units (fog of war hides most of the map, but what we
    # CAN see is actionable: retreat drones, intercept, or dodge the attack)
    foes = [u for u in st.get("units", [])
            if u["player"] != st["self"]
            and u["type"] not in MINERAL_TYPES and u["type"] != 188]
    if foes:
        lines.append("ENEMY UNITS visible: " + ", ".join(
            "%s(%d) hp=%d (%d,%d)" % (
                TYPE_NAMES.get(u["type"], "?"), u["type"], u["hp"],
                u["x"], u["y"]) for u in foes[:8]))

    army = [u for u in own if u["type"] in ARMY_TYPES]
    if RACE == "terran":
        lines.append("Army: %d units (%d marines, %d firebats, %d vultures, %d goliaths)" % (
            len(army), len([u for u in army if u["type"] == MARINE]),
            len([u for u in army if u["type"] == FIREBAT]),
            len([u for u in army if u["type"] == VULTURE]),
            len([u for u in army if u["type"] == GOLIATH])))
    else:
        lines.append("Army: %d units (%d lings, %d hydras, %d mutas)" % (
            len(army), len([u for u in army if u["type"] == ZERGLING]),
            len([u for u in army if u["type"] == HYDRALISK]),
            len([u for u in army if u["type"] == MUTALISK])))
    lines.append("Decide: push enemy base (attack_move), harass enemy "
                 "minerals, or defend (pull drones + attack threat). "
                 "Use attack to focus-fire a specific enemy unit. "
                 "Reply with {\"idea\":\"...\",\"cmds\":[...]}; idea is your "
                 "one-phrase reason in Chinese (<=18 chars). "
                 "Add \"next\":<seconds> (5-120) to say when you want the next "
                 "round: if nothing urgent is happening (still mining, no "
                 "enemy visible), set next=20-30 to avoid useless re-decisions; "
                 "during combat or big changes set next=5.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------
def validate(raw, st):
    """Return (bridge_command, None) or (None, reason)."""
    if not isinstance(raw, dict):
        return None, "not an object"
    cmd = (raw.get("cmd") or raw.get("action") or "").lower()
    units = {u["index"]: u for u in my_units(st)}
    w = st.get("mapWidth", 128) * 32
    h = st.get("mapHeight", 112) * 32
    p = my_player(st)

    def num(key, default=None):
        v = raw.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return int(v)

    if cmd == "noop":
        return {"cmd": "noop"}, None
    idx = num("index")
    if idx is None:
        idx = num("unit")
    if idx is None:
        return None, "missing unit index"
    u = units.get(idx)
    if u is None:
        return None, "unit index %d is not mine" % idx

    if cmd == "move":
        x, y = num("x"), num("y")
        if x is None or y is None:
            return None, "move needs integer x,y"
        if not (0 <= x < w and 0 <= y < h):
            return None, "move target (%d,%d) outside map" % (x, y)
        return {"cmd": "move", "unit": idx, "x": x, "y": y}, None

    if cmd == "attack_move":
        x, y = num("x"), num("y")
        if x is None or y is None:
            return None, "attack_move needs integer x,y"
        if not (0 <= x < w and 0 <= y < h):
            return None, "attack_move target (%d,%d) outside map" % (x, y)
        if u["type"] in NON_COMBAT:
            return None, "attack_move: unit %d is not a combat unit" % idx
        return {"cmd": "attack_move", "unit": idx, "x": x, "y": y}, None

    if cmd == "attack":
        ti = num("target")
        if ti is None:
            return None, "attack needs a target unit index"
        target = [x for x in st.get("units", []) if x["index"] == ti]
        if not target:
            return None, "attack: target %d is not visible" % ti
        if target[0]["player"] == st["self"]:
            return None, "attack: target %d is my own unit" % ti
        if u["type"] in NON_COMBAT:
            return None, "attack: unit %d is not a combat unit" % idx
        return {"cmd": "attack", "unit": idx, "target": ti}, None

    if cmd == "gather":
        mi = num("mineral")
        if mi is None:
            mi = num("mineral_index")
        if mi is None:
            mi = num("target_index")
        if mi is None:
            mi = num("target")
        if mi is None:
            return None, "gather needs a mineral index"
        if u["type"] != WORKER:
            return None, "gather: unit %d is not a %s" % (
                idx, "SCV" if RACE == "terran" else "Drone")
        # reject gather for workers currently building (order 0=idle, 3=gather)
        if u.get("order", 0) not in (0, 3):
            return None, "gather: %d is busy (order %d), not mining" % (
                idx, u.get("order", 0))
        if mi not in [m["index"] for m in minerals(st)]:
            return None, "gather: %d is not a visible mineral field" % mi
        return {"cmd": "gather", "unit": idx, "target": mi}, None

    if cmd == "return_cargo":
        if u["type"] != WORKER:
            return None, "return_cargo: unit %d is not a %s" % (
                idx, "SCV" if RACE == "terran" else "Drone")
        return {"cmd": "return_cargo", "unit": idx}, None

    if cmd == "train":
        ut = num("type", raw.get("unit_type"))
        if ut is None:
            return None, "train needs a unit type id"
        if ut not in TRAINABLE:
            return None, "train: type %s not allowed" % ut
        if RACE == "terran":
            # Terran: train from Barracks/Factory building
            train_bld = BARRACKS if ut != SIEGE_TANK_TANK else FACTORY
            if u["type"] != train_bld:
                return None, "train: unit %d is not a %s" % (
                    idx, "Barracks" if ut != SIEGE_TANK_TANK else "Factory")
        else:
            if u["type"] != LARVA and u["type"] not in HIVES:
                return None, "train: unit %d is not a larva/hatchery" % idx
        if p.get("minerals", 0) < TRAINABLE[ut][0]:
            return None, "train: not enough minerals for %s" % TYPE_NAMES.get(ut)
        if p.get("supplyUsed", 0) + TRAINABLE[ut][1] > p.get("supplyTotal", 0):
            return None, "train: supply is full"
        if RACE != "terran" and ut == ZERGLING and not [x for x in my_units(st) if x["type"] == SPAWNING_POOL]:
            return None, "train: Zergling needs a Spawning Pool"
        return {"cmd": "train", "unit": idx, "extra": ut}, None

    if cmd == "build":
        bt = num("type", raw.get("building_type"))
        x, y = num("x"), num("y")
        if bt is None or x is None or y is None:
            return None, "build needs type,x,y"
        if bt not in BUILDABLE:
            return None, "build: type %s not allowed" % bt
        if u["type"] != WORKER:
            return None, "build: unit %d is not a %s" % (
                idx, "SCV" if RACE == "terran" else "Drone")
        tw, th = w // 32, h // 32
        if not (0 <= x < tw and 0 <= y < th):
            return None, "build tile (%d,%d) outside map" % (x, y)
        if p.get("minerals", 0) < BUILDABLE[bt]:
            return None, "build: not enough minerals for %s" % TYPE_NAMES.get(bt, bt)
        return {"cmd": "build", "unit": idx, "x": x, "y": y, "extra": bt}, None

    return None, "command %r not in whitelist" % (raw.get("cmd") or raw.get("action"))


def dedupe(cmds):
    """Drop repeated (cmd, unit) pairs; keep order."""
    seen, out = set(), []
    for c in cmds:
        key = (c["cmd"], c.get("unit"))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


# --------------------------------------------------------------------------
# combat telemetry: cross-frame identity by (type, x, y)
# --------------------------------------------------------------------------
class CombatTracker(object):
    """Track units between snapshots by geometry.

    UnitData.id is always 0 in BWAPI 4.1.1, so identity has to come from
    motion: every state snapshot (10 Hz) is matched against the previous one,
    same type, nearest first (global cheapest pairs).  A track that stays
    unseen for GONE_S is gone; for our own units that is a loss, for an enemy
    unit it is a kill when our army was close enough to see it, otherwise it
    just walked out of vision.  No HP guessing involved.
    """

    MATCH_PX = 140
    GONE_S = 6.0
    SIGHT_PX = 750

    def __init__(self):
        self.tracks = {"self": [], "enemy": []}
        self.kills = 0
        self.losses = 0
        self.killed_by_type = {}
        self.lost_by_type = {}
        self.timeline = []
        self.events = []
        self.last_frame = -1
        self.last_game_s = 0.0
        self.last_bucket = -1
        self._last_game_s = {}

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _army_units(st):
        if RACE == "terran":
            return [u for u in my_units(st) if u["type"] not in NON_COMBAT]
        return [u for u in my_units(st)
                if u["type"] not in (DRONE, OVERLORD, LARVA, EGG)
                and u["type"] < 130]

    def _near_army(self, st, x, y):
        for u in self._army_units(st):
            if (u["x"] - x) ** 2 + (u["y"] - y) ** 2 <= self.SIGHT_PX ** 2:
                return True
        return False

    def _kill(self, side, t, game_s, st):
        tt = TYPE_NAMES.get(t["type"], str(t["type"]))
        if side == "enemy":
            self.kills += 1
            self.killed_by_type[tt] = self.killed_by_type.get(tt, 0) + 1
            self.events.append({"t": round(game_s, 1), "event": "kill",
                                "type": tt})
        else:
            self.losses += 1
            self.lost_by_type[tt] = self.lost_by_type.get(tt, 0) + 1
            self.events.append({"t": round(game_s, 1), "event": "loss",
                                "type": tt})

    # -- per snapshot ----------------------------------------------------
    def update(self, st):
        frame = st.get("frame", 0)
        if frame == self.last_frame:
            return
        self.last_frame = frame
        fps = float(st.get("fps") or 24.0)
        game_s = frame / fps
        self.last_game_s = game_s
        me = st.get("self")
        # isEnemy/participating are unreliable for a human LAN slot, so an
        # enemy is "any unit that is not mine and not a resource" (the only
        # neutral units on the map are mineral fields and geysers)
        enemies = None
        now = time.time()

        for side in ("self", "enemy"):
            obs = []
            for u in st.get("units", []):
                if u["type"] in MINERAL_TYPES or u["type"] in GEYSER_TYPES:
                    continue
                if u["type"] in (LARVA, EGG):
                    continue
                if side == "self":
                    if u["player"] != me:
                        continue
                elif enemies is not None and u["player"] not in enemies:
                    continue
                obs.append(u)

            tracks = self.tracks[side]
            # a dropped snapshot can make a zergling jump 200 px between two
            # states; scale the gate with the real game-time gap
            gap = max(0.05, min(2.0, game_s - self._last_game_s.get(side, game_s)))
            self._last_game_s[side] = game_s
            gate = min(420.0, self.MATCH_PX + 260.0 * gap)
            pairs = []
            for ti, t in enumerate(tracks):
                for oi, o in enumerate(obs):
                    if o["type"] != t["type"]:
                        continue
                    d2 = (o["x"] - t["x"]) ** 2 + (o["y"] - t["y"]) ** 2
                    if d2 <= gate * gate:
                        pairs.append((d2, ti, oi))
            pairs.sort()
            used_t, used_o = set(), set()
            for d2, ti, oi in pairs:
                if ti in used_t or oi in used_o:
                    continue
                used_t.add(ti)
                used_o.add(oi)
                t, o = tracks[ti], obs[oi]
                t.update({"x": o["x"], "y": o["y"], "hp": o["hp"],
                          "seen": now, "seen_game": game_s, "visible": True})
            # unmatched tracks: vanished this snapshot?
            for ti, t in enumerate(tracks):
                if ti in used_t:
                    continue
                t["visible"] = False
                if game_s - t.get("seen_game", game_s) > self.GONE_S:
                    if side == "self":
                        # a drone that vanished next to a freshly placed
                        # building was morphed, not killed
                        morphed = any(
                            o["type"] >= 120
                            and (o["x"] - t["x"]) ** 2 + (o["y"] - t["y"]) ** 2
                            < 260 * 260
                            for o in obs)
                        if not morphed:
                            self._kill("self", t, game_s, st)
                    elif self._near_army(st, t["x"], t["y"]):
                        self._kill("enemy", t, game_s, st)
                    t["dead"] = True
            # unmatched observations: new units
            for oi, o in enumerate(obs):
                if oi in used_o:
                    continue
                tracks.append({"type": o["type"], "x": o["x"], "y": o["y"],
                               "hp": o["hp"], "seen": now, "seen_game": game_s,
                               "visible": True, "first": game_s,
                               "dead": False})
            self.tracks[side] = [t for t in tracks if not t.get("dead")]

        bucket = int(game_s // 30)
        if bucket != self.last_bucket:
            self.last_bucket = bucket
            self.timeline.append({
                "sec": bucket * 30, "kills": self.kills,
                "losses": self.losses,
                "alive_self": len(self.tracks["self"]),
                "alive_enemy": len(self.tracks["enemy"])})

    def report(self):
        return {
            "kills": self.kills, "losses": self.losses,
            "killed_by_type": self.killed_by_type,
            "lost_by_type": self.lost_by_type,
            "timeline_30s": self.timeline,
            "events": self.events[-200:],
            "alive_self": len(self.tracks["self"]),
            "alive_enemy": len(self.tracks["enemy"]),
        }


def tracker_loop(link, tracker, stop):
    seen = 0
    while not stop.is_set():
        st = link.poll()
        if st and st.get("inGame"):
            try:
                tracker.update(st)
                if len(tracker.timeline) > seen:
                    seen = len(tracker.timeline)
                    row = tracker.timeline[-1]
                    log("[combat] %3ds kills=%d losses=%d alive=%d/%d" % (
                        row["sec"], row["kills"], row["losses"],
                        row["alive_self"], row["alive_enemy"]))
            except Exception as exc:
                log("[combat] tracker error %s: %s" % (type(exc).__name__, exc))
        stop.wait(0.05)


# --------------------------------------------------------------------------
# strategy log (plain language, also burned into the video as subtitles)
# --------------------------------------------------------------------------
def describe_cmd(c):
    name = lambda t: ZH_NAMES.get(t, TYPE_NAMES.get(t, t))
    k = c.get("cmd")
    if k == "train":
        return "训练%s" % name(c.get("extra"))
    if k == "build":
        return "建造%s" % name(c.get("extra"))
    if k == "morph":
        return "升级%s" % name(c.get("extra"))
    if k == "gather":
        return "农民#%s采矿" % c.get("unit")
    if k == "return_cargo":
        return "农民#%s回矿" % c.get("unit")
    if k == "attack_move":
        return "部队#%s进攻(%d,%d)" % (c.get("unit"), c.get("x", 0),
                                      c.get("y", 0))
    if k == "move":
        return "单位#%s移动" % c.get("unit")
    return str(k)


def llm_intent(raw):
    """The model's own words when it answered in prose instead of JSON."""
    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("[") or txt.startswith("{"):
        return None
    txt = " ".join(txt.split())
    return txt[:80]


def summarize_todo(todo):
    """Compact Chinese summary of a command batch (readable in one subtitle)."""
    gather = 0
    trains, builds, moves = {}, [], []
    for c in todo:
        k = c.get("cmd")
        if k == "gather":
            gather += 1
        elif k == "train":
            trains[c.get("extra")] = trains.get(c.get("extra"), 0) + 1
        elif k in ("build", "build_near"):
            builds.append("造%s" % ZH_NAMES.get(c.get("extra"), c.get("extra")))
        elif k == "morph":
            builds.append("升%s" % ZH_NAMES.get(c.get("extra"), c.get("extra")))
        elif k == "attack_move":
            moves.append("进攻")
    bits = []
    if gather:
        bits.append("%d 个农民采矿" % gather)
    for bt, n in trains.items():
        bits.append("补%s×%d" % (ZH_NAMES.get(bt, bt), n))
    bits.extend(builds)
    if moves:
        bits.append("部队推向前线")
    return "、".join(bits[:3])


def strategy_line(t, st, memory, source, todo, llm_note=None):
    prev = memory.get("strategy_text")
    blocked = memory.get("blocked") or ""
    note = " ".join((llm_note or "").split())
    if note.startswith("{") or note.startswith("["):
        note = ""
    if note:
        idea = note[:24]
    else:
        idea = "推进「%s」" % memory.get("next_step", "-")
        if blocked:
            idea += "，但%s" % blocked
    acted = summarize_todo(todo) or "观望，等资源和幼虫"
    line = "[%.1fs] 阶段: %s | 想法: %s | 动作: %s" % (
        t, memory.get("stage", "运营"), idea, acted)
    if blocked and todo:
        line += " | 卡点: %s" % blocked
    if line == prev:
        return None
    memory["strategy_text"] = line
    return line


# --------------------------------------------------------------------------
# rules brain (bootstrap / fallback)
# --------------------------------------------------------------------------
def rules_commands(st, memory):
    p = my_player(st)
    cmds = []
    ms = minerals(st)
    # SCVs that are currently building must not get gather
    building_scvs = set()
    bt = memory.get("build_try")
    if bt and bt.get("drone") is not None:
        building_scvs.add(bt["drone"])
    if ms:
        for d in drones(st):
            if d["order"] in IDLE_ORDERS and d["index"] not in building_scvs:
                m = nearest_mineral(d, st)
                if m:
                    cmds.append({"cmd": "gather", "unit": d["index"], "target": m["index"]})
    if RACE == "terran":
        cc = [u for u in my_units(st) if u["type"] == COMMAND_CENTER
              and u.get("isCompleted", True)]
        supply_left = p.get("supplyTotal", 0) - p.get("supplyUsed", 0)
        # SCVs near buildings under construction must not be re-tasked
        for u in my_units(st):
            if u["type"] in (SUPPLY_DEPOT, BARRACKS, FACTORY, BUNKER,
                            ENGINEERING_BAY, MISSILE_TURRET,
                            COMMAND_CENTER):
                if not u.get("isCompleted", True):
                    for d in drones(st):
                        if ((d["x"] - u["x"]) ** 2 + (d["y"] - u["y"]) ** 2) < 150 * 150:
                            building_scvs.add(d["index"])
        if (cc and supply_left >= 1 and p.get("minerals", 0) >= 50
                and len(drones(st)) < 4):
            cmds.append({"cmd": "train", "unit": cc[0]["index"], "extra": SCV})
    else:
        ls = larvas(st)
        supply_left = p.get("supplyTotal", 0) - p.get("supplyUsed", 0)
        if ls:
            pool = any(u["type"] == SPAWNING_POOL for u in my_units(st))
            train_step = memory.get("next_step") in ("8条狗", "8条刺蛇", "6条飞龙")
            if pool and supply_left <= 1 and p.get("minerals", 0) >= 100:
                cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": OVERLORD})
            elif (pool and p.get("minerals", 0) >= 50 and supply_left > 1
                    and len(drones(st)) < 9 and not train_step):
                cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": DRONE})
    return cmds


def assist(st, cmds, want_mining=4, reserved=None, gas_ids=None):
    """Safety net: top up mining when the LLM underuses its drones.

    Drones on the Extractor are not mineral miners: counting them made the
    net under-recruit, and re-tasking them would silently kill the gas income.
    """
    asked = len([c for c in cmds if c["cmd"] == "gather"])
    gas_ids = set(gas_ids or ())
    mining = len([d for d in drones(st) if d["order"] in MINING_ORDERS
                  and d["index"] not in gas_ids])
    extra = []
    need = want_mining - mining - asked
    if need <= 0:
        return extra
    ms = minerals(st)
    if not ms:
        return extra
    reserved = reserved or set()
    busy = {c.get("unit") for c in cmds} | set(reserved) | gas_ids
    for d in sorted(drones(st), key=lambda u: u["index"]):
        if len(extra) >= need:
            break
        if d["order"] in MINING_ORDERS or d["index"] in busy:
            continue
        m = nearest_mineral(d, st)
        if m:
            extra.append({"cmd": "gather", "unit": d["index"], "target": m["index"]})
    return extra


def assist_supply(st, cmds):
    """Safety net: if supply is about to block every train, add supply.
    Zerg: train Overlord from larva.  Terran: build Supply Depot."""
    p = my_player(st)
    if RACE == "terran":
        if p.get("supplyTotal", 0) - p.get("supplyUsed", 0) > 1:
            return []
        if p.get("minerals", 0) < 150:
            return []
        if any(c["cmd"] == "build" and c.get("extra") == SUPPLY_DEPOT for c in cmds):
            return []
        bases = hives(st)
        if not bases:
            return []
        # return a build command for Supply Depot near the base
        anchor = (bases[0]["x"] // 32, bases[0]["y"] // 32)
        dr = drones(st)
        if not dr:
            return []
        d = min(dr, key=lambda u: dist2(u, {"x": anchor[0] * 32, "y": anchor[1] * 32}))
        return [{"cmd": "build", "unit": d["index"], "x": anchor[0] + 2,
                 "y": anchor[1], "extra": SUPPLY_DEPOT}]
    # Zerg: train Overlord from larva
    if any(c["cmd"] == "train" and c.get("extra") == OVERLORD for c in cmds):
        return []
    if p.get("supplyTotal", 0) - p.get("supplyUsed", 0) > 1:
        return []
    if p.get("minerals", 0) < 100:
        return []
    if any(u["type"] == EGG for u in my_units(st)):
        return []
    ls = larvas(st)
    if not ls:
        return []
    return [{"cmd": "train", "unit": ls[0]["index"], "extra": OVERLORD}]


# --------------------------------------------------------------------------
# build order / macro layer (guarantees the demo actually reaches combat)
# --------------------------------------------------------------------------
POOL_TILES = [(3, 1), (3, -1), (2, 3), (2, -3), (-3, 1), (-3, -1),
              (1, 3), (1, -3), (4, 2), (4, -2), (-4, 2), (-4, -2)]
EXPAND_OFFSETS = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (2, 1), (-2, 1),
                  (1, 2), (-1, -2), (2, -2), (-2, 2), (3, 0), (-3, 0),
                  (0, 3), (0, -3), (3, 2), (-3, -2), (2, 3), (-2, -3)]


def enemy_center(st):
    """Enemy main: farthest start location, refined by a visible mineral
    cluster near it.  Fog of war hides the enemy base for most of the match,
    so the map's start locations are the reliable anchor in a 1v1."""
    own = my_units(st)
    if not own:
        return None
    base = hives(st)[0] if hives(st) else own[0]
    starts = [(p["px"], p["py"]) for p in (st.get("startLocations") or [])]
    anchor = None
    if starts:
        anchor = max(starts, key=lambda p: dist2({"x": p[0], "y": p[1]}, base))
        # a lone start location is our own base; nothing to attack
        if len(starts) < 2:
            anchor = None
    cl = mineral_clusters(st)
    if cl:
        far = max(cl, key=lambda c: dist2(c, base))
        if anchor is None:
            return far["x"], far["y"]
        if dist2(far, {"x": anchor[0], "y": anchor[1]}) < 600 * 600:
            return far["x"], far["y"]
    if anchor is not None:
        return anchor
    return (st["mapWidth"] * 32 - base["x"], st["mapHeight"] * 32 - base["y"])


def mineral_clusters(st, radius=420):
    """Group visible mineral patches into bases (single-link within radius)."""
    ms = list(minerals(st))
    used, out = set(), []
    for m in ms:
        if m["index"] in used:
            continue
        grp = [m]
        used.add(m["index"])
        changed = True
        while changed:
            changed = False
            for n in ms:
                if n["index"] in used:
                    continue
                if any(dist2(n, g) <= radius * radius for g in grp):
                    grp.append(n)
                    used.add(n["index"])
                    changed = True
        out.append({"n": len(grp),
                    "x": sum(g["x"] for g in grp) // len(grp),
                    "y": sum(g["y"] for g in grp) // len(grp),
                    "indices": [g["index"] for g in grp]})
    return out


def natural_target(st):
    """(natural cluster, main base) = second-nearest mineral cluster."""
    own = my_units(st)
    if not own:
        return None
    base = hives(st)[0] if hives(st) else own[0]
    cl = mineral_clusters(st)
    if len(cl) < 3:
        return None
    cl.sort(key=lambda c: dist2(c, base))
    cand = [c for c in cl[1:-1] if dist2(c, base) > 600 * 600]
    if not cand:
        return None
    return min(cand, key=lambda c: dist2(c, base)), base


def main_patch_count(st):
    own = my_units(st)
    if not own:
        return 0
    base = hives(st)[0] if hives(st) else own[0]
    cl = mineral_clusters(st)
    if not cl:
        return 0
    return min(cl, key=lambda c: dist2(c, base))["n"]


def expansion_tiles(cluster, base, st):
    """Candidate Hatchery tiles ~3 tiles from the mineral line, main side."""
    cx, cy = cluster["x"], cluster["y"]
    dx, dy = base["x"] - cx, base["y"] - cy
    n = max(1.0, (dx * dx + dy * dy) ** 0.5)
    px, py = cx + 96.0 * dx / n, cy + 96.0 * dy / n
    tx, ty = int(px // 32), int(py // 32)
    out = []
    for ox, oy in EXPAND_OFFSETS:
        x, y = tx + ox, ty + oy
        if 1 <= x < st["mapWidth"] - 4 and 1 <= y < st["mapHeight"] - 3:
            out.append((x, y))
    return out


def macro_hatch_tiles(st):
    """Fallback second Hatchery around the main base when the map has no
    natural expansion (Benzene1.1 only has two mains)."""
    bases = hives(st)
    if not bases:
        return None
    hx, hy = bases[0]["x"] // 32, bases[0]["y"] // 32
    out = []
    for ox, oy in ((5, 0), (5, 3), (-5, 0), (-5, 3), (5, -3), (-5, -3),
                   (0, 5), (3, 5), (-3, 5), (0, -5), (3, -5), (-3, -5),
                   (6, 2), (-6, 2), (2, 6), (-2, 6)):
        x, y = hx + ox, hy + oy
        if 1 <= x < st["mapWidth"] - 4 and 2 <= y < st["mapHeight"] - 3:
            out.append((x, y))
    return out or None


# --------------------------------------------------------------------------
# build order: a configurable plan the macro layer walks one step at a time.
# The LLM only picks the plan (--build-order), never the individual steps.
# --------------------------------------------------------------------------
BUILD_ORDERS = {
    # 1v2: two computers rush early zerglings; get pool + 4 lings out FIRST
    # for defense, THEN expand EARLY (before gas) so a second base is ready
    # before the computers mass-attack.  attack_min=15.
    # 1v2: economy-first, 3 bases, defense over offense.
    # Get pool + 4 lings for defense, then expand to 2nd AND 3rd base
    # BEFORE gas/den — more mineral patches = more resources to win.
    # attack_min=25: basically never push, only defend.
    "1v2": [
        {"id": "pool", "label": "狗池", "stage": "前期经济",
         "build": SPAWNING_POOL, "minerals": 100, "need": []},
        {"id": "lings", "label": "8条狗", "stage": "兵力",
         "train": ZERGLING, "minerals": 50, "count": 8, "need": ["pool"]},
        {"id": "expand", "label": "开二矿", "stage": "扩张",
         "expand": True, "minerals": 200, "need": ["pool"]},
        {"id": "expand2", "label": "开三矿", "stage": "扩张",
         "expand": True, "minerals": 200, "need": ["expand"]},
        {"id": "extractor", "label": "气矿", "stage": "前期经济",
         "extractor": True, "minerals": 50, "need": ["pool"]},
        {"id": "gas4", "label": "4农民采气", "stage": "前期经济",
         "gas_drones": 4, "need": ["extractor"]},
        {"id": "den", "label": "刺蛇塔", "stage": "科技",
         "build": HYDRALISK_DEN, "minerals": 100, "gas": 100,
         "need": ["extractor"]},
        {"id": "hydras", "label": "8条刺蛇", "stage": "兵力",
         "train": HYDRALISK, "minerals": 75, "gas": 25, "count": 8,
         "need": ["den"]},
        {"id": "lair", "label": "升二级基地", "stage": "科技",
         "morph": LAIR, "minerals": 150, "gas": 100, "need": ["den"]},
        {"id": "spire", "label": "飞龙塔", "stage": "科技",
         "build": SPIRE, "minerals": 200, "gas": 150, "need": ["lair"]},
        {"id": "mutas", "label": "6条飞龙", "stage": "兵力",
         "train": MUTALISK, "minerals": 100, "gas": 100, "count": 6,
         "need": ["spire"]},
    ],
    "hydra": [
        {"id": "pool", "label": "狗池", "stage": "前期经济",
         "build": SPAWNING_POOL, "minerals": 100, "need": []},
        {"id": "extractor", "label": "气矿", "stage": "前期经济",
         "extractor": True, "minerals": 50, "need": ["pool"]},
        {"id": "gas4", "label": "4农民采气", "stage": "前期经济",
         "gas_drones": 4, "need": ["extractor"]},
        {"id": "lings", "label": "8条狗", "stage": "兵力",
         "train": ZERGLING, "minerals": 50, "count": 8, "need": ["pool"]},
        {"id": "den", "label": "刺蛇塔", "stage": "科技",
         "build": HYDRALISK_DEN, "minerals": 100, "gas": 100,
         "need": ["pool", "extractor"]},
        {"id": "hydras", "label": "6条刺蛇", "stage": "兵力",
         "train": HYDRALISK, "minerals": 75, "gas": 25, "count": 6,
         "need": ["den"]},
        # 2026-12-04: the requested chain is 刺蛇塔 -> 刺蛇 -> 飞龙 -> 分矿, so
        # the Lair/Spire step comes BEFORE the expansion (an expansion costs
        # 300 minerals and one drone and delayed the spire past the end of the
        # match in versus3).
        {"id": "expand", "label": "开二矿", "stage": "扩张",
         "expand": True, "minerals": 300, "need": ["hydras"]},
        {"id": "lair", "label": "升二级基地", "stage": "科技",
         "morph": LAIR, "minerals": 150, "gas": 100, "need": ["den"]},
        {"id": "spire", "label": "飞龙塔", "stage": "科技",
         "build": SPIRE, "minerals": 200, "gas": 150, "need": ["lair"]},
        {"id": "mutas", "label": "6条飞龙", "stage": "兵力",
         "train": MUTALISK, "minerals": 100, "gas": 100, "count": 6,
         "need": ["spire"]},
    ],
    # Terran 1v2: ground-only early (no air), expand aggressively at 200 min,
    # spend resources as soon as available.  attack_min=25.
    "terran_1v2": [
        {"id": "supply_depot", "label": "补给站", "stage": "前期经济",
         "build": SUPPLY_DEPOT, "minerals": 150, "need": []},
        {"id": "barracks", "label": "兵营", "stage": "前期经济",
         "build": BARRACKS, "minerals": 150, "need": ["supply_depot"]},
        {"id": "marines", "label": "4枪兵", "stage": "兵力",
         "train": MARINE, "minerals": 50, "count": 4, "need": ["barracks"]},
        {"id": "barracks2", "label": "二兵营", "stage": "兵力",
         "build": BARRACKS, "minerals": 150, "count": 2, "need": ["marines"]},
        {"id": "supply_depot2", "label": "补给站2", "stage": "兵力",
         "build": SUPPLY_DEPOT, "minerals": 150, "count": 2, "need": ["barracks2"]},
        {"id": "barracks3", "label": "三兵营", "stage": "兵力",
         "build": BARRACKS, "minerals": 150, "count": 3, "need": ["supply_depot2"]},
        {"id": "expand", "label": "开二矿", "stage": "扩张",
         "expand": True, "minerals": 50, "need": ["barracks3"]},
        {"id": "refinery", "label": "气矿", "stage": "科技",
         "build": REFINERY, "minerals": 50, "need": ["barracks3"]},
        {"id": "factory", "label": "工厂", "stage": "科技",
         "build": FACTORY, "minerals": 150, "gas": 0, "need": ["refinery"]},
        {"id": "eng_bay", "label": "工程湾", "stage": "科技",
         "build": ENGINEERING_BAY, "minerals": 75, "gas": 25, "need": ["factory"]},
        {"id": "missile_turret", "label": "导弹塔", "stage": "防御",
         "build": MISSILE_TURRET, "minerals": 125, "need": ["eng_bay"]},
        {"id": "siege_tank", "label": "攻城坦克", "stage": "兵力",
         "train": SIEGE_TANK_TANK, "minerals": 150, "gas": 100, "count": 2,
         "need": ["missile_turret"]},
    ],
}


def completed_extractors(st):
    """Finished gas buildings: Extractor for Zerg, Refinery for Terran."""
    gt = REFINERY if RACE == "terran" else EXTRACTOR
    return [u for u in my_units(st) if u["type"] == gt
            and u.get("isCompleted", True)]


def gas_miners(st, memory):
    """Drones we actually put on gas and that are still working it.

    2026-12-04 (measured on a solo game, logs/i1/gas-test-*.json): the old
    version counted every drone with a mining order within 300 px of the
    Extractor.  The minerals sit inside that circle, so a normal economy
    "satisfied" the 3-gas-drone step while gas stayed at 0 for a whole match
    (the assignment branch never ran: need = 3 - 3 = 0).  Now only drones we
    ordered onto the Extractor count, and they drop out when they are gone,
    re-tasked for more than 15 s, or further than 260 px away.
    """
    ex = completed_extractors(st)
    if not ex:
        memory["gas_hint"] = {}
        return []
    hint = memory.setdefault("gas_hint", {})
    now = time.time()
    by_index = {d["index"]: d for d in drones(st)}
    out = []
    for idx, ts in list(hint.items()):
        d = by_index.get(idx)
        if d is None:
            del hint[idx]
            continue
        near = min(dist2(d, e) for e in ex) ** 0.5 <= 260
        if d["order"] in MINING_ORDERS and near:
            hint[idx] = now
            out.append(d)
        elif now - ts > 15:
            del hint[idx]
    return out


def step_done(step, st, memory):
    """Is this build-order step behind us?

    2026-12-04: a step used to be re-evaluated against live units, so losing a
    zergling sent the plan back to "4条狗" and the tech chain never advanced
    (measured: after the den and 6 hydralisks were up, `next=4条狗`).  Steps are
    now sticky: once observed complete they stay complete for the match.
    """
    sid = step.get("id")
    done = memory.setdefault("done", set())
    if sid in done:
        return True
    my = my_units(st)
    ok = False
    if "build" in step:
        ok = len([u for u in my if u["type"] == step["build"]
                  and u.get("isCompleted", True)]) >= step.get("count", 1)
    elif step.get("extractor"):
        gt = REFINERY if RACE == "terran" else EXTRACTOR
        ok = any(u["type"] == gt for u in my)
    elif step.get("morph"):
        ok = any(u["type"] in (LAIR, HIVE) for u in my)
    elif "gas_drones" in step:
        ok = len(gas_miners(st, memory)) >= step["gas_drones"]
    elif "train" in step:
        ok = len([u for u in my if u["type"] == step["train"]]) >= step["count"]
    elif step.get("expand"):
        ok = len(hives(st)) >= 2
    if ok:
        done.add(sid)
    return ok


def block_reason(step, st, p, ls, dr, need_building=None):
    """Human readable reason the current step cannot start yet."""
    mins, gas = p.get("minerals", 0), p.get("gas", 0)
    # 2026-12-06: for build steps, check the actual game cost (BUILDABLE)
    # not the step's "minerals" field -- they can differ (pool step says 150
    # but the game charges 200, so the step unblocked at 150 and every build
    # attempt was rejected until 200).
    cost = step.get("minerals", 0)
    if step.get("build") and step["build"] in BUILDABLE:
        cost = BUILDABLE[step["build"]]
    if mins < cost:
        return "缺矿 %d/%d" % (mins, cost)
    if gas < step.get("gas", 0):
        return "缺气 %d/%d" % (gas, step.get("gas", 0))
    if step.get("extractor") and not any(
            u["type"] in GEYSER_TYPES for u in st.get("units", [])):
        return "看不到气矿"
    if "train" in step:
        if RACE == "terran":
            train_bld = BARRACKS if step["train"] != SIEGE_TANK_TANK else FACTORY
            if not any(u["type"] == train_bld and u.get("isCompleted", True)
                      for u in my_units(st)):
                return "缺兵营"
        else:
            if not ls:
                return "缺幼虫"
    if step.get("build") and not dr:
        return "缺农民"
    if step.get("morph") and not hives(st):
        return "没有基地可升级" if RACE != "terran" else ""
    return ""


def tech_tiles(st, seed):
    """Candidate tiles for a tech building on/near the creep around the main."""
    bases = hives(st)
    if not bases:
        return []
    hx, hy = bases[0]["x"] // 32, bases[0]["y"] // 32
    out = []
    for r in (3, 4, 5, 6, 7, 8):
        for ox, oy in ((r, 0), (0, r), (-r, 0), (0, -r), (r, r), (-r, -r),
                       (r, -r), (-r, r), (r, r // 2), (-r, r // 2)):
            x, y = hx + ox, hy + oy
            if 1 <= x < st["mapWidth"] - 4 and 2 <= y < st["mapHeight"] - 3:
                out.append((x, y))
    out = out[seed % len(out):] + out[:seed % len(out)]
    return out


def reserved_units(memory):
    """Drones that are walking to / executing a build order.

    The mining safety net used to re-task them every 4 s, which silently
    cancelled the build: the Spawning Pool was "placed" three times and the
    Extractor never finished construction.
    """
    reserved = set()
    b = memory.get("builder")
    if b is not None and time.time() < memory.get("builder_until", 0):
        reserved.add(b)
    # Also check build_try (set by try_build_step) — this is the actual
    # current builder, while memory["builder"] may be overwritten when
    # try_build_step rotates to a new tile/builder.
    bt = memory.get("build_try")
    if bt and bt.get("drone") is not None:
        reserved.add(bt["drone"])
    # Keep the previous builder reserved too — when try_build_step rotates
    # to a new tile, the old builder is still walking to the old tile and
    # must not be re-tasked to mining.
    if bt and bt.get("prev_drone") is not None:
        reserved.add(bt["prev_drone"])
    return reserved


def build_gate(memory, sid, st, ttl=45.0):
    """Only one build command per target at a time.

    Re-issuing BuildPosition every macro tick restarts the drone's walk, so a
    builder that needs 20 s to get there never arrives (that is exactly why the
    Extractor stayed at 0 gas).  While a build is pending we simply wait; after
    ttl we drop it and the caller rotates to the next candidate tile.
    """
    pb = memory.get("pending_build")
    now = time.time()
    if pb and pb.get("step") == sid:
        if now - pb["t"] < ttl:
            # check if builder drone is still alive
            builder = pb.get("drone")
            if builder is not None:
                alive = any(u["index"] == builder for u in my_units(st))
                if not alive:
                    # builder died — re-dispatch immediately
                    memory["pending_build"] = None
                    memory["blocked"] = "建造者被打死，重派"
                    return True
            return False
        memory["pending_build"] = None
        memory["blocked"] = "建造超时，换位置重试"
    memory["pending_build"] = {"step": sid, "t": now, "drone": None}
    return True


def try_build_step(memory, sid, label, btype, st, dr, tiles=None,
                   anchor=None, ttl=8.0, count=1):
    """Place one Zerg building, verify it appeared, rotate on refusal.

    2026-12-04 (HANDOFF 12.11 #1): the east base refused every tile that
    `build_near` returned, forever, because
      * the bridge's creep check was lenient (isBuildable OR hasCreep per tile
        plus a transposed-grid fallback), so dry footprints looked legal, and
      * the retry loop asked for the same tile again after every timeout.
    Now the bridge enumerates the *strictly* legal tiles once (full footprint on
    creep, [x][y] reading only) and the host walks them with a `skip` index, so
    every attempt is a different tile and a locally refused tile is skipped the
    moment `lastReject` comes back (no more 12 s per dead candidate).

    tiles:  explicit candidate tiles (Extractor needs the geyser offset)
    anchor: (hx,hy) for build_near when tiles is None
    """
    now = time.time()
    # check for completed OR under-construction buildings of this type
    pending_bld = [u for u in my_units(st) if u["type"] == btype
                   and not u.get("isCompleted", True)]
    completed_bld = [u for u in my_units(st) if u["type"] == btype
                    and u.get("isCompleted", True)]
    if len(completed_bld) >= count:
        memory["build_try"] = None
        memory.pop("pending_btype", None)
        memory.setdefault("built", set()).add("built_" + sid)
        return []
    if pending_bld:
        # If the building has been under construction for > 30s, the
        # builder probably died — allow rebuilding.
        first_seen = memory.get("_bld_%s_seen" % btype, 0)
        now_ts = time.time()
        if first_seen == 0:
            memory["_bld_%s_seen" % btype] = now_ts
        elif now_ts - first_seen > 30.0:
            # Builder died, clear and retry
            memory["_bld_%s_seen" % btype] = now_ts
            memory["build_try"] = None
            memory.pop("pending_btype", None)
            memory["blocked"] = "补给站建造超时，重建"
        else:
            memory["build_try"] = None
            memory.pop("pending_btype", None)
            memory["blocked"] = "等%s建造中" % label
            return []
    a = memory.get("build_try") or {}
    if a.get("sid") != sid:
        # check if another step is already pending the same building type
        prev = memory.get("build_try") or {}
        if (prev.get("tile") is not None and now - prev.get("t0", 0) < 15.0
                and memory.get("pending_btype") == btype):
            memory["blocked"] = "等%s建造中" % label
            return []
        # Save the previous builder so it stays reserved while walking
        a = {"sid": sid, "n": 0, "tile": None, "t0": 0.0, "drone": None,
             "prev_drone": prev.get("drone") if prev.get("sid") == sid else None}
        memory["build_try"] = a

    # use the tile the bridge ACTUALLY placed (lastBuild), not the anchor
    # we requested — build_near lets the bridge pick the nearest legal tile,
    # which may differ from the anchor we sent.
    lb = st.get("lastBuild") or {}

    # Terran: if we sent move last tick and SCV is now close, send build
    if RACE == "terran" and a.get("tile") is not None:
        d = [u for u in my_units(st) if u["index"] == a.get("drone")]
        if d:
            dx = (d[0]["x"] - a["tile"][0] * 32) ** 2
            dy = (d[0]["y"] - a["tile"][1] * 32) ** 2
            dist = (dx + dy) ** 0.5
            if dist < 150 and d[0]["order"] in (3, 6, 85, 86, 87, 90, 2):
                # SCV is close and idle/moving - send build now (once per tile)
                if not a.get("build_sent"):
                    cmd = {"cmd": "build_near", "unit": d[0]["index"],
                           "x": a["tile"][0], "y": a["tile"][1],
                           "extra": btype, "skip": a["n"]}
                    a["t0"] = now
                    a["build_sent"] = True
                    memory["build_try"] = a
                    log("[macro] %s -> build_now dist=%.0f drone=%d" % (
                        sid, dist, d[0]["index"]))
                    return [cmd]

    actual_tile = (lb.get("x"), lb.get("y")) if lb.get("type") == btype else a["tile"]
    pending = actual_tile is not None and now - a["t0"] < ttl
    if pending:
        rj = st.get("lastReject") or {}
        refused = (rj.get("type") == btype
                   and rj.get("frame", -1) >= a.get("frame", 1 << 30)
                   and (rj.get("x"), rj.get("y")) == actual_tile)
        d = [u for u in my_units(st) if u["index"] == a.get("drone")]
        # an accepted Zerg build flips the drone to order 30 (DroneStartBuild)
        # within ~2 s; a refused tile leaves it mining/idle forever.
        # give 15s for the SCV to walk to the tile and start building
        # (SCVs start moving late - 6s stuck mining, then walk; 8s was too short)
        stuck = (not refused and d and now - a["t0"] > 25.0
                 and (d[0]["order"] in MINING_ORDERS
                      or d[0]["order"] in IDLE_ORDERS))
        if not refused and not stuck:
            memory["blocked"] = "等%s建造中" % label
            if d:
                tx, ty = actual_tile
                dd = ((d[0]["x"] - tx * 32) ** 2 + (d[0]["y"] - ty * 32) ** 2) ** 0.5
                log("[macro] %s pending %.1fs drone=%d order=%d at (%d,%d) "
                    "dist_to_tile=%.0f px" % (
                        sid, now - a["t0"], d[0]["index"], d[0]["order"],
                        d[0]["x"], d[0]["y"], dd))
            else:
                log("[macro] %s pending %.1fs builder %s gone" % (
                    sid, now - a["t0"], a.get("drone")))
            return []
        if refused:
            log("[macro] %s: bridge refused tile (%d,%d): %s" % (
                sid, actual_tile[0], actual_tile[1], rj.get("why")))
        else:
            log("[macro] %s: tile (%d,%d) refused by the game (drone order %s "
                "still mining/idle after 8s) -> next tile" % (
                    sid, actual_tile[0], actual_tile[1],
                    d[0]["order"] if d else "gone"))
    elif a["tile"] is not None:
        log("[macro] %s: tile (%d,%d) produced nothing in %.0fs -> next tile" % (
            sid, actual_tile[0] if actual_tile else a["tile"][0],
            actual_tile[1] if actual_tile else a["tile"][1], ttl))

    gas_ids = set(memory.get("gas_hint", {}))
    free = [u for u in (dr or []) if u["index"] not in gas_ids]
    dr = free or dr
    if not dr:
        memory["blocked"] = "缺农民"
        return []
    # Save the old builder before picking a new one — it is still walking
    # to the old tile and must stay reserved so nothing re-tasks it.
    if a.get("drone") is not None:
        a["prev_drone"] = a["drone"]
    if tiles is not None:
        if a["n"] >= len(tiles):
            memory["blocked"] = "没有可用建造点"
            log("[macro] %s: all %d candidate tiles failed" % (sid, len(tiles)))
            return []
        tx, ty = tiles[a["n"] % len(tiles)]
        d = pick_builder(dr, (tx, ty), memory)
        if d is None:
            memory["blocked"] = "没有空闲SCV"
            return []
        cmd = {"cmd": "build", "unit": d["index"], "x": tx, "y": ty,
               "extra": btype}
    else:
        if anchor is None:
            memory["blocked"] = "没有基地"
            return []
        d = pick_builder(dr, anchor, memory)
        if d is None:
            memory["blocked"] = "没有空闲SCV"
            return []
        tx, ty = anchor
        cmd = {"cmd": "build_near", "unit": d["index"], "x": tx, "y": ty,
               "extra": btype, "skip": a["n"]}
    a.update({"n": a["n"] + 1, "tile": (tx, ty), "t0": now,
              "drone": d["index"], "frame": st.get("frame", 0)})
    memory["build_try"] = a
    memory["pending_btype"] = btype
    memory["blocked"] = "等%s建造中" % label
    log("[macro] %s -> %s attempt %d tile=(%d,%d) drone=%d%s" % (
        sid, label, a["n"], tx, ty, d["index"],
        "" if tiles is not None else " (bridge picks, skip=%d)" % (a["n"] - 1)))
    # Terran: send move first so the SCV walks to the tile
    if RACE == "terran":
        move_cmd = {"cmd": "move", "unit": d["index"],
                    "x": tx * 32, "y": ty * 32}
        return [move_cmd]
    return [cmd]


def colonies_sunken(my):
    """Creep colonies + sunken colonies (for the defense layer)."""
    return [u for u in my if u["type"] in (CREEP_COLONY, SUNKEN_COLONY)]


def pick_builder(dr, tile, memory):
    """Nearest drone, rotating among the three nearest on retries so a stuck
    builder cannot block the step forever.  None when no drone is available."""
    if not dr:
        return None
    cand = sorted(dr, key=lambda u: dist2(u, {"x": tile[0] * 32,
                                              "y": tile[1] * 32}))
    if not cand:
        return None
    k = memory.get("builder_rot", 0)
    memory["builder_rot"] = k + 1
    return cand[k % max(1, min(3, len(cand)))]


# Extractor is 4x2 and Geyser positions come back as the footprint centre, so
# the first candidate is the geyser tile minus half the footprint.
# 2026-12-03 实测：Geyser 的 (x,y) 在两个主矿上语义不一致——西侧主矿的
# Extractor 落在 (px-64, py-32)/32+... 即偏移 (-2,-1)，东侧主矿连试四次都不成，
# 剩下 (0,0) 才可能有戏。所以先试 (0,0)，再试中心-半身位，宁可多浪费一次
# （游戏会直接拒绝错误的气矿位），也不要卡 5 分钟。
GEYSER_OFFSETS = [(-2, -1), (0, 0), (-1, -1), (-2, 0), (-1, 0),
                  (-3, -1), (-2, -2), (-1, -2), (0, -1), (-3, 0),
                  (-2, 1), (-1, 1), (0, 1), (-3, -2)]


def geyser_tiles(gx, gy):
    """Candidate Extractor tiles: the classic offsets, then a dense scan.

    2026-12-04: at one base every one of the 14 offsets was refused (the geyser
    reported its centre one tile off), and the step then dead-ended with
    "没有可用建造点" for the rest of the match.  A dense ±3 scan around the
    centre covers any off-by-one, at 3 s per try.
    """
    out = [(gx + ox, gy + oy) for ox, oy in GEYSER_OFFSETS]
    seen = set(out)
    ring = sorted(((dx, dy) for dx in range(-4, 3) for dy in range(-3, 3)),
                  key=lambda d: d[0] * d[0] + d[1] * d[1])
    for dx, dy in ring:
        t = (gx + dx, gy + dy)
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def macro_commands(st, memory):
    p = my_player(st)
    my = my_units(st)
    ls = larvas(st)
    dr = drones(st)
    mins, gas = p.get("minerals", 0), p.get("gas", 0)
    supply_left = p.get("supplyTotal", 0) - p.get("supplyUsed", 0)
    supply_used, supply_total = p.get("supplyUsed", 0), p.get("supplyTotal", 0)
    bases = hives(st)
    egg = any(u["type"] == EGG for u in my)
    army = [u for u in my if u["type"] in ARMY_TYPES]
    cmds = []
    memory.setdefault("built", set())

    plan = BUILD_ORDERS[memory.get("build_order", "hydra")]
    step = next((s for s in plan if not step_done(s, st, memory)), None)
    memory["stage"] = step["stage"] if step else "后期"
    memory["next_step"] = step["label"] if step else "运营"
    memory["blocked"] = ""

    # 0) supply first: Zerg trains Overlord from larva; Terran builds Supply Depot.
    pool = any(u["type"] == SPAWNING_POOL for u in my)
    if RACE == "terran":
        # Terran: build Supply Depot when supply is tight
        if (supply_left <= 4 and mins >= 150 and bases
                and time.time() > memory.get("supply_depot_until", 0)
                and supply_total < 200):
            # offset anchor so build_near has room to search (CC center
            # often has 0 legal tiles at map edge)
            anchor = (bases[0]["x"] // 32 + 4, bases[0]["y"] // 32)
            cmds.extend(try_build_step(memory, "supply_depot", "补给站",
                                       SUPPLY_DEPOT, st, dr, anchor=anchor, ttl=15.0))
            memory["supply_depot_until"] = time.time() + 5
            log("[macro] supply depot -> supply %d/%d minerals=%d" % (
                supply_used, supply_total, mins))
    else:
        # 2026-12-06: train overlord earlier (supply_left<=3, mins>=50) and
        # shorter lockout (15s) — 136s of supply-block is game-losing.
        if (supply_left <= 3 and mins >= 50 and ls and not egg
                and time.time() > memory.get("overlord_until", 0)
                and supply_total < 200 and pool):
            cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": OVERLORD})
            memory["overlord_until"] = time.time() + 15
            log("[macro] overlord -> supply %d/%d minerals=%d" % (
                supply_used, supply_total, mins))
            ls = []

    # 1) economy: workers (Zerg drones from larva; Terran SCV from Command Center)
    if memory.get("build_order") == "1v2":
        worker_cap = 16 + (2 if pool else 0) + (3 if len(bases) >= 2 else 0) + (3 if len(bases) >= 3 else 0)
    else:
        worker_cap = 14 + (2 if pool else 0) + (2 if len(bases) >= 2 else 0)
    if RACE == "terran":
        # Terran: train SCV from Command Center
        cc = [u for u in my if u["type"] == COMMAND_CENTER and u.get("isCompleted", True)]
        # Terran worker cap: 8 for 1 base, +4 per extra base
        terran_cap = 4 + (3 if len(bases) >= 2 else 0) + (3 if len(bases) >= 3 else 0)
        if (cc and len(dr) < terran_cap and mins >= 50 and supply_left >= 1
                and not (step is not None and "train" in step)):
            cmds.append({"cmd": "train", "unit": cc[0]["index"], "extra": SCV})
    else:
        # 2026-12-06: when the current step is a train step (4条狗/6条刺蛇/6条飞龙),
        # do NOT train drones — the larva must go to the step, not the economy.
        army_cnt = len([u for u in my if u["type"] in ARMY_TYPES])
        if (len(dr) < worker_cap and ls and mins >= 50 and supply_left >= 1 \
                and not (step is not None and "train" in step) and pool
                and (army_cnt >= 10 or len(dr) < 4 or len(dr) >= worker_cap - 4)):
            cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": DRONE})
            ls = ls[1:]

    # 2) gas: keep workers on the finished gas building (Extractor/Refinery).
    extractor = completed_extractors(st)
    gas_type = REFINERY if RACE == "terran" else EXTRACTOR
    building_ext = [u for u in my if u["type"] == gas_type
                    and not u.get("isCompleted", True)]
    gas_ids = set()
    if building_ext and not extractor:
        memory["blocked"] = memory["blocked"] or "气矿建造中"
    if extractor and time.time() - memory.get("last_gas", 0) > 5:
        gm = gas_miners(st, memory)
        gas_ids = {d["index"] for d in gm}
        need = 4 - len(gm)
        if need > 0:
            busy = gas_ids | reserved_units(memory)
            cand = sorted([d for d in dr if d["index"] not in busy],
                          key=lambda d: dist2(d, extractor[0]))[:need]
            hint = memory.setdefault("gas_hint", {})
            for d in cand:
                # Try BOTH gather and right_click_unit — one of them must work
                cmds.append({"cmd": "gather", "unit": d["index"],
                             "target": extractor[0]["index"]})
                hint[d["index"]] = time.time()
            # a drone on build duty must not be pulled onto gas mid-walk
            memory["last_gas"] = time.time()
            log("[macro] gas: %d/%d drones on extractor (assigned %s) gas=%d "
                "extractor=%d at (%d,%d)" % (
                    len(gm) + len(cand), 3, [d["index"] for d in cand], gas,
                    extractor[0]["index"], extractor[0]["x"], extractor[0]["y"]))

    # 3) current build-order step
    if step is not None:
        why = block_reason(step, st, p, ls, dr)
        sid = step["id"]
        if why:
            memory["blocked"] = why
            memory["build_try"] = None
        elif step.get("extractor"):
            gys = sorted([u for u in st.get("units", []) if u["type"] in GEYSER_TYPES],
                         key=lambda u: dist2(u, bases[0]) if bases else 0)
            if gys and dr:
                a = memory.get("build_try") or {}
                gi = memory.get("geyser_idx", 0) % len(gys)
                tiles = geyser_tiles(gys[gi]["x"] // 32, gys[gi]["y"] // 32)
                if a.get("sid") == sid and a.get("n", 0) >= len(tiles):
                    # a full pass over this geyser was refused: next geyser,
                    # then (if there is only one) restart the list after a pause
                    memory["geyser_idx"] = gi + 1
                    memory["build_try"] = None
                    memory.setdefault("geyser_passes", 0)
                    memory["geyser_passes"] += 1
                    if memory["geyser_passes"] % len(gys) == 0:
                        memory["build_retry_at"] = time.time() + 15
                        log("[macro] 气矿：%d 个气矿点全部被拒（%d 轮），"
                            "15 s 后重试" % (len(gys), memory["geyser_passes"]))
                    else:
                        log("[macro] 气矿：气矿#%d 全部被拒，换下一个气矿" % gi)
                if time.time() < memory.get("build_retry_at", 0):
                    memory["blocked"] = "气矿点都被拒，冷却中"
                else:
                    gi = memory.get("geyser_idx", 0) % len(gys)
                    tiles = geyser_tiles(gys[gi]["x"] // 32, gys[gi]["y"] // 32)
                    cmds.extend(try_build_step(memory, sid, "气矿", EXTRACTOR, st,
                                              dr, tiles=tiles))
            else:
                memory["blocked"] = "看不到气矿"
        elif step.get("build"):
            if bases and dr:
                # offset anchor for build_near search room
                anchor = (bases[0]["x"] // 32 + 4, bases[0]["y"] // 32)
                cmds.extend(try_build_step(memory, sid, step["label"],
                                          step["build"], st, dr,
                                          anchor=anchor,
                                          ttl=15.0 if RACE == "terran" else 8.0,
                                          count=step.get("count", 1)))
            else:
                memory["blocked"] = "缺农民" if bases else "没有基地"
        elif step.get("morph"):
            if bases and not egg:
                if build_gate(memory, sid, st, 150.0):
                    cmds.append({"cmd": "morph", "unit": bases[0]["index"],
                                 "extra": step["morph"]})
                    log("[macro] step %s -> morph %s on unit %d minerals=%d "
                        "gas=%d" % (sid, step["label"], bases[0]["index"],
                                    mins, gas))
                else:
                    memory["blocked"] = "等升级完成"
        elif step.get("expand"):
            # If CC has been under construction for > 30s, retry
            if (memory.get("_expand_seen", 0) and time.time() - memory["_expand_seen"] > 30
                    and memory.get("pending_build")):
                memory["_expand_seen"] = time.time()
                memory.pop("pending_build", None)
            if time.time() - memory.get("last_expand", 0) > 12 and dr:
                if not build_gate(memory, sid, st, 40.0):
                    memory["blocked"] = "等二矿建造中"
                else:
                    nat = natural_target(st)
                    if nat:
                        cluster, base0 = nat
                        tiles = expansion_tiles(cluster, base0, st)
                        tgt = "natural (%d,%d) n=%d" % (
                            cluster["x"], cluster["y"], cluster["n"])
                    else:
                        tiles = macro_hatch_tiles(st)
                        tgt = "macro hatch"
                    if tiles:
                        tx, ty = tiles[memory.get("expand_try", 0) % len(tiles)]
                        d = pick_builder(dr, (tx, ty), memory)
                        # build_near: let the bridge find the nearest legal tile
                        # around the anchor — raw build with a specific tile
                        # fails on maps where that tile is water/cliff.
                        if RACE == "terran":
                            # move first so the SCV walks to the tile
                            cmds.append({"cmd": "move", "unit": d["index"],
                                         "x": tx * 32, "y": ty * 32})
                        cmds.append({"cmd": "build_near", "unit": d["index"],
                                     "x": tx, "y": ty,
                                     "extra": COMMAND_CENTER if RACE == "terran" else HATCHERY,
                                     "skip": memory.get("expand_try", 0)})
                        memory["pending_build"] = {"step": sid, "t": time.time(),
                                                   "drone": d["index"]}
                        memory["expand_try"] = memory.get("expand_try", 0) + 1
                        memory["last_expand"] = time.time()
                        memory["_expand_seen"] = memory.get("_expand_seen", 0) or time.time()
                        memory["camera_unit"] = d["index"]
                        memory["camera_until"] = time.time() + 12
                        log("[macro] step expand -> %s anchor (%d,%d) drone=%d "
                            "minerals=%d bases=%d" % (tgt, tx, ty, d["index"],
                                                      mins, len(bases)))
                    else:
                        memory["blocked"] = "没有空地开矿"
        elif "train" in step:
            log("[macro] train step %s reached bld=%d supply_left=%d my_types=%s" % (
                step["label"], len([u for u in my if u["type"] == (BARRACKS if RACE == "terran" else 0) and u.get("isCompleted", True)]), supply_left, [u["type"] for u in my]))
            if RACE == "terran":
                # Terran: train from Barracks (or Factory for tanks)
                train_bld = BARRACKS if step["train"] != SIEGE_TANK_TANK else FACTORY
                bld = [u for u in my if u["type"] == train_bld
                       and u.get("isCompleted", True)]
                if bld and supply_left >= 1:
                    cmds.append({"cmd": "train", "unit": bld[0]["index"],
                                 "extra": step["train"]})
                    log("[macro] train %s from barracks %d supply_left=%d" % (
                        step["label"], bld[0]["index"], supply_left))
                elif supply_left < 1:
                    memory["blocked"] = "缺人口 %d/%d" % (supply_used, supply_total)
            else:
                if ls and supply_left >= 1:
                    cmds.append({"cmd": "train", "unit": ls[0]["index"],
                                 "extra": step["train"]})
                    ls = ls[1:]
                elif supply_left < 1:
                    memory["blocked"] = "缺人口 %d/%d" % (supply_used, supply_total)


    # 3b) TERRAN continuous expansion: no cap on base count.  As long as we
    #     have 200+ minerals and 4+ army units, keep expanding.  The build
    #     order's expand/expand2 steps are just the first two; after those
    #     are done we keep going.
    if RACE == "terran" and step is None and mins >= 200 and len(army) >= 4 \
            and time.time() - memory.get("last_expand", 0) > 15 and dr:
        if not build_gate(memory, "expand_more", st, 40.0):
            memory["blocked"] = "等扩张建造中"
        else:
            nat = natural_target(st)
            if nat:
                cluster, base0 = nat
                tiles = expansion_tiles(cluster, base0, st)
            else:
                tiles = macro_hatch_tiles(st)
            if tiles:
                tx, ty = tiles[memory.get("expand_try", 0) % len(tiles)]
                d = pick_builder(dr, (tx, ty), memory)
                cmds.append({"cmd": "build_near", "unit": d["index"],
                             "x": tx, "y": ty, "extra": COMMAND_CENTER,
                             "skip": memory.get("expand_try", 0)})
                memory["pending_build"] = {"step": "expand_more", "t": time.time(),
                                           "drone": d["index"]}
                memory["expand_try"] = memory.get("expand_try", 0) + 1
                memory["last_expand"] = time.time()
                memory["camera_unit"] = d["index"]
                memory["camera_until"] = time.time() + 12
                log("[macro] continuous expand -> (%d,%d) minerals=%d bases=%d" % (
                    tx, ty, mins, len(bases)))

    # 4) spend surplus on army: Zerg uses spare larva; Terran trains from
    #    Barracks/Factory when the build order step is not a train step.
    if RACE == "terran":
        # Terran: continuously train marines from Barracks (batch train)
        army_now = [u for u in my if u["type"] in ARMY_TYPES]
        rax = [u for u in my if u["type"] == BARRACKS
               and u.get("isCompleted", True)]
        if rax and supply_left >= 1:
            # train as many marines as supply and minerals allow, spread across all barracks
            for r in rax:
                while supply_left >= 1 and mins >= 50 and len(army_now) < 30:
                    cmds.append({"cmd": "train", "unit": r["index"],
                                 "extra": MARINE})
                    supply_left -= 1
                    mins -= 50
                    army_now.append("marine")
    else:
        ling = [u for u in my if u["type"] == ZERGLING]
        army_now = [u for u in my if u["type"] in ARMY_TYPES]
        den = any(u["type"] == HYDRALISK_DEN for u in my)
        if den and ls and mins >= 75 and gas >= 25 and supply_left >= 1:
            cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": HYDRALISK})
            ls = ls[1:]
        elif (not den and ls and mins >= 50 and supply_left >= 1
                and len(ling) < 20
                and step is not None and "train" not in step
                and any(u["type"] == SPAWNING_POOL for u in my)):
            cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": ZERGLING})
            ls = ls[1:]
        elif (not den and ls and mins >= 150 and supply_left >= 1 and not egg
              and any(u["type"] == SPAWNING_POOL for u in my)
              and len(army_now) < 14):
            cmds.append({"cmd": "train", "unit": ls[0]["index"], "extra": ZERGLING})

    # 4b) reactive defence: if enemy units are visible near our base, pull
    #     drones back and emergency-train defenders.  Without this the AI keeps
    #     building while the enemy army walks in and kills every drone.
    home_base = bases[0] if bases else None
    if home_base:
        threat = [u for u in st.get("units", [])
                  if u["player"] != st["self"]
                  and u["type"] not in MINERAL_TYPES and u["type"] != 188
                  and (u["x"] - home_base["x"]) ** 2
                  + (u["y"] - home_base["y"]) ** 2 < 1800 * 1800]
        if threat and time.time() - memory.get("last_defense", 0) > 5:
            memory["last_defense"] = time.time()
            # 2026-12-06: NEVER pull drones — pulling re-tasks the pool builder
            # and mining drones mid-attack (measured: pool delayed to 122s,
            # drones all dead by 150s).  Economy IS the defense; sunken
            # colonies + lings hold the line instead.
            # emergency train: race-specific
            if RACE == "terran":
                # Terran: train marines from Barracks
                rax = [u for u in my if u["type"] == BARRACKS
                       and u.get("isCompleted", True)]
                if rax:
                    while supply_left >= 1 and mins >= 50:
                        cmds.append({"cmd": "train", "unit": rax[0]["index"],
                                     "extra": MARINE})
                        supply_left -= 1
                        mins -= 50
            else:
                # Zerg: hydralisk if den exists, else zergling
                den = any(u["type"] == HYDRALISK_DEN for u in my)
                while ls and supply_left >= 1:
                    if den and mins >= 75 and gas >= 25:
                        cmds.append({"cmd": "train", "unit": ls[0]["index"],
                                     "extra": HYDRALISK})
                        ls = ls[1:]
                    elif mins >= 50 and any(u["type"] == SPAWNING_POOL for u in my):
                        cmds.append({"cmd": "train", "unit": ls[0]["index"],
                                     "extra": ZERGLING})
                        ls = ls[1:]
                    else:
                        break
            # send existing army to intercept — but keep ALL home if the
            # threat is AT the base
            army_def = [u for u in my if u["type"] in ARMY_TYPES]
            if army_def and threat:
                tx = sum(t["x"] for t in threat) // len(threat)
                ty = sum(t["y"] for t in threat) // len(threat)
                threat_dist = ((tx - home_base["x"]) ** 2
                               + (ty - home_base["y"]) ** 2) ** 0.5
                if threat_dist < 900:
                    # threat at the base: keep everyone home, let sunkens fight
                    log("[defense] threat=%d at base (%.0fpx) — army stays home" % (
                        len(threat), threat_dist))
                else:
                    guard = 10 if memory.get("build_order") == "1v2" else 0
                    push_def = army_def[guard:] if guard < len(army_def) else []
                    for u in push_def:
                        cmds.append({"cmd": "attack_move", "unit": u["index"],
                                     "x": tx, "y": ty})
                    log("[defense] threat=%d far (%.0fpx) army=%d guard=%d -> intercept (%d,%d)" % (
                        len(threat), threat_dist, len(army_def), guard, tx, ty))

        # 4c) sunken colony defense (1v2): creep colony -> morph -> sunken.
        #     Cheap static defense (125 each) that kills attacking armies
        #     while hydralisks shoot from behind the buildings.
        # 2026-12-06: count only FINISHED sunken colonies for the cap, and
        # morph every built creep colony (the old code skipped the whole
        # block once 4 creep+sunken existed, leaving 5 colonies unmorphed).
        # While the 2nd base is still pending keep the cap at 2 so colonies
        # do not eat the expansion tiles.
        if memory.get("build_order") == "1v2":
            sunken_done = len([u for u in my if u["type"] == SUNKEN_COLONY])
            max_cols = 4 if len(bases) >= 2 else 2
            creep_total = len([u for u in my if u["type"] in (CREEP_COLONY, SUNKEN_COLONY)])
            if sunken_done < max_cols and creep_total < max_cols and mins >= 200 \
                    and (threat or len(army_now) >= 4):
                creep_now = [u for u in my if u["type"] == CREEP_COLONY]
                for c in creep_now[:max_cols - sunken_done]:
                    if memory.get("sunken_morph_unit") != c["index"]:
                        cmds.append({"cmd": "morph", "unit": c["index"],
                                     "extra": SUNKEN_COLONY})
                        memory["sunken_morph_unit"] = c["index"]
                        log("[defense] morph creep colony %d -> sunken" % c["index"])
                if not creep_now \
                        and time.time() - memory.get("last_sunken_build", 0) > 10:
                    d = pick_builder(dr, (home_base["x"] // 32,
                                          home_base["y"] // 32), memory)
                    if d:
                        cmds.append({"cmd": "build_near", "unit": d["index"],
                                     "x": home_base["x"] // 32,
                                     "y": home_base["y"] // 32,
                                     "extra": CREEP_COLONY,
                                     "skip": memory.get("sunken_try", 0)})
                        memory["sunken_try"] = memory.get("sunken_try", 0) + 1
                        memory["last_sunken_build"] = time.time()
                        log("[defense] build creep colony near base drone=%d" % d["index"])

        # 4d) TERRAN DEFENSE: Bunker + Supply Depot wall + Missile Turret + Siege Tank
        if RACE == "terran" and home_base:
            bunkers = [u for u in my if u["type"] == BUNKER]
            turrets = [u for u in my if u["type"] == MISSILE_TURRET]
            # a) build Bunker when threatened (max 4) — keep 2 SCVs mining
            if (threat and len(bunkers) < 4 and mins >= 100
                    and len(dr) >= 2
                    and time.time() - memory.get("last_bunker_build", 0) > 10):
                bx, by = home_base["x"] // 32, home_base["y"] // 32
                d = pick_builder(dr, (bx + 5, by), memory)
                if d:
                    # move first, build on next tick (same as try_build_step)
                    cmds.append({"cmd": "move", "unit": d["index"],
                                "x": (bx + 5) * 32, "y": by * 32})
                    memory["_bunker_pending"] = {"drone": d["index"],
                        "tile": (bx + 5, by), "t0": time.time()}
                    memory["bunker_try"] = memory.get("bunker_try", 0) + 1
                    memory["last_bunker_build"] = time.time()
                    log("[defense] bunker move -> drone=%d" % d["index"])
            # send build_near next tick if SCV is close
            bp = memory.get("_bunker_pending")
            if bp and time.time() - bp.get("t0", 0) < 15:
                d = [u for u in my if u["index"] == bp.get("drone")]
                if d:
                    dx = (d[0]["x"] - bp["tile"][0] * 32) ** 2
                    dy = (d[0]["y"] - bp["tile"][1] * 32) ** 2
                    dist = (dx + dy) ** 0.5
                    if dist < 150 and not bp.get("build_sent"):
                        cmds.append({"cmd": "build_near", "unit": d[0]["index"],
                                     "x": bp["tile"][0], "y": bp["tile"][1],
                                     "extra": BUNKER, "skip": memory.get("bunker_try", 0)})
                        bp["build_sent"] = True
                        memory.pop("_bunker_pending", None)
                        log("[defense] bunker build_now dist=%.0f" % dist)
            # b) Supply Depot wall in front of Bunker — keep 2 SCVs mining
            if (bunkers and mins >= 150 and supply_left <= 8
                    and len(dr) >= 4
                    and time.time() - memory.get("last_sd_wall", 0) > 15):
                b0 = bunkers[0]
                d = pick_builder(dr, (b0["x"] // 32, b0["y"] // 32 - 2), memory)
                if d:
                    cmds.append({"cmd": "build_near", "unit": d["index"],
                                 "x": b0["x"] // 32, "y": b0["y"] // 32 - 2,
                                 "extra": SUPPLY_DEPOT,
                                 "skip": memory.get("sd_wall_try", 0)})
                    memory["sd_wall_try"] = memory.get("sd_wall_try", 0) + 1
                    memory["last_sd_wall"] = time.time()
                    log("[defense] supply depot wall in front of bunker")
            # c) garrison: send idle marines to nearest bunker (4 per bunker)
            for b in bunkers:
                bm = [u for u in my if u["type"] in (MARINE, FIREBAT)
                      and (u["x"] - b["x"]) ** 2 + (u["y"] - b["y"]) ** 2 < 200 * 200]
                need = 4 - len(bm)
                if need > 0:
                    idle_m = [u for u in my if u["type"] in (MARINE, FIREBAT)
                             and u["order"] in (3, 85, 86, 87, 90)
                             and u["index"] not in {g["index"] for g in bm}]
                    for u in idle_m[:need]:
                        cmds.append({"cmd": "move", "unit": u["index"],
                                     "x": b["x"], "y": b["y"]})
                        log("[defense] marine %d -> bunker %d" % (u["index"], b["index"]))
            # d) SCV repair: send SCV to damaged Bunker
            for b in bunkers:
                if b["hp"] < 400:
                    near_scvs = [u for u in dr
                                 if (u["x"] - b["x"]) ** 2 + (u["y"] - b["y"]) ** 2 < 300 * 300]
                    if near_scvs:
                        cmds.append({"cmd": "move", "unit": near_scvs[0]["index"],
                                     "x": b["x"], "y": b["y"]})
                        log("[defense] scv repairing bunker %d hp=%d" % (
                            b["index"], b["hp"]))
            # e) Missile Turret (max 4) — keep 2 SCVs mining
            if (threat and len(turrets) < 4 and mins >= 125
                    and len(dr) >= 4
                    and time.time() - memory.get("last_turret_build", 0) > 10):
                bx, by = home_base["x"] // 32, home_base["y"] // 32
                d = pick_builder(dr, (bx - 1, by + 5), memory)
                if d:
                    cmds.append({"cmd": "build_near", "unit": d["index"],
                                 "x": bx - 1, "y": by + 5, "extra": MISSILE_TURRET,
                                 "skip": memory.get("turret_try", 0)})
                    memory["turret_try"] = memory.get("turret_try", 0) + 1
                    memory["last_turret_build"] = time.time()
                    log("[defense] build missile turret near base drone=%d" % d["index"])
            # f) Siege Tank: train from Factory, siege mode when near Bunker
            fac = [u for u in my if u["type"] == FACTORY and u.get("isCompleted", True)]
            tanks = [u for u in my if u["type"] in (SIEGE_TANK_TANK, SIEGE_TANK_SIEGE)]
            if fac and mins >= 150 and gas >= 100 and supply_left >= 2:
                cmds.append({"cmd": "train", "unit": fac[0]["index"],
                             "extra": SIEGE_TANK_TANK})
            # siege mode: tanks near bunkers switch to siege
            for t in tanks:
                if t["type"] == SIEGE_TANK_TANK and bunkers:
                    near_b = any((t["x"] - b["x"]) ** 2 + (t["y"] - b["y"]) ** 2 < 400 * 400
                                 for b in bunkers)
                    if near_b:
                        cmds.append({"cmd": "morph", "unit": t["index"],
                                     "extra": SIEGE_TANK_SIEGE})
                        log("[defense] tank %d -> siege mode near bunker" % t["index"])

    # 5) combat: focus fire, kite, retreat — NOT a fixed push
    if RACE == "terran":
        marines = [u for u in my if u["type"] == MARINE]
        firebats = [u for u in my if u["type"] == FIREBAT]
    else:
        hydras = [u for u in my if u["type"] == HYDRALISK]
        lings = [u for u in my if u["type"] == ZERGLING]
    # visible enemy units (fog of war hides most, but what we see is actionable)
    foes = [u for u in st.get("units", [])
            if u["player"] != st["self"]
            and u["type"] not in MINERAL_TYPES and u["type"] != 188]
    combat_units = set()
    if foes and army:
        # focus fire: all units attack the nearest visible enemy
        # pick the enemy unit with lowest HP (focus fire = kill one fast)
        tgt_foe = min(foes, key=lambda u: u["hp"])
        # units in combat: attack the target
        for u in army:
            combat_units.add(u["index"])
            d = ((u["x"] - tgt_foe["x"]) ** 2 + (u["y"] - tgt_foe["y"]) ** 2) ** 0.5
            if d < 400:
                # in range: attack the target unit (not attack_move)
                cmds.append({"cmd": "attack", "unit": u["index"],
                             "target": tgt_foe["index"]})
            else:
                # out of range: move closer (not attack_move, just move)
                cmds.append({"cmd": "move", "unit": u["index"],
                             "x": tgt_foe["x"], "y": tgt_foe["y"]})
        # kite: low-HP units retreat toward home base
        home = bases[0] if bases else (my_units(st) or [None])[0]
        if home:
            for u in army:
                if RACE == "terran":
                    hp_low = (u["type"] in (MARINE, FIREBAT) and u["hp"] < 15) or \
                             (u["type"] == VULTURE and u["hp"] < 18)
                else:
                    hp_low = (u["type"] == ZERGLING and u["hp"] < 12) or \
                             (u["type"] in (HYDRALISK, MUTALISK) and u["hp"] < 25)
                if hp_low:
                    cmds.append({"cmd": "move", "unit": u["index"],
                                 "x": home["x"], "y": home["y"]})
        log("[combat] army=%d->target foe#%s hp=%d" % (
            len(army), tgt_foe["index"], tgt_foe["hp"]))
    # strategic push: push enemy base when army is strong enough
    if (len(army) >= memory.get("attack_min", 10)
          and time.time() - memory.get("last_attack", 0) > 45):
        # 1v2: don't push until second base is ready — need a fallback
        if memory.get("build_order") == "1v2" and len(bases) < 2:
            log("[push] skipped: 1v2 needs 2 bases, have %d" % len(bases))
        elif not bases:
            near_threat = [u for u in st.get("units", [])
                           if u["player"] != st["self"]
                           and u["type"] not in MINERAL_TYPES
                           and u["type"] != 188
                           and (u["x"] - home_base["x"]) ** 2
                           + (u["y"] - home_base["y"]) ** 2 < 900 * 900]
            if near_threat:
                log("[push] skipped: %d enemies near base, defending" % len(near_threat))
            else:
                tgt = enemy_center(st)
                if tgt:
                    # keep 5 units as home guard — don't send the entire army
                    reserve = 5 if memory.get("build_order") == "1v2" else 0
                    push_army = [u for u in army[reserve:]
                                 if u["index"] not in combat_units]
                    for u in push_army:
                        cmds.append({"cmd": "attack_move", "unit": u["index"],
                                     "x": tgt[0], "y": tgt[1]})
                    memory["last_attack"] = time.time()
                    log("[push] army=%d combat=%d -> enemy base (%d,%d)" % (
                        len(army), len(combat_units), tgt[0], tgt[1]))
        else:
            tgt = enemy_center(st)
            if tgt:
                reserve = 5 if memory.get("build_order") == "1v2" else 0
                push_army = [u for u in army[reserve:]
                             if u["index"] not in combat_units]
                for u in push_army:
                    cmds.append({"cmd": "attack_move", "unit": u["index"],
                                 "x": tgt[0], "y": tgt[1]})
                memory["last_attack"] = time.time()
                log("[push] army=%d combat=%d -> enemy base (%d,%d)" % (
                    len(army), len(combat_units), tgt[0], tgt[1]))

    # remember which drone is on build duty so nothing re-tasks it
    for c in cmds:
        if c["cmd"] in ("build", "build_near"):
            memory["builder"] = c["unit"]
            memory["builder_until"] = time.time() + 90

    # stage log (throttled): what stage, what next, what blocks it
    now = time.time()
    if now - memory.get("stage_log_t", 0) > 10:
        memory["stage_log_t"] = now
        log("[stage] %s | next=%s | blocked=%s | min=%d gas=%d sup=%d/%d "
            "drones=%d army=%d my_types=%s" % (
                memory["stage"], memory["next_step"],
                memory["blocked"] or "-", mins, gas, supply_used,
                supply_total, len(dr), len(army), [u["type"] for u in my]))
    return cmds


def filter_attack_targets(proposed, st, rejected):
    """Drop LLM attack moves that point home after the macro push started."""
    bases = hives(st)
    home = bases[0] if bases else (my_units(st) or [None])[0]
    eb = enemy_center(st)
    kept = []
    for c in proposed:
        if c["cmd"] == "attack_move" and home and eb:
            d_own = dist2(c, home) ** 0.5
            d_en = dist2(c, {"x": eb[0], "y": eb[1]}) ** 0.5
            if d_own < 800 or d_own < d_en:
                rejected.append({"cmd": c, "why": "attack_move toward own base"})
                log("[filter] attack_move->own base dropped target=(%d,%d) "
                    "d_own=%.0f d_enemy=%.0f" % (c["x"], c["y"], d_own, d_en))
                continue
        kept.append(c)
    return kept


def combat_units(st):
    """Units that can fight (no workers/larva/eggs)."""
    if RACE == "terran":
        return [u for u in my_units(st)
                if u["type"] not in NON_COMBAT]
    return [u for u in my_units(st)
            if u["type"] not in (DRONE, OVERLORD, LARVA, EGG) and u["type"] < 130]


def _cam_ema(memory, x, y, alpha=0.25):
    """EMA of the camera *centre* so a single odd frame cannot shake the view.

    Only used for point targets (army centre / base); a tracked unit is read
    live by the bridge, which smooths it per frame instead.
    """
    e = memory.get("cam_ema")
    if e is None:
        e = {"x": float(x), "y": float(y)}
        memory["cam_ema"] = e
    else:
        e["x"] += (x - e["x"]) * alpha
        e["y"] += (y - e["y"]) * alpha
    return int(e["x"]), int(e["y"])


def pick_follow_target(st, memory, mode):
    """Return ("unit", index) or ("point", x, y) for the requested follow mode."""
    army = sorted(combat_units(st), key=lambda u: u["index"])
    bases = hives(st)
    home = bases[0] if bases else ((my_units(st) or [None])[0])

    def point(u):
        return ("point",) + _cam_ema(memory, u["x"], u["y"])

    if mode == "hero":
        # the first combat unit we ever fielded: stable shot, follows the fight
        hero = memory.get("hero_index")
        alive = [u for u in army if u["index"] == hero]
        if not alive:
            alive = army[:1]
            if alive:
                memory["hero_index"] = alive[0]["index"]
                memory["cam_ema"] = None
        if alive:
            return ("unit", alive[0]["index"])
        return point(home) if home else None

    if mode == "busy":
        # earliest-produced unit that is currently moving or attacking
        busy = [u for u in army
                if u.get("isMoving") or u["order"] not in IDLE_ORDERS]
        if busy:
            return ("unit", busy[0]["index"])
        if army:
            return ("unit", army[0]["index"])
        return point(home) if home else None

    # army: centre of the fighting force (EMA-smoothed)
    if army:
        cx = sum(u["x"] for u in army) // len(army)
        cy = sum(u["y"] for u in army) // len(army)
        return ("point",) + _cam_ema(memory, cx, cy)
    return point(home) if home else None


def camera_loop(link, memory, interval, stop):
    """Drive the camera from the host: the bridge does the per-frame easing."""
    last_log = 0.0
    last_cycle = time.time()
    while not stop.is_set():
        st = link.poll()
        if st and st.get("inGame"):
            cmds = []
            cu = memory.get("camera_unit")
            if cu is not None and time.time() < memory.get("camera_until", 0):
                cmds.append({"cmd": "screen", "mode": "unit", "index": cu})
                mode, idx = "builder", cu
            else:
                mode = memory.get("follow", "hero")
                if mode == "cycle":
                    if time.time() - last_cycle > 45:
                        last_cycle = time.time()
                        seq = ["hero", "busy", "army"]
                        cur = memory.get("cycle_at", 0)
                        mode = seq[cur % len(seq)]
                        memory["cycle_at"] = cur + 1
                        memory["cycle_mode"] = mode
                        memory["hero_index"] = None
                        memory["cam_ema"] = None
                        log("[camera] cycle -> %s" % mode)
                    else:
                        mode = memory.get("cycle_mode", "hero")
                memory["follow_mode"] = mode
                tgt = pick_follow_target(st, memory, mode)
                idx = None
                if tgt is None:
                    pass
                elif tgt[0] == "unit":
                    idx = tgt[1]
                    cmds.append({"cmd": "screen", "mode": "unit", "index": idx})
                else:
                    cmds.append({"cmd": "screen", "mode": "point",
                                 "x": tgt[1], "y": tgt[2]})
            if cmds:
                try:
                    link.send(cmds)
                except Exception:
                    pass
                now = time.time()
                if now - last_log > 2.0 or memory.get("cam_last_key") != (mode, idx):
                    memory["cam_last_key"] = (mode, idx)
                    last_log = now
                    log("[camera] t=%.1f frame=%s follow=%s unit=%s center=%s" % (
                        now - memory.get("t0", now), st.get("frame"), mode, idx,
                        (cmds[0].get("x"), cmds[0].get("y"))))
        stop.wait(interval)


def macro_loop(link, memory, interval, stop):
    """Run the build order on its own clock so LLM latency cannot stall it."""
    while not stop.is_set():
        st = link.poll()
        if st and st.get("inGame"):
            try:
                cmds = macro_commands(st, memory)
                if cmds:
                    for c in cmds:
                        if c["cmd"] == "train":
                            log("[macro-send] train unit=%d extra=%d" % (
                                c.get("unit", -1), c.get("extra", -1)))
                    link.send(cmds)
            except Exception as exc:
                log("[macro] %s: %s" % (type(exc).__name__, exc))
        stop.wait(interval)




# --------------------------------------------------------------------------
# LLM backends
# --------------------------------------------------------------------------
class LLM(object):
    def __init__(self, name, kind, fn, timeout):
        self.name, self.kind, self.fn, self.timeout = name, kind, fn, timeout
        self.history = []  # [(user_msg, assistant_msg), ...] for cross-round memory

    def ask(self, prompt):
        t0 = time.time()
        try:
            out = self.fn(prompt, self.timeout)
            if out:
                self.history.append((prompt, out))
                if len(self.history) > 20:  # keep last 20 rounds
                    self.history = self.history[-20:]
            return out, time.time() - t0, None
        except Exception as exc:
            return None, time.time() - t0, "%s: %s" % (type(exc).__name__, exc)


def run_cli(argv, prompt, timeout, history=None):
    # Prepend conversation history so the CLI LLM has cross-round memory
    if history:
        ctx = "\n".join(
            "User: %s\nAssistant: %s" % (u, a[:200]) for u, a in history[-6:]
        )
        prompt = "[Previous conversation]\n%s\n\n[Current]\n%s" % (ctx, prompt)
    p = subprocess.run(argv, input=prompt, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout, text=True)
    if p.returncode != 0:
        raise RuntimeError("exit %d: %s" % (p.returncode, p.stderr.strip()[-300:]))
    return p.stdout


class PersistentPi(object):
    """Keep one pi process alive across rounds so the model remembers the
    conversation.  A new process per round is a blank mind every 4 s.

    pi -p reads one prompt from stdin and prints one reply; we feed prompts
    one at a time and keep reading until the prompt's end marker appears.
    If the process dies we respawn it (the history is lost, but the game
    continues with a fresh mind instead of freezing).
    """

    def __init__(self, argv):
        self.argv = argv
        self.proc = None
        self.buf = ""
        self._start()

    def _start(self):
        self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True,
                                     bufsize=1)
        self.buf = ""
        log("[llm] persistent pi pid=%d" % self.proc.pid)

    def __call__(self, prompt, timeout):
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        marker = "___END___"
        try:
            self.proc.stdin.write(prompt + "\n" + marker + "\n")
            self.proc.stdin.flush()
            deadline = time.time() + timeout
            while time.time() < deadline:
                line = self.proc.stdout.readline()
                if not line:
                    break
                if marker in line:
                    break
                self.buf += line
            if not self.buf.strip():
                raise RuntimeError("pi returned empty")
            reply = self.buf.strip()
            self.buf = ""
            return reply
        except Exception as exc:
            log("[llm] persistent pi failed: %s" % exc)
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None
            raise

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


class TmuxLLM(object):
    """Multi-round LLM in a tmux session.

    Starts `pi -i` in a detached tmux pane, sends each round's prompt
    with `tmux send-keys`, reads the reply with `tmux capture-pane`.
    The process stays alive so the model sees the full conversation
    history — no HTTP, no per-round spawn.
    """

    def __init__(self, session="sc-llm", llm="pi", model=None):
        self.session = session
        self.llm = llm
        self.model = model
        self._start()
        # only prime a session we just created; an existing one (e.g. one
        # the human opened in a Terminal to watch) is already ready
        if not self._exists():
            self._prime()

    def _start(self):
        import subprocess as sp
        # reuse an existing session (e.g. one opened in a Terminal for the
        # human to watch the reasoning); only create a new one if missing
        try:
            sp.run(["tmux", "has-session", "-t", self.session],
                   capture_output=True, timeout=3)
            log("[llm] tmux session %s already exists, reusing" % self.session)
            return
        except Exception:
            pass
        cmd = [self.llm]
        if self.llm == "pi" and self.model:
            cmd += ["--model", self.model]
        if self.llm == "pi":
            cmd += ["--system-prompt", SYSTEM_PROMPT]
        shell_cmd = " ".join(cmd)
        sp.call(["tmux", "new-session", "-d", "-s", self.session, shell_cmd])
        log("[llm] tmux session %s started: %s" % (self.session, " ".join(cmd)))
        time.sleep(3)

    def _exists(self):
        import subprocess as sp
        try:
            sp.run(["tmux", "has-session", "-t", self.session],
                   capture_output=True, timeout=3)
            return True
        except Exception:
            return False

    def _prime(self):
        import subprocess as sp
        marker = "___READY___"
        sp.call(["tmux", "send-keys", "-t", self.session, "Reply with exactly: %s" % marker, "Enter"])
        deadline = time.time() + 30
        while time.time() < deadline:
            out = self._capture()
            if marker in out:
                log("[llm] tmux LLM primed OK")
                return
            time.sleep(1)
        log("[llm] tmux LLM prime timeout, continuing anyway")

    def _capture(self):
        # sc-llm is a TMUX session: capture-pane is the right tool.  The
        # old code ran `screen -S sc-llm -X hardcopy`, which fails with
        # "No screen session found" and left a stale empty
        # /tmp/sc_llm_screen.txt, so every extraction saw 0 chars.
        import subprocess as sp
        try:
            # -S -500: the pane holds the full conversation (55k+ tokens),
            # so the visible pane alone does not reach the newest reply
            # (measured 2026-12-06: JSON was 200+ lines above the visible
            # area without -S).
            r = sp.run(["tmux", "capture-pane", "-p", "-S", "-500",
                        "-t", self.session],
                       capture_output=True, text=True, timeout=5)
            return r.stdout or ""
        except Exception:
            return ""

    def _send(self, text):
        import subprocess as sp
        chunks = [text[i:i+400] for i in range(0, len(text), 400)]
        for c in chunks:
            sp.call(["tmux", "send-keys", "-t", self.session, c])
        sp.call(["tmux", "send-keys", "-t", self.session, "Enter"])

    def __call__(self, prompt, timeout):
        import subprocess as sp
        self._send(prompt)
        deadline = time.time() + timeout
        prev_lines = 0
        stable_count = 0
        t_start = time.time()
        while time.time() < deadline:
            out = self._capture()
            lines = out.strip().split("\n")
            if len(lines) == prev_lines:
                stable_count += 1
            else:
                stable_count = 0
            prev_lines = len(lines)
            # pi needs >=5 s to think + write; before that the extraction
            # grabs the echoed prompt text (which also contains {"idea":...})
            # instead of the reply (measured 2026-12-06).  After 5 s, require
            # 5x0.5 s of stability AND a reply that differs from the prompt.
            if time.time() - t_start > 5.0 and stable_count >= 5:
                resp = self._extract_response(prompt)
                if resp:
                    log("[llm] tmux reply (%d chars): %s" % (len(resp), resp[:120]))
                    return resp
            time.sleep(0.5)
        # timeout: return whatever we have
        resp = self._extract_response(prompt)
        log("[llm] tmux reply (%d chars): %s" % (len(resp), resp[:120]))
        return resp

    def _extract_response(self, prompt):
        # The reply is the LAST JSON object in the pane: find lines that
        # start with '{' (leading whitespace allowed), collect down to where
        # the brace depth returns to 0, so multi-line JSON (pi wraps long
        # replies) is captured whole, and keep only candidates that parse as
        # a real JSON object.  The old rfind('{')/rfind('}') approach grabbed
        # braces out of the echoed prompt text (the prompt itself contains
        # {"idea":...} examples, and tmux line-wrapping can put that example
        # at the start of its own line) and produced 0-char / garbage replies.
        out = self._capture()
        lines = out.split("\n")
        for start in range(len(lines) - 1, -1, -1):
            if not lines[start].lstrip().startswith("{"):
                continue
            parts = []
            depth = 0
            for i in range(start, len(lines)):
                parts.append(lines[i])
                for ch in lines[i]:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                if depth <= 0:
                    break
            if depth > 0:
                continue  # unbalanced braces: incomplete, try an earlier one
            text = "\n".join(parts).strip()
            # pi wraps long replies mid-string, so the collected text can
            # carry raw newlines INSIDE a JSON string literal (invalid
            # JSON): retry with newlines normalized to spaces.
            for cand in (text, text.replace("\n", " ")):
                try:
                    json.loads(cand)
                except Exception:
                    continue
                return cand
        return ""

    def close(self):
        import subprocess as sp
        sp.call(["tmux", "kill-session", "-t", self.session],
                stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        log("[llm] tmux session killed")


def pi_gateway():
    """magpie LAN gateway from pi's own config: no duplicated secrets, no env."""
    path = os.path.expanduser("~/.pi/agent/models.json")
    try:
        prov = json.load(open(path)).get("providers", {}).get("magpie", {})
        if prov.get("baseUrl") and prov.get("apiKey"):
            return prov["baseUrl"], prov["apiKey"]
    except Exception as exc:
        log("[llm] pi config unreadable: %s: %s" % (type(exc).__name__, exc))
    return None, None


def gateway_model(name):
    """magpie/group/bin (the pi id) -> group/bin (what the gateway expects)."""
    return name.split("/", 1)[1] if name.startswith("magpie/") else name


class KeepAliveHttp(object):
    """OpenAI-compatible chat/completions over one reused TCP connection.

    urllib opens a fresh socket per round; the gateway also drops idle
    connections. We hold a single HTTPConnection, and on any transport error
    close it and retry once on a new one so a stale socket never costs a round.
    """

    def __init__(self, base, key, model, temperature=0.2, history_max=12):
        u = urllib.parse.urlparse(base.rstrip("/") + "/chat/completions")
        self.host = u.hostname
        self.port = u.port or (443 if u.scheme == "https" else 80)
        self.tls = u.scheme == "https"
        self.path = u.path
        self.key, self.model, self.temperature = key, model, temperature
        self.conn = None
        self.reconnects = 0
        self.stats = {"reconnects": 0, "calls": 0, "http_errors": 0}
        self.history = []          # conversation memory: [(user, assistant), ...]
        self.history_max = history_max

    def _reset(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
        self.stats["reconnects"] += 1

    def _open(self, timeout):
        cls = http.client.HTTPSConnection if self.tls else http.client.HTTPConnection
        self.conn = cls(self.host, self.port, timeout=timeout)

    def __call__(self, prompt, timeout):
        # conversation history: the model sees what it decided last round and
        # why, so its strategy is continuous instead of restarting every 4 s.
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
        for u, a in self.history[-self.history_max:]:
            msgs.append({"role": "user", "content": u})
            msgs.append({"role": "assistant", "content": a})
        msgs.append({"role": "user", "content": prompt})
        body = json.dumps({
            "model": self.model,
            "messages": msgs,
            "temperature": self.temperature,
        })
        head = {"Content-Type": "application/json",
                "Authorization": "Bearer " + self.key,
                "Connection": "keep-alive",
                "Accept-Encoding": "identity"}
        # --llm-timeout must mean wall clock like it does for the CLI backends:
        # a per-recv socket timeout lets a slow trickle run 2x the budget.
        deadline = time.monotonic() + timeout
        last = None

        def arm():
            """Give the socket exactly what is left of the round's budget."""
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("round budget %.0fs spent" % timeout)
            if self.conn is not None and self.conn.sock is not None:
                self.conn.sock.settimeout(left)

        for attempt in range(2):
            if self.conn is None:
                self._open(timeout)
            try:
                arm()
                self.conn.request("POST", self.path, body=body, headers=head)
                arm()
                r = self.conn.getresponse()
                arm()
                raw = r.read()
                if r.status >= 500:
                    self.stats["http_errors"] += 1
                    raise RuntimeError("gateway %d: %s" % (r.status, raw[:200]))
                if r.status != 200:
                    self.stats["http_errors"] += 1
                    raise RuntimeError("HTTP %d: %s" % (r.status, raw[:200]))
                self.stats["calls"] += 1
                reply = json.loads(raw.decode())["choices"][0]["message"]["content"]
                self.history.append((prompt, reply))
                return reply
            except (OSError, http.client.HTTPException, ValueError) as exc:
                # transport-level: the socket is dead, rebuild it and try once,
                # but only if there is enough budget left to be worth it
                last = exc
                self._reset()
                if deadline - time.monotonic() < 2.0:
                    break
        raise RuntimeError("%s: %s (%.1fs of %.0fs budget)"
                           % (type(last).__name__, last,
                              timeout - max(0.0, deadline - time.monotonic()), timeout))


def http_backend(base, key, model, timeout):
    return KeepAliveHttp(base, key, model)


def cli_candidates(model=None):
    """Non-interactive CLI shapes, most convenient first.

    `model` only pins the pi CLI (its argv is the one we control end to end);
    the other CLIs take their model from their own config.
    """
    pi = ["pi", "-p", "-nt", "--no-session"]
    if model:
        pi += ["--model", model]
    pi += ["--system-prompt", SYSTEM_PROMPT]
    return [
        ("pi", pi),
        ("claude", ["claude", "-p", "-"]),
        ("codex", ["codex", "exec", "--skip-git-repo-check", "-"]),
        ("opencode", ["opencode", "run"]),
    ]


def detect_llm(args):
    """Direct keep-alive HTTP (default) -> local pi CLI -> remote CLI over ssh."""
    if args.llm == "rules":
        return None
    if args.llm == "tmux":
        ask = TmuxLLM(llm="pi", model=args.llm_model)
        return LLM("tmux:pi", "tmux", ask, args.llm_timeout)
    if args.llm in ("auto", "http"):
        base = args.http_base or os.environ.get("OPENAI_BASE_URL")
        key = args.http_key or os.environ.get("OPENAI_API_KEY")
        if not (base and key):
            g_base, g_key = pi_gateway()
            base, key = base or g_base, key or g_key
        model = gateway_model(args.llm_model)
        if base and key:
            ask = http_backend(base, key, model, args.llm_timeout)
            try:
                t0 = time.time()
                out = ask("Reply with exactly: "
                          "{\"idea\":\"待命\",\"cmds\":[{\"cmd\":\"noop\"}]}", 30)
                if "noop" in out:
                    log("[llm] keep-alive HTTP %s model=%s OK (handshake %.1fs)"
                        % (base, model, time.time() - t0))
                    return LLM("http:%s" % model, "http", ask, args.llm_timeout)
                log("[llm] http handshake odd reply: %r" % (out or "")[:80])
            except Exception as exc:
                log("[llm] http backend failed: %s" % exc)
        else:
            log("[llm] no HTTP base/key (pi config unreadable?) -> trying CLIs")
    if args.llm in ("auto", "cli"):
        for name, argv in cli_candidates(args.llm_model):
            if not shutil.which(argv[0]):
                continue
            try:
                out = run_cli(argv, "Reply with exactly: [{\"cmd\":\"noop\"}]", 60)
                if "noop" in out:
                    label = name + ("@" + args.llm_model if name == "pi" and args.llm_model else "")
                    log("[llm] local CLI %s OK" % label)
                    if name == "pi":
                        # persistent process: the model keeps the conversation
                        # alive across rounds instead of restarting every tick
                        pers = PersistentPi(argv)
                        return LLM("cli:%s (persistent)" % label, "cli",
                                   pers, args.llm_timeout)
                    else:
                        return LLM("cli:%s" % label, "cli",
                                   lambda p, t, a=argv: run_cli(a, p, t), args.llm_timeout)
            except Exception as exc:
                log("[llm] local CLI %s failed: %s" % (name, exc))
    if args.llm in ("auto", "ssh") and args.ssh_host:
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
               "-o", "ConnectTimeout=5",
               args.ssh_host, "pi -p -nt --no-session --system-prompt " +
               shell_quote(SYSTEM_PROMPT)]
        try:
            out = run_cli(ssh, "Reply with exactly: [{\"cmd\":\"noop\"}]", 60)
            if "noop" in out:
                log("[llm] remote CLI pi over ssh %s OK" % args.ssh_host)
                return LLM("ssh:%s pi" % args.ssh_host, "ssh",
                           lambda p, t: run_cli(ssh, p, t), args.llm_timeout)
        except Exception as exc:
            log("[llm] remote ssh backend failed: %s" % exc)
    return None


def shell_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def _balanced_object(text, start):
    """Return the JSON object starting at text[start] == '{', or None."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def parse_llm_reply(text):
    """Split a model reply into (commands, idea, next_delay).

    2026-12-04: the subtitle "想法" used to be a template ("推进「刺蛇塔」，但缺气")
    because the reply was an array and llm_intent() only fired when the model
    ignored JSON.  Now the model answers {"idea":..., "cmds":[...]} and the
    idea is its own one-phrase reasoning.  A bare array (old format) is still
    accepted so an older checkpoint cannot break the loop.

    2026-12-06: "next" (seconds until the next decision round) lets the model
    schedule itself — "keep mining, decide again in 20s" beats re-deciding
    every 4s on an unchanged world.
    """
    if not text:
        return [], None, None
    txt = re.sub(r"```(?:json)?", "", text.strip())
    idea = None
    cmds = []
    next_delay = None
    for m in re.finditer(r"\{", txt):
        blob = _balanced_object(txt, m.start())
        if not blob:
            continue
        try:
            obj = json.loads(blob)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if not any(k in obj for k in ("cmds", "commands", "idea", "cmd")):
            continue
        if "idea" in obj and isinstance(obj["idea"], str):
            idea = " ".join(obj["idea"].split())
        for key in ("cmds", "commands"):
            if isinstance(obj.get(key), list):
                cmds = obj[key]
                break
        else:
            if "cmd" in obj:
                cmds = [obj]
        if "next" in obj and isinstance(obj["next"], (int, float)) and obj["next"] > 0:
            next_delay = min(float(obj["next"]), 120.0)
        if idea or cmds:
            break
    if not cmds and not idea:
        cmds = parse_json_commands(txt)
    return cmds, idea, next_delay


def parse_json_commands(text):
    """Pull the first JSON array out of a model reply."""
    if not text:
        return []
    text = re.sub(r"```(?:json)?", "", text.strip())
    m = re.search(r"\[.*?\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:
        return []
    return data if isinstance(data, list) else []


# --------------------------------------------------------------------------
# bridge link
# --------------------------------------------------------------------------
class Link(object):
    """TCP server for the XP bridge. A reader thread drains the socket all the
    time, so a slow LLM call never applies back-pressure to the guest (the
    bridge's socket is non-blocking and dies on WOULDBLOCK)."""

    def __init__(self, port):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", port))
        self.srv.listen(1)
        log("[link] listening on 0.0.0.0:%d" % port)
        self.conn = None
        self.latest = None
        self.latest_t = 0.0
        self.lines = 0
        self.dead = None
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.thread = None
        self.events = []  # {"event": "game_end"/"game_start", ...}

    def accept(self, timeout=300):
        self.srv.settimeout(timeout)
        self.conn, addr = self.srv.accept()
        self.conn.settimeout(1.0)
        log("[link] bridge connected from %s:%d" % addr)
        self.thread = threading.Thread(target=self._read_loop, daemon=True)
        self.thread.start()

    def _read_loop(self):
        buf = b""
        while True:
            try:
                chunk = self.conn.recv(1 << 20)
            except socket.timeout:
                continue
            except Exception as exc:
                self.dead = "%s: %s" % (type(exc).__name__, exc)
                return
            if not chunk:
                self.dead = "bridge closed the socket"
                return
            buf += chunk
            newest = None
            n = 0
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    newest = json.loads(line.decode())
                    n += 1
                except Exception:
                    pass
            if newest is not None:
                with self.lock:
                    if isinstance(newest, dict) and newest.get("event"):
                        self.events.append(newest)
                    else:
                        self.latest = newest
                        self.latest_t = time.time()
                    self.lines += n

    def poll(self):
        """Newest state seen so far (never blocks)."""
        with self.lock:
            return self.latest

    def poll_event(self):
        """Pop the next event (game_end / game_start), or None."""
        with self.lock:
            if self.events:
                return self.events.pop(0)
            return None

    def age(self):
        with self.lock:
            return time.time() - self.latest_t if self.latest_t else 1e9

    def send(self, cmds):
        if not cmds:
            return
        payload = "".join(json.dumps(c) + "\n" for c in cmds)
        with self.send_lock:
            self.conn.sendall(payload.encode())


def send_flags(link):
    link.send([{"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_USER_INPUT},
               {"cmd": "command", "type": ENABLE_FLAG, "value1": FLAG_COMPLETE_MAP}])
    log("[link] EnableFlag(UserInput)+EnableFlag(CompleteMapInformation)")


def wait_in_game(link, limit=240, click_xy=None):
    """Wait until frameCount advances.

    In single player the Tips dialog is shown *before* the first frame, and
    while it is up BWAPI never gets a greeting: there is no state to react to,
    so the click has to run on wall clock from the very first second (this is
    exactly why a solo run sat at frame=0 forever on 2026-12-04).
    """
    st, t0 = None, time.time()
    last_click = 0.0
    last_enter = 0.0
    last_title_click = 0.0
    # The loading screen takes 60-100 s; clicking during it is wasted
    # input (the buttons are not rendered yet).  Wait 30 s before any
    # input, then start walking the title screen.
    time.sleep(30)
    t0 = time.time()
    while time.time() - t0 < limit:
        s = link.poll()
        if s:
            st = s
        if st and st.get("inGame") and st.get("frame", 0) > 0:
            return st
        now = time.time()
        # The title screen comes FIRST and only reacts to Enter (clicking the
        # tips-dialog coordinate does nothing there); the tips dialog then
        # reacts to Enter or the click.  Pressing Enter every 5 s walks
        # through both screens automatically (2026-12-06: manual Enter
        # pressing wasted ~50 s per run).
        if now - last_enter > 5.0:
            subprocess.call([sys.executable, INPUT_PY, "key", "enter"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
            last_enter = now
            log("[wait] Enter pressed frame=%s" % (
                st.get("frame") if st else None))
        if click_xy and now - last_click > 3.0:
            subprocess.call([sys.executable, INPUT_PY, "click",
                             str(click_xy[0]), str(click_xy[1])],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
            last_click = now
            log("[wait] click %s frame=%s" % (
                click_xy, st.get("frame") if st else None))
        # the title screen itself only reacts to a click on "Single Player"
        # (300,462) — Enter alone does nothing there (measured 2026-12-06)
        if now - last_title_click > 4.0:
            subprocess.call([sys.executable, INPUT_PY, "click", "300", "462"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
            last_title_click = now
            log("[wait] click Single Player (300,462) frame=%s" % (
                st.get("frame") if st else None))
        if st and st.get("inGame"):
            return st
        if link.dead:
            log("[link] DEAD while waiting for the match: %s" % link.dead)
            return None
        time.sleep(0.05)
    return None


def dismiss_tips(link, st, click_xy):
    for _ in range(3):
        if st and st.get("frame", 0) > 0:
            return st
        x, y = click_xy
        subprocess.call([sys.executable, INPUT_PY, "click", str(x), str(y)])
        time.sleep(1.5)
        s = link.poll()
        if s:
            st = s
    t0 = time.time()
    last_click = time.time()
    while time.time() - t0 < 60:
        s = link.poll()
        if s:
            if s.get("frame", 0) > (st or {}).get("frame", 0):
                return s
            st = s
        if time.time() - last_click > 3.0:
            # the dialog may not have been on screen yet when we first clicked
            subprocess.call([sys.executable, INPUT_PY, "click",
                             str(click_xy[0]), str(click_xy[1])])
            last_click = time.time()
        time.sleep(0.1)
    return st


# --------------------------------------------------------------------------
# main loop
# --------------------------------------------------------------------------
def _restart_from_menu(link):
    """Walk the game back to the menu and start a new game.

    2026-12-06: the user wants the game loaded ONCE — after a game ends
    we go back to the title screen and start a new match from there,
    instead of killing StarCraft.exe and reloading everything (~40 s).
    The bridge stays alive; it will find the new game instance in the
    shared-memory table when BWAPI creates one.
    """
    import subprocess as sp
    log("[restart] sending Enter to exit to menu...")
    for _ in range(3):
        sp.call([sys.executable, INPUT_PY, "key", "enter"],
                stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        time.sleep(3)
    # click Single Player to start a new game
    log("[restart] clicking Single Player (300,462)...")
    for _ in range(5):
        sp.call([sys.executable, INPUT_PY, "click", "300", "462"],
                stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        time.sleep(4)
    # wait for the game to actually start (frame > 0)
    log("[restart] waiting for new game...")
    t0 = time.time()
    while time.time() - t0 < 120:
        s = link.poll()
        if s and s.get("inGame") and s.get("frame", 0) > 0:
            log("[restart] new game started frame=%d" % s["frame"])
            return True
        time.sleep(2)
    log("[restart] timeout waiting for new game")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", type=int, choices=(1, 2), default=1,
                    help="which SC-XP instance this agent drives")
    ap.add_argument("--port", type=int, default=None,
                    help="listen port (default: 2018 + --instance)")
    ap.add_argument("--seconds", type=float, default=180.0, help="total run time")
    ap.add_argument("--interval", type=float, default=4.0, help="seconds per round")
    ap.add_argument("--max-cmds", type=int, default=5)
    ap.add_argument("--llm", default="auto",
                    choices=["auto", "http", "cli", "ssh", "tmux", "rules"],
                    help="auto = keep-alive HTTP, then local pi CLI, then ssh; "
                         "tmux = multi-round LLM in a tmux session")
    ap.add_argument("--llm-timeout", type=float, default=25.0)
    ap.add_argument("--llm-model", default="magpie/group/bin",
                    help="pi CLI id; the HTTP backend strips the 'magpie/' prefix")
    ap.add_argument("--http-base", default="",
                    help="OpenAI-compatible base ('' = pi config's magpie baseUrl)")
    ap.add_argument("--http-key", default="",
                    help=" bearer key ('' = pi config's magpie apiKey)")
    ap.add_argument("--ssh-host", default="liuzhuo@10.0.0.11",
                    help="host with a non-interactive LLM CLI ('' to disable)")
    ap.add_argument("--assist-mining", type=int, default=12,
                    help="safety net: keep at least N drones mining (0 = off)")
    ap.add_argument("--camera-interval", type=float, default=0.5,
                    help="seconds between camera target updates (0 = off)")
    ap.add_argument("--follow", default="hero",
                    choices=["hero", "busy", "army", "cycle"],
                    help="camera subject: hero=first combat unit, busy=earliest "
                         "unit that is moving/attacking, army=centre of the force, "
                         "cycle=rotate the three every 45s")
    ap.add_argument("--no-macro", action="store_true",
                    help="disable the deterministic build-order layer")
    ap.add_argument("--build-order", default="hydra",
                    choices=sorted(BUILD_ORDERS),
                    help="which build order the macro layer walks")
    ap.add_argument("--attack-min", type=int, default=10,
                    help="wait for this many army units before pushing out")
    ap.add_argument("--race", default="zerg", choices=["zerg", "terran"],
                    help="which race to play (zerg or terran)")
    ap.add_argument("--macro-interval", type=float, default=2.0,
                    help="seconds between build-order ticks")
    ap.add_argument("--click", default="196,262", help="tips dialog button, '' skips")
    ap.add_argument("--log-dir", default=LOG_DIR)
    args = ap.parse_args()

    global INSTANCE, RACE
    INSTANCE = args.instance
    RACE = args.race
    # recompute race-specific constants now that RACE is known
    if RACE == "terran":
        globals()['ARMY_TYPES'] = (MARINE, FIREBAT, VULTURE, GOLIATH, MEDIC)
        globals()['WORKER'] = SCV
        globals()['NON_COMBAT'] = (SCV,)
        globals()['GAS_BUILDING'] = REFINERY
        globals()['BASE_TYPES_SET'] = (COMMAND_CENTER,)
    else:
        globals()['ARMY_TYPES'] = (ZERGLING, HYDRALISK, MUTALISK)
        globals()['WORKER'] = DRONE
        globals()['NON_COMBAT'] = (DRONE, OVERLORD, LARVA, EGG)
        globals()['GAS_BUILDING'] = EXTRACTOR
        globals()['BASE_TYPES_SET'] = HIVES
    if args.port is None:
        args.port = 2018 + args.instance
    if args.log_dir == LOG_DIR:
        args.log_dir = os.path.join(LOG_DIR, "i%d" % args.instance)
    os.makedirs(args.log_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    log_path = os.path.join(args.log_dir, "agent-%s.jsonl" % ts)
    sum_path = os.path.join(args.log_dir, "agent-%s.summary.json" % ts)
    lf = open(log_path, "w")

    llm = detect_llm(args)
    if llm is None:
        log("[llm] no backend available -> rules mode only")
    else:
        log("[llm] using %s (timeout %.0fs)" % (llm.name, args.llm_timeout))

    link = Link(args.port)
    link.accept()
    st = link.poll() or wait_in_game(link, 30)
    if not link.dead:
        try:
            send_flags(link)
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            log("[link] send_flags failed (%s), will retry after game starts" % exc)
    click_xy = None
    if args.click:
        a, b = args.click.split(",")
        click_xy = (int(a), int(b))
    st = wait_in_game(link, 240, click_xy)
    if st is None:
        log("[fatal] never reached inGame")
        return 1
    log("[game] IN_GAME %s" % json.dumps(state_brief(st)))
    if args.click:
        x, y = [int(v) for v in args.click.split(",")]
        st = dismiss_tips(link, st, (x, y))
    log("[game] RUNNING %s" % json.dumps(state_brief(st)))

    memory = {"recent": [], "overlord_pending": False, "pending": [],
              "pool_try": 0, "last_attack": 0.0, "expand_try": 0,
              "last_expand": 0.0, "last_distribute": 0.0,
              "camera_unit": None, "camera_until": 0.0,
              "follow": args.follow, "t0": time.time(),
              "hero_index": None, "cam_ema": None,
              "build_order": args.build_order, "attack_min": args.attack_min,
              "built": set()}

    # strategy log: one plain-language line per decision round, also used for
    # the burned-in subtitles.  The first line carries the wall-clock anchor.
    strat_path = os.path.join(args.log_dir, "strategy-%s.log" % ts)
    sf = open(strat_path, "w")

    # experience.md: lessons from previous games, injected into the LLM prompt
    # so the model starts with awareness of past failures instead of learning
    # the same mistakes every match.
    exp_dir = os.path.join(HERE, "experience")
    os.makedirs(exp_dir, exist_ok=True)
    exp_path = os.path.join(exp_dir, "experience.md")
    experience = ""
    if os.path.exists(exp_path):
        try:
            with open(exp_path, "r") as ef:
                experience = ef.read().strip()
        except Exception:
            pass
    sf.write("# start %.3f host=%s instance=%d follow=%s order=%s\n" % (
        time.time(), socket.gethostname(), args.instance, args.follow,
        args.build_order))
    sf.flush()
    log("[strategy] %s" % strat_path)

    tracker = CombatTracker()
    combat_path = os.path.join(args.log_dir, "combat-%s.json" % ts)
    cam_stop = threading.Event()
    if args.camera_interval > 0:
        threading.Thread(target=camera_loop,
                         args=(link, memory, args.camera_interval, cam_stop),
                         daemon=True).start()
        log("[camera] follow=%s, target update every %.1fs (bridge eases per frame)"
            % (args.follow, args.camera_interval))
    if not args.no_macro:
        threading.Thread(target=macro_loop,
                         args=(link, memory, args.macro_interval, cam_stop),
                         daemon=True).start()
        log("[macro] build order every %.1fs (%s, attack at %d units)" % (
            args.macro_interval, args.build_order, args.attack_min))
    threading.Thread(target=tracker_loop, args=(link, tracker, cam_stop),
                     daemon=True).start()
    fails = 0
    rounds = 0
    series = []
    fallback = False
    t_start = time.time()
    next_round = t_start + 1.0
    # state-driven decisions: the LLM only runs when the world actually
    # changed (resources crossed a threshold, supply grew, combat started)
    # instead of every --interval seconds.  The macro layer keeps ticking
    # on its own deterministic clock, so nothing stalls while the model idles.
    last_sig = None
    next_llm_at = 0.0

    while time.time() - t_start < args.seconds:
        if link.dead:
            log("[link] DEAD after %d rounds: %s" % (rounds, link.dead))
            break
        # handle bridge events (game_end / game_start)
        ev = link.poll_event()
        if ev:
            if ev.get("event") == "game_end":
                log("[event] game %s ended" % ev.get("game"))
                # reset for the next game
                memory["done"] = set()
                memory["stage"] = ""
                memory["blocked"] = ""
                memory["_dead_since"] = 0
                memory["_prev_foes"] = 0
                memory["_min_bucket"] = -1
                memory["_army_bucket"] = -1
                memory["_supply_full"] = False
                memory["_nuke_warned"] = False
                memory["_prev_larva"] = 0
                memory["_gas_bucket"] = -1
                memory["pending"] = []
                last_sig = None
                next_llm_at = 0.0
                rounds = 0
                combat["kills"] = 0
                combat["losses"] = 0
                combat["by_kill"] = {}
                combat["by_loss"] = {}
                # send inputs to go back to menu and start a new game
                log("[event] sending restart inputs...")
                for _ in range(3):
                    subprocess.call([sys.executable, INPUT_PY, "key", "enter"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(3)
                for _ in range(5):
                    subprocess.call([sys.executable, INPUT_PY, "click", "300", "462"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(4)
                log("[event] restart inputs sent, waiting for game_start...")
            elif ev.get("event") == "game_start":
                log("[event] game %s started" % ev.get("game"))
                # reset per-game state: done steps, build attempts, etc.
                memory["done"] = set()
                memory["build_try"] = None
                memory["pending_build"] = None
                memory["last_attack"] = 0
                memory["last_expand"] = 0
                memory["supply_depot_until"] = 0
                memory["_expand_seen"] = 0
                memory["expand_try"] = 0
                memory["built"] = set()
                memory["stage"] = ""
                memory["next_step"] = ""
                memory["blocked"] = ""
                log("[event] memory reset for new game")
                # inject experience for the new game
                if memory.get("experience_text"):
                    pass  # already in memory
        s = link.poll()
        if s is not None:
            st = s
        if not st or not st.get("inGame"):
            time.sleep(0.05)
            continue
        if time.time() < next_round:
            time.sleep(0.05)
            continue
        next_round = time.time() + args.interval
        rounds += 1

        # world-state signature: what the LLM actually needs to react to.
        # Coarse buckets (50 minerals / 25 gas) mean a small harvest tick
        # does not wake the model, but crossing a build threshold, supply
        # growth, enemy contact or a stage change does.
        p_now = my_player(st)
        army_now = len([u for u in my_units(st)
                        if u["type"] in ARMY_TYPES])
        foes_now = len([u for u in st.get("units", [])
                        if u["player"] != st["self"]
                        and u["type"] not in MINERAL_TYPES and u["type"] != 188])
        sig = (p_now.get("minerals", 0) // 50, p_now.get("gas", 0) // 25,
               p_now.get("supplyUsed", 0), army_now, foes_now,
               memory.get("stage", ""))

        # ---- world-driven events: force an LLM round when something
        #      important happens, regardless of the signature or next_llm_at
        event = None
        sup_used = p_now.get("supplyUsed", 0)
        sup_total = p_now.get("supplyTotal", 0)
        # 1) enemy attack: visible enemy units appeared or grew sharply
        prev_foes = memory.get("_prev_foes", 0)
        if foes_now > 0 and foes_now != prev_foes:
            event = "ENEMY: %d visible (was %d)" % (foes_now, prev_foes)
        memory["_prev_foes"] = foes_now
        # 2) mineral milestone: crossed a 200-mineral boundary
        min_bucket = p_now.get("minerals", 0) // 200
        if min_bucket != memory.get("_min_bucket", -1):
            if memory.get("_min_bucket", -1) >= 0:
                event = event or "MINERALS: crossed %d" % (min_bucket * 200)
            memory["_min_bucket"] = min_bucket
        # 3) army milestone: crossed a 5-unit boundary (5, 10, 15, 20...)
        army_bucket = army_now // 5
        if army_bucket != memory.get("_army_bucket", -1):
            if memory.get("_army_bucket", -1) >= 0 and army_now > 0:
                event = event or "ARMY: reached %d units" % army_now
            memory["_army_bucket"] = army_bucket
        # 4) supply full: population cap reached — must make overlord
        was_full = memory.get("_supply_full", False)
        is_full = sup_total > 0 and sup_used >= sup_total
        if is_full and not was_full:
            event = event or "SUPPLY FULL: %d/%d — make overlord!" % (sup_used, sup_total)
        elif not is_full and was_full:
            event = event or "SUPPLY OPENED: %d/%d — train army" % (sup_used, sup_total)
        memory["_supply_full"] = is_full
        # 5) nuke threat: enemy overlords moving toward our base
        enemy_ol = [u for u in st.get("units", [])
                    if u["player"] != st["self"] and u["type"] == OVERLORD]
        if enemy_ol and not memory.get("_nuke_warned", False):
            # overlords near our base = possible nuke delivery
            our_base = hives(st)
            if our_base:
                bx, by = our_base[0]["x"], our_base[0]["y"]
                close_ol = [u for u in enemy_ol
                           if ((u["x"] - bx) ** 2 + (u["y"] - by) ** 2) ** 0.5 < 600]
                if close_ol:
                    event = event or "NUKE: %d enemy overlords near base!" % len(close_ol)
                    memory["_nuke_warned"] = True
        elif not enemy_ol:
            memory["_nuke_warned"] = False
        # 6) larvae available: free larvae to spend
        larva_now = len(larvas(st))
        if larva_now > 0 and larva_now != memory.get("_prev_larva", 0):
            event = event or "LARVAE: %d available" % larva_now
        memory["_prev_larva"] = larva_now
        # 7) gas milestone: crossed a 100-gas boundary
        gas_bucket = p_now.get("gas", 0) // 100
        if gas_bucket != memory.get("_gas_bucket", -1):
            if memory.get("_gas_bucket", -1) >= 0:
                event = event or "GAS: crossed %d" % (gas_bucket * 100)
            memory["_gas_bucket"] = gas_bucket
        if event:
            log("[event] %s -> forcing LLM round" % event)
            next_llm_at = 0.0  # bypass the model's self-scheduled delay

        if sig == last_sig and time.time() < next_llm_at:
            # nothing the model must react to yet: skip this round
            continue
        last_sig = sig

        t_round = time.time() - t_start

        # game lost: no drones and no army for 30s means we cannot recover
        dr_now = len(drones(st))
        army_now = len([u for u in my_units(st)
                        if u["type"] in ARMY_TYPES])
        if dr_now == 0 and army_now == 0:
            memory["_dead_since"] = memory.get("_dead_since", 0) or t_round
            if t_round - memory["_dead_since"] > 30:
                log("[game] LOST: no drones, no army for 30s -> restarting from menu")
                # restart from menu (don't kill the game); experience is
                # saved once at the end of the last game
                restarts = memory.get("_restarts", 0) + 1
                if restarts > 5:
                    log("[game] too many restarts (%d), giving up" % restarts)
                    break
                memory["_restarts"] = restarts
                log("[game] restart #%d from menu..." % restarts)
                ok = _restart_from_menu(link)
                if not ok:
                    log("[game] restart failed, exiting")
                    break
                # reset game state for the new game
                memory["done"] = set()
                memory["stage"] = ""
                memory["blocked"] = ""
                memory["_dead_since"] = 0
                memory["_prev_foes"] = 0
                memory["_min_bucket"] = -1
                memory["_army_bucket"] = -1
                memory["_supply_full"] = False
                memory["_nuke_warned"] = False
                memory["_prev_larva"] = 0
                memory["_gas_bucket"] = -1
                memory["pending"] = []
                last_sig = None
                next_llm_at = 0.0
                log("[game] restart ok, continuing")
                continue
        else:
            memory["_dead_since"] = 0

        # ---- 1. verify what the previous round asked for
        effect = []
        for c in memory["pending"]:
            u = [x for x in st.get("units", []) if x["index"] == c.get("unit")]
            if not u:
                effect.append("%s(%s): unit gone" % (c["cmd"], c.get("unit")))
            elif c["cmd"] == "gather":
                effect.append("gather(%s) order=%d" % (c.get("unit"), u[0]["order"]))
            elif c["cmd"] == "move":
                effect.append("move(%s) at (%d,%d)" % (c.get("unit"), u[0]["x"], u[0]["y"]))
            elif c["cmd"] == "train":
                effect.append("train(type=%s) pending" % c.get("extra"))
        memory["pending"] = []
        if my_player(st).get("supplyUsed", 0) > 8 and memory["overlord_pending"]:
            memory["overlord_pending"] = False

        # ---- 2. decide
        raw_text, llm_sec, llm_err, prompt = None, None, None, None
        reply_idea = None
        proposed, rejected, source = [], [], "llm"
        if llm is not None and not fallback:
            prompt = prompt_state(st, memory)
            # Inject experience lessons at the start of each game
            if rounds == 0 and memory.get("experience_text"):
                prompt = memory["experience_text"] + "\n\n" + prompt
            raw_text, llm_sec, llm_err = llm.ask(prompt)
            # Sync history to HTTP backend
            if llm.kind == "http" and llm.fn is not None:
                llm.fn.history = llm.history
            # the world moved on while the model was thinking: re-read and
            # validate against the newest snapshot before touching anything
            fresh = link.poll()
            if fresh is not None:
                st = fresh
            if llm_err is None:
                fails = 0
                reply_cmds, reply_idea, reply_next = parse_llm_reply(raw_text)
                if reply_next is not None:
                    next_llm_at = time.time() + reply_next
                for item in reply_cmds:
                    ok, why = validate(item, st)
                    if ok is None:
                        rejected.append({"cmd": item, "why": why})
                    elif ok["cmd"] == "build" and not args.no_macro:
                        rejected.append({"cmd": item,
                                         "why": "the macro layer owns building"})
                    elif ok["cmd"] != "noop":
                        proposed.append(ok)
            else:
                fails += 1
                log("[llm] round %d failed (%.1fs) %s" % (rounds, llm_sec, llm_err))
                if fails >= 3:
                    fallback = True
                    log("[fallback] 3 consecutive LLM failures -> rules mode")
        if llm is None or fallback or (llm_err is not None and not proposed):
            source = "rules"
            proposed = rules_commands(st, memory)
        else:
            # Always run macro layer (defense, mining assist) alongside LLM —
            # defense must trigger even while the LLM is thinking.
            macro_cmds = rules_commands(st, memory)
            existing = {(c["cmd"], c.get("unit")) for c in proposed}
            for c in macro_cmds:
                key = (c["cmd"], c.get("unit"))
                if key not in existing:
                    proposed.append(c)
                    existing.add(key)
        proposed = dedupe(proposed)
        reserved = reserved_units(memory)
        if reserved:
            keep = []
            for c in proposed:
                if c.get("unit") in reserved and c["cmd"] in (
                        "gather", "move", "return_cargo", "attack_move", "train"):
                    rejected.append({"cmd": c, "why": "unit is on build duty"})
                    continue
                keep.append(c)
            proposed = keep
        # Secondary check: reject gather for units whose order is not
        # mining/idle (they are walking to a build site or building).
        # The validate() check uses the order at validation time, but the
        # order can change between validation and execution (race condition).
        if RACE == "terran":
            keep = []
            for c in proposed:
                if c["cmd"] == "gather":
                    u = [x for x in st.get("units", [])
                         if x["index"] == c.get("unit")]
                    if u and u[0].get("order", 0) not in (0, 3):
                        rejected.append({"cmd": c,
                                         "why": "SCV %d busy (order %d), not mining" % (
                                             c.get("unit"), u[0].get("order", 0))})
                        continue
                keep.append(c)
            proposed = keep
        if not args.no_macro and memory.get("last_attack"):
            # after the macro layer has committed to an attack, the LLM may not
            # pull the army back toward home
            proposed = filter_attack_targets(proposed, st, rejected)
        if not args.no_macro and memory.get("build_order") == "1v2":
            # 1v2: block LLM attack_move when army is too small — sending 4
            # lings/hydras at two computer bases is suicide and leaves home
            # undefended.  Only the macro push (army >= attack_min) may attack.
            army_now = len([u for u in my_units(st)
                            if u["type"] in ARMY_TYPES])
            amin = memory.get("attack_min", 10)
            if 0 < army_now < amin:
                kept = []
                for c in proposed:
                    if c["cmd"] == "attack_move":
                        rejected.append({"cmd": c,
                                         "why": "1v2: army %d < attack_min %d" % (
                                             army_now, amin)})
                        log("[filter] 1v2 attack_move dropped army=%d<%d" % (
                            army_now, amin))
                    else:
                        kept.append(c)
                proposed = kept
        if not args.no_macro:
            my = my_units(st)
            if not any(u["type"] == SPAWNING_POOL for u in my) \
                    and not any(u["type"] == EGG for u in my) \
                    and my_player(st).get("minerals", 0) < 150:
                # hold the pool fund: no LLM unit spending until 100 minerals
                held = [c for c in proposed if c["cmd"] == "train"]
                proposed = [c for c in proposed if c["cmd"] != "train"]
                for c in held:
                    rejected.append({"cmd": c,
                                     "why": "held minerals for the Spawning Pool"})
        assist_cmds = []
        if args.assist_mining:
            gas_ids = set(memory.get("gas_hint", {}))
            assist_cmds = assist(st, proposed, args.assist_mining, reserved,
                                 gas_ids)
            while len(proposed) + len(assist_cmds) > args.max_cmds and proposed:
                dropped = proposed.pop()
                rejected.append({"cmd": dropped, "why": "dropped for the mining safety net"})
        if len(proposed) > args.max_cmds:
            for c in proposed[args.max_cmds:]:
                rejected.append({"cmd": c, "why": "over the %d command cap" % args.max_cmds})
            proposed = proposed[:args.max_cmds]
        assist_cmds = assist_cmds[:max(0, args.max_cmds - len(proposed))]
        supply_cmds = []
        if args.assist_mining:
            supply_cmds = assist_supply(st, proposed + assist_cmds)
            while len(proposed) + len(assist_cmds) + len(supply_cmds) > args.max_cmds and proposed:
                dropped = proposed.pop()
                rejected.append({"cmd": dropped, "why": "dropped for the supply safety net"})

        todo = proposed + assist_cmds + supply_cmds
        for c in todo:
            if c["cmd"] == "train" and c.get("extra") == OVERLORD:
                memory["overlord_pending"] = True
        link.send(todo)
        memory["pending"] = todo
        for c in todo:
            memory["recent"].append("%s#%s" % (c["cmd"], c.get("unit")))

        strat = strategy_line(t_round, st, memory, source, todo,
                             reply_idea or llm_intent(raw_text))
        if strat:
            sf.write(strat + "\n")
            sf.flush()
            log("[strategy] " + strat)



        brief = state_brief(st)
        lb = st.get("lastBuild") or {}
        if lb and lb.get("frame") != memory.get("lb_frame"):
            memory["lb_frame"] = lb.get("frame")
            log("[build] bridge placed type=%s at tile (%s,%s) frame=%s" % (
                lb.get("type"), lb.get("x"), lb.get("y"), lb.get("frame")))
        series.append({"t": round(t_round, 2), "frame": brief["frame"],
                       "minerals": brief["minerals"], "supply": brief["supply"],
                       "drones": brief["drones"], "mining": brief["mining"],
                       "screen": brief["screen"]})
        rec = {
            "round": rounds, "t": round(t_round, 2), "source": source,
            "state": brief,
            "strategy": strat or memory.get("strategy_text"),
            "stage": {"stage": memory.get("stage"), "next": memory.get("next_step"),
                      "blocked": memory.get("blocked")},
            "prompt": prompt if source == "llm" else None,
            "llm": None if llm_sec is None else {
                "backend": llm.name, "sec": round(llm_sec, 2),
                "ok": llm_err is None, "error": llm_err, "raw": raw_text},
            "commands": proposed, "assist": assist_cmds,
            "assist_supply": supply_cmds,
            "rejected": rejected, "effect": effect,
        }
        # combat telemetry: both sides play Zerg, so any non-resource unit
        # that is not mine is an enemy unit currently visible on screen
        army = [u for u in my_units(st) if u["type"] in ARMY_TYPES]
        foes = [u for u in st.get("units", []) if u["player"] != st["self"]
                and u["type"] not in MINERAL_TYPES and u["type"] != 188]
        combat = "army=%d/%dhp foes=%d/%dhp" % (
            len(army), sum(u["hp"] for u in army),
            len(foes), sum(u["hp"] for u in foes))
        rec["combat"] = {"army": len(army), "army_hp": sum(u["hp"] for u in army),
                         "foes": len(foes), "foes_hp": sum(u["hp"] for u in foes)}
        lf.write(json.dumps(rec) + "\n")
        lf.flush()
        log("[r%d] t=%.1fs %s min=%s sup=%s drones=%d mining=%d %s %s%s" % (
            rounds, t_round, source, brief["minerals"], brief["supply"],
            brief["drones"], brief["mining"], combat,
            ("llm=%.1fs " % llm_sec) if llm_sec is not None else "",
            "cmds=" + ",".join(c["cmd"] + (":%s" % c.get("unit") if "unit" in c else "")
                               for c in todo)))
        if rejected:
            log("      dropped: " + "; ".join("%s (%s)" % (r["cmd"], r["why"]) for r in rejected))

    cam_stop.set()
    combat = tracker.report()
    json.dump(combat, open(combat_path, "w"), indent=1)
    log("[combat] TOTAL kills=%d losses=%d by_kill=%s by_loss=%s" % (
        combat["kills"], combat["losses"], combat["killed_by_type"],
        combat["lost_by_type"]))
    sf.write("# end %.3f kills=%d losses=%d\n" % (
        time.time(), combat["kills"], combat["losses"]))
    sf.close()

    final = {"rounds": rounds, "seconds": round(time.time() - t_start, 1),
             "llm": llm.name if llm else "rules", "fallback_used": fallback,
             "llm_backend_stats": getattr(llm, "fn", None).stats
             if getattr(llm, "kind", None) == "http" and getattr(llm, "fn", None) else None,
             "link_error": link.dead, "log": log_path,
             "strategy_log": strat_path, "combat_log": combat_path,
             "combat": combat, "build_order": args.build_order,
             "follow": args.follow,
             "series": series,
             "final_state": state_brief(st), "final_units": st.get("units", [])}
# generate experience.md: concise rules learned from this game.
    # not logs — just the lesson, so the next game starts smarter.
    try:
        rules = []
        fs = final["final_state"]
        # rule: did we reach the tech chain?
        reached = memory.get("stage", "")
        if reached in ("科技", "扩张", "后期"):
            rules.append("科技链推进到「%s」，建造顺序有效" % reached)
        else:
            rules.append("卡在「%s」，科技链没跑完" % reached)
        # rule: economy sufficiency
        drone_count = fs.get("drones") or 0
        if drone_count < 12:
            rules.append("农民不足 %d 个，经济太薄" % drone_count)
        elif drone_count >= 18:
            rules.append("农民 %d 个，经济充足" % drone_count)
        # rule: gas income
        gas = fs.get("gas") or 0
        if gas < 200:
            rules.append("气矿收入不足（终态 %d），科技链卡气" % gas)
        # rule: combat outcome
        kills, losses = combat["kills"], combat["losses"]
        if losses > kills and losses > 3:
            rules.append("战斗亏损 %d > 击杀 %d，防守失败" % (losses, kills))
        elif kills > losses and kills > 3:
            rules.append("战斗击杀 %d > 亏损 %d，进攻有效" % (kills, losses))
        if combat.get("lost_by_type", {}).get("Zerg_Zergling", 0) > 5:
            rules.append("狗损失过多，考虑更早出刺蛇")
        if combat.get("lost_by_type", {}).get("Zerg_Drone", 0) > 3:
            rules.append("农民损失 %d 个，被敌方突袭" % combat["lost_by_type"]["Zerg_Drone"])
        # rule: supply stalls
        supply = fs.get("supply", "?")
        if supply and "18/" in str(supply):
            rules.append("人口长期卡在 18，人口管理有问题")
        # rule: build failures from macro log
        build_fails = 0
        if os.path.exists(strat_path):
            with open(strat_path, "r") as sf2:
                for ln in sf2:
                    if "建造点被拒" in ln or "all.*candidate tiles failed" in ln:
                        build_fails += 1
        if build_fails > 2:
            rules.append("建造点被拒 %d 次，creep 边缘问题" % build_fails)
        # write: keep last 10 rules max, deduplicated
        seen = set()
        with open(exp_path, "w") as ef:
            ef.write("# 经验规则（每局追加，最多保留 10 条）\n\n")
            for r in rules:
                if r not in seen:
                    seen.add(r)
                    ef.write("- %s\n" % r)
            ef.write("\n# 上一局终态: 矿=%d 气=%d 农民=%d 击杀=%d 损失=%d\n" % (
                fs.get("minerals") or 0, fs.get("gas") or 0,
                fs.get("drones") or 0, kills, losses))
        log("[experience] %d rules -> %s" % (len(rules), exp_path))
    except Exception as exc:
        log("[experience] failed: %s" % exc)
    
    json.dump(final, open(sum_path, "w"), indent=1)
    lf.close()
    print("[done] %s" % json.dumps(final["final_state"]))
    print("[done] log=%s summary=%s" % (log_path, sum_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
