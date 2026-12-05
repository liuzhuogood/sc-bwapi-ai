"""BWAPI 4.1.1 shared-memory layout (ctypes) - exact structs from
include/BWAPI/Client/*.h of BWAPI_411B_nosetup (the tree whose
Starcraft/bwapi-data/BWAPI.dll is md5 5d5128709ba714aa9c6095598bcf4624,
i.e. the DLL installed in the XP guest; server revision 4676).

Enum sizes come from the headers, not from guesswork:
  UnitTypes::Enum::MAX    = 234   (5 int arrays + 1 bool array in PlayerData)
  UpgradeTypes::Enum::MAX = 63    (upgradeLevel, isUpgrading, maxUpgradeLevel)
  TechTypes::Enum::MAX    = 47    (hasResearched, isResearching,
                                   isResearchAvailable)
  MouseButton M_MAX       = 3
  Key K_MAX               = 255
  Flag::Max               = 2

Verified 2026-12-02 against the live section (pid 1788, map Benzene):
  sizeof(GameData)        = 33,017,040
  VirtualQuery RegionSize = 33,017,856 = 8061 * 4096   (page rounding only,
                            the 816-byte difference is NOT struct padding)
  "Benzene" found at 3,446,922 = offsetof(mapName)      (exact match)
  mapWidth=128 mapHeight=112 isInGame=True frameCount advancing
"""

from ctypes import (Structure, c_int, c_uint, c_ushort, c_bool, c_char, c_double)

UT_MAX = 234
UP_MAX = 63
TECH_MAX = 47
M_MAX = 3
K_MAX = 255
FLAG_MAX = 2

MAX_EVENTS = 10000
MAX_EVENT_STRINGS = 1000
MAX_STRINGS = 20000
MAX_SHAPES = 20000
MAX_COMMANDS = 20000
MAX_UNIT_COMMANDS = 20000


class Position(Structure):
    _fields_ = [("x", c_int), ("y", c_int)]


class UnitCommand(Structure):
    _fields_ = [("type", c_int), ("unitIndex", c_int), ("targetIndex", c_int),
                ("x", c_int), ("y", c_int), ("extra", c_int)]


class Command(Structure):
    _fields_ = [("type", c_int), ("value1", c_int), ("value2", c_int)]


class Event(Structure):
    _fields_ = [("type", c_int), ("v1", c_int), ("v2", c_int)]


class Shape(Structure):
    _fields_ = [("type", c_int), ("ctype", c_int), ("x1", c_int), ("y1", c_int),
                ("x2", c_int), ("y2", c_int), ("extra1", c_int), ("extra2", c_int),
                ("color", c_int), ("isSolid", c_bool)]


class ForceData(Structure):
    _fields_ = [("name", c_char * 32)]


class PlayerData(Structure):
    _fields_ = [
        ("name", c_char * 25),
        ("race", c_int), ("type", c_int), ("force", c_int),
        ("isAlly", c_bool * 12), ("isEnemy", c_bool * 12),
        ("isNeutral", c_bool), ("startLocationX", c_int), ("startLocationY", c_int),
        ("isVictorious", c_bool), ("isDefeated", c_bool), ("leftGame", c_bool),
        ("isParticipating", c_bool),
        ("minerals", c_int), ("gas", c_int),
        ("gatheredMinerals", c_int), ("gatheredGas", c_int),
        ("repairedMinerals", c_int), ("repairedGas", c_int),
        ("refundedMinerals", c_int), ("refundedGas", c_int),
        ("supplyTotal", c_int * 3), ("supplyUsed", c_int * 3),
        ("allUnitCount", c_int * UT_MAX), ("visibleUnitCount", c_int * UT_MAX),
        ("completedUnitCount", c_int * UT_MAX), ("deadUnitCount", c_int * UT_MAX),
        ("killedUnitCount", c_int * UT_MAX),
        ("upgradeLevel", c_int * UP_MAX),
        ("hasResearched", c_bool * TECH_MAX), ("isResearching", c_bool * TECH_MAX),
        ("isUpgrading", c_bool * UP_MAX),
        ("color", c_int),
        ("totalUnitScore", c_int), ("totalKillScore", c_int),
        ("totalBuildingScore", c_int), ("totalRazingScore", c_int),
        ("customScore", c_int),
        ("maxUpgradeLevel", c_int * UP_MAX),
        ("isResearchAvailable", c_bool * TECH_MAX),
        ("isUnitAvailable", c_bool * UT_MAX),
    ]


class RegionData(Structure):
    _fields_ = [
        ("id", c_int), ("islandID", c_int), ("center_x", c_int), ("center_y", c_int),
        ("priority", c_int), ("leftMost", c_int), ("rightMost", c_int),
        ("topMost", c_int), ("bottomMost", c_int),
        ("neighborCount", c_int), ("neighbors", c_int * 256),
        ("isAccessible", c_bool), ("isHigherGround", c_bool),
    ]


class BulletData(Structure):
    _fields_ = [
        ("id", c_int), ("player", c_int), ("type", c_int), ("source", c_int),
        ("positionX", c_int), ("positionY", c_int),
        ("angle", c_double), ("velocityX", c_double), ("velocityY", c_double),
        ("target", c_int), ("targetPositionX", c_int), ("targetPositionY", c_int),
        ("removeTimer", c_int), ("exists", c_bool), ("isVisible", c_bool * 9),
    ]


class UnitData(Structure):
    _fields_ = [
        ("clearanceLevel", c_int), ("id", c_int), ("player", c_int), ("type", c_int),
        ("positionX", c_int), ("positionY", c_int),
        ("angle", c_double), ("velocityX", c_double), ("velocityY", c_double),
        ("hitPoints", c_int), ("lastHitPoints", c_int), ("shields", c_int),
        ("energy", c_int), ("resources", c_int), ("resourceGroup", c_int),
        ("killCount", c_int), ("acidSporeCount", c_int), ("scarabCount", c_int),
        ("spiderMineCount", c_int),
        ("groundWeaponCooldown", c_int), ("airWeaponCooldown", c_int),
        ("spellCooldown", c_int), ("defenseMatrixPoints", c_int),
        ("defenseMatrixTimer", c_int), ("ensnareTimer", c_int),
        ("irradiateTimer", c_int), ("lockdownTimer", c_int), ("maelstromTimer", c_int),
        ("orderTimer", c_int), ("plagueTimer", c_int), ("removeTimer", c_int),
        ("stasisTimer", c_int), ("stimTimer", c_int),
        ("buildType", c_int), ("trainingQueueCount", c_int),
        ("trainingQueue", c_int * 5),
        ("tech", c_int), ("upgrade", c_int),
        ("remainingBuildTime", c_int), ("remainingTrainTime", c_int),
        ("remainingResearchTime", c_int), ("remainingUpgradeTime", c_int),
        ("buildUnit", c_int),
        ("target", c_int), ("targetPositionX", c_int), ("targetPositionY", c_int),
        ("order", c_int), ("orderTarget", c_int),
        ("orderTargetPositionX", c_int), ("orderTargetPositionY", c_int),
        ("secondaryOrder", c_int),
        ("rallyPositionX", c_int), ("rallyPositionY", c_int), ("rallyUnit", c_int),
        ("addon", c_int), ("nydusExit", c_int), ("powerUp", c_int),
        ("transport", c_int), ("carrier", c_int), ("hatchery", c_int),
        ("exists", c_bool), ("hasNuke", c_bool), ("isAccelerating", c_bool),
        ("isAttacking", c_bool), ("isAttackFrame", c_bool),
        ("isBeingGathered", c_bool), ("isBlind", c_bool), ("isBraking", c_bool),
        ("isBurrowed", c_bool),
        ("carryResourceType", c_int),
        ("isCloaked", c_bool), ("isCompleted", c_bool), ("isConstructing", c_bool),
        ("isDetected", c_bool), ("isGathering", c_bool), ("isHallucination", c_bool),
        ("isIdle", c_bool), ("isInterruptible", c_bool), ("isInvincible", c_bool),
        ("isLifted", c_bool), ("isMorphing", c_bool), ("isMoving", c_bool),
        ("isParasited", c_bool), ("isSelected", c_bool), ("isStartingAttack", c_bool),
        ("isStuck", c_bool), ("isTraining", c_bool), ("isUnderStorm", c_bool),
        ("isUnderDarkSwarm", c_bool), ("isUnderDWeb", c_bool), ("isPowered", c_bool),
        ("isVisible", c_bool * 9),
        ("buttonset", c_int),
        ("lastAttackerPlayer", c_int), ("recentlyAttacked", c_bool),
        ("replayID", c_int),
    ]


class unitFinder(Structure):
    _fields_ = [("unitIndex", c_int), ("searchValue", c_int)]


class GameData(Structure):
    _fields_ = [
        ("revision", c_int), ("isDebug", c_bool),
        ("instanceID", c_int), ("botAPM_noselects", c_int), ("botAPM_selects", c_int),
        ("forceCount", c_int), ("forces", ForceData * 5),
        ("playerCount", c_int), ("players", PlayerData * 12),
        ("initialUnitCount", c_int), ("units", UnitData * 10000),
        ("unitArray", c_int * 1700),
        ("bullets", BulletData * 100),
        ("nukeDotCount", c_int), ("nukeDots", Position * 200),
        ("gameType", c_int), ("latency", c_int), ("latencyFrames", c_int),
        ("latencyTime", c_int), ("remainingLatencyFrames", c_int),
        ("remainingLatencyTime", c_int),
        ("hasLatCom", c_bool), ("hasGUI", c_bool),
        ("replayFrameCount", c_int), ("frameCount", c_int),
        ("elapsedTime", c_int), ("countdownTimer", c_int), ("fps", c_int),
        ("averageFPS", c_double),
        ("mouseX", c_int), ("mouseY", c_int),
        ("mouseState", c_bool * M_MAX), ("keyState", c_bool * K_MAX),
        ("screenX", c_int), ("screenY", c_int),
        ("flags", c_bool * FLAG_MAX),
        ("mapWidth", c_int), ("mapHeight", c_int),
        ("mapFileName", c_char * 261), ("mapPathName", c_char * 261),
        ("mapName", c_char * 33), ("mapHash", c_char * 41),
        ("getGroundHeight", (c_int * 256) * 256),
        ("isWalkable", (c_bool * 1024) * 1024),
        ("isBuildable", (c_bool * 256) * 256),
        ("isVisible", (c_bool * 256) * 256),
        ("isExplored", (c_bool * 256) * 256),
        ("hasCreep", (c_bool * 256) * 256),
        ("isOccupied", (c_bool * 256) * 256),
        ("mapTileRegionId", (c_ushort * 256) * 256),
        ("mapSplitTilesMiniTileMask", c_ushort * 5000),
        ("mapSplitTilesRegion1", c_ushort * 5000),
        ("mapSplitTilesRegion2", c_ushort * 5000),
        ("regionCount", c_int), ("regions", RegionData * 5000),
        ("startLocationCount", c_int), ("startLocations", Position * 8),
        ("isInGame", c_bool), ("isMultiplayer", c_bool), ("isBattleNet", c_bool),
        ("isPaused", c_bool), ("isReplay", c_bool),
        ("selectedUnitCount", c_int), ("selectedUnits", c_int * 12),
        ("self", c_int), ("enemy", c_int), ("neutral", c_int),
        ("eventCount", c_int), ("events", Event * MAX_EVENTS),
        ("eventStringCount", c_int),
        ("eventStrings", ((c_char * 256) * MAX_EVENT_STRINGS)),
        ("stringCount", c_int), ("strings", (c_char * 1024) * MAX_STRINGS),
        ("shapeCount", c_int), ("shapes", Shape * MAX_SHAPES),
        ("commandCount", c_int), ("commands", Command * MAX_COMMANDS),
        ("unitCommandCount", c_int), ("unitCommands", UnitCommand * MAX_UNIT_COMMANDS),
        ("unitSearchSize", c_int),
        ("xUnitSearch", unitFinder * 3400), ("yUnitSearch", unitFinder * 3400),
    ]


# UnitCommandType / CommandType values used by the bridge.
UC_ATTACK_MOVE = 0
UC_ATTACK_UNIT = 1
UC_BUILD = 2
UC_BUILD_ADDON = 3
UC_TRAIN = 4
UC_MORPH = 5
UC_RESEARCH = 6
UC_UPGRADE = 7
UC_SET_RALLY_POSITION = 8
UC_SET_RALLY_UNIT = 9
UC_MOVE = 10
UC_PATROL = 11
UC_HOLD_POSITION = 12
UC_STOP = 13
UC_FOLLOW = 14
UC_GATHER = 15
UC_RETURN_CARGO = 16
UC_CANCEL_TRAIN = 17
UC_CANCEL_MORPH = 18
UC_CANCEL_BUILD = 19
UC_CANCEL_ADDON = 20
UC_CANCEL_RESEARCH = 21
UC_CANCEL_UPGRADE = 22
UC_USE_TECH = 23
UC_USE_TECH_POSITION = 24
UC_USE_TECH_UNIT = 25
UC_LIFT = 26
UC_LAND = 27
UC_LOAD = 28
UC_UNLOAD = 29
UC_UNLOAD_ALL = 30
UC_RIGHT_CLICK_POSITION = 31
UC_RIGHT_CLICK_UNIT = 32
UC_HALT_CONSTRUCTION = 33

if __name__ == "__main__":
    for s in (UnitData, PlayerData, RegionData, BulletData, Event, Shape,
              UnitCommand, GameData):
        print("%-12s %d bytes" % (s.__name__, __import__("ctypes").sizeof(s)))
