"""Capture the race setup of a private HP2 PC 242 test session."""

import argparse
import atexit
from collections import deque
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime
from hashlib import sha256
import json
from math import cos, dist, hypot, isfinite, sin, sqrt, tau
import os
from pathlib import Path, PureWindowsPath
from random import Random
from struct import error as StructError, pack, pack_into, unpack, unpack_from
from queue import Queue
from threading import Thread
import sys
from time import process_time
from time import perf_counter as monotonic  # monotonic() moves in steps of 15.6 ms on Windows: half a metre at speed
from zlib import crc32

from capture_hp2_crash import (
    BREAKPOINTS, CREATE_PROCESS, EXCEPTION, EXIT_PROCESS, Wow64Context, _api, capture,
    close, full_speed, get_context, memory, open_thread, read_process, read_words, require,
)
from lan_vehicle_sync import (
    BACKUP, BUSTED, EVENT_LABELS, HELICOPTER, POLICE, PURSUIT, RACER, ROADBLOCK,
    HELICOPTER_OBJECT, HELICOPTER_SLOTS, ROADBLOCK_POLICE, SPIKE_OBJECT, SPIKE_SLOTS,
    SPIKES, TRAFFIC, UNKNOWN_PLAYER, LanVehicleSync,
    LIVE_EFFECT_MS, PROJECTILE_EVENTS, PROJECTILE_IMPACT, TIRE_PUNCTURE,
    PROJECTILE_LAUNCH, PROJECTILE_OBJECT, PROJECTILE_SLOTS,
    POLICE_RADIO, RADIO_BANK_COUNT, RADIO_LEAD, RADIO_MAX_AGE_MS, SESSION_TIMEOUT,
    COP_ARREST, COP_EVENTS, COP_SIREN_OFF, COP_SIREN_ON,
    NOT_CHASED, QUOTA_ARREST, QUOTA_BUST, QUOTA_EVENTS, quota_slots, quota_target,
    NO_SKID_HEIGHT, WHEEL_FX_MAX_AGE, key_mark, link_name, load_settings, mod_version, settings_file, valid_pose,
)


BUILD_SHA256 = "3a08f1051319dc83341a63e61e7184496d3b92f7843712b195456d86b7f262c8"
PROBES = {
    0x101240: (b"\x55", "race_factory"),
    0x0C5B50: (b"\x55", "load_ai_racer_prototypes"),
    0x0C8349: (b"\x68", "allocate_network_car_prototype"),
    0x0C8DAA: (b"\x83", "grid_roster"),
    0x0C8E3C: (b"\x8b", "ai_grid_entry"),
    0x0C8E6B: (b"\xe8", "spawn_native_ai"),
    0x0C8E72: (b"\x8b", "network_grid_entry"),
}
GRID_COMPLETE = 0x0C8EAB
GRID_PROBES = (0x0C8E3C, 0x0C8E6B, 0x0C8E72)
VEHICLE_BUDGET = 0x0C8C9A
LAN_AI_TUNE = 0x0C8BF5
LAN_CONNECTED_COUNT = 0x0F727C
LAN_NETWORK_ROSTER = 0x0E4954
ADVANCED_DIFFICULTY = 2
WORLD_GRID_BUILD = 0x01B290
LAN_SETUP_TIMER = 0x0F71F5
LAN_SERVER_DEFAULTS = 0x0F8506
LAN_SETUP_MILLISECONDS = 30_000           # after the host is ready, as long as nobody else is in the lobby
LAN_SHARED_SETUP_MILLISECONDS = 120_000
TRAFFIC_SPAWN = 0x0C907B
TRAFFIC_CREATED = 0x0C9086
CIVILIAN_CARS = tuple(range(24, 38))
LAN_TRAFFIC_COUNT = 5
LAN_BOT_COUNT = 4
LAN_RACER_TARGET = LAN_BOT_COUNT + 1
LAN_MAX_HUMANS = 8
LAN_POLICE_COUNT = 4
PAIRED_POLICE_COUNT = 8
PAIRED_PATROL_COUNT = 4
NATIVE_LAN_VEHICLE_BUDGET = 16
LAN_PATROL_COUNT = 2
STOCK_BOT_GRID = tuple(range(7, 7 - LAN_BOT_COUNT, -1))
STOCK_HOST_GRID = 7 - LAN_BOT_COUNT
GRID_POSITION_OFFSET = 0x2BC
MIN_START_SEPARATION = 4.0
# Stock Cars/cars.ini IDs. Class 1 has no stock police skin.
RACERS_BY_CLASS = {
    1: (4, 10, 11, 12),
    2: (1, 2, 8, 16, 19),
    3: (0, 5, 6, 13, 15, 20),
    4: (3, 14, 18, 22, 23),
    5: (7, 9, 17, 21),
}
POLICE_BY_CLASS = {2: (8, 16), 3: (0, 5, 6, 13, 20), 4: (14, 18), 5: (7,)}
CAR_CLASSES = {car: car_class for car_class, cars in RACERS_BY_CLASS.items() for car in cars}
PLAYER_POLICE_SKIN = 0x10      # in the lobby's roster row: this player chose Police
POLICE_LIVERY = 0x0F           # the police appearance (VA 0x430610: car record +0x438); 0x10 is the Hot Pursuit car
# Crown Victoria is a dedicated police model: it has the police livery only, so it fails as a racer.
CROWN_VICTORIA = 7
PLAYER_POLICE_CARS = frozenset(car for cars in POLICE_BY_CLASS.values() for car in cars if car != 7)
SYNC_PATIENCE = 8.0             # seconds until the Tab screen says that the PCs are not connected
COP_SLOT = 0
SUSPECT_SLOT = 1
COP_SIGNATURE = b"be-the-cop-controls-v1"
QUOTA_SIGNATURE = b"be-the-cop-race-v10"
# LAN host "Race Type" toggle (server config dialog, VA 0x484141-0x4842A5). The stock code adds
# only text 0x13 "Single Race" (value 0) and text 0x16 "Lap Knockout" (value 1). Accept copies the
# value to the launch config as the race kind (VA 0x484B43). The LAN race factory (VA 0x5026B0)
# builds kind 10 with the single-player Quota constructor VA 0x4FB400; text 0x2BD is "Be the Cop".
RACE_TYPE_ITEM_BLOCK = 0x0841EA      # mov [ebp-0x38], edi: start of the Lap Knockout item block
RACE_TYPE_ITEM_TEXT = 0x084209       # call 0x580C50 with the item's text id at [esp]
RACE_TYPE_ITEM_VALUE = 0x084218      # lea ecx, [ebp-0x70] with the item's value at [esp+4]
RACE_TYPE_ITEMS_ADDED = 0x084288     # mov ecx, [ebx+0x134] after the last stock item
RACE_TYPE_ITEMS_NEXT = 0x08428E      # push esi
# On a point-to-point track (ids 2, 5, 8, 11) the dialog's paint (VA 0x4849BD) puts one lap and Single Race and
# locks both toggles, so Be the Cop could not be picked there. Only Lap Knockout needs laps: the type stays
# free and that one item is passed over, forwards or backwards. The host's part (VA 0x4F3400) also makes a Single
# Race of whatever is picked there, in two places; it keeps Be the Cop now.
HOST_SPRINT, HOST_SPRINT_NEXT = 0x0F360B, 0x0F3619       # one lap; mov [ebx+0x38], edi (race type 0)
HOST_SPRINT_LISTED = 0x0F3490                            # the same mov for a track from a list: the first one does it
SET_RACE_OPTION = 0x1356E0           # thiscall race config, (option, value)
RACE_TYPE_SPRINT, RACE_TYPE_SPRINT_NEXT = 0x0849CF, 0x0849E1
RACE_TYPE_CIRCUIT, RACE_TYPE_CIRCUIT_NEXT = 0x08497D, 0x084984
RACE_TYPE_SPRINT_CODE = {RACE_TYPE_SPRINT: bytes.fromhex("6a008bcfe888c7000" "06a008bcfe8afe21000"),
                         RACE_TYPE_CIRCUIT: bytes.fromhex("8bcfe85cc80000"),
                         HOST_SPRINT: bytes.fromhex("6a016a078bcee8ca200400897b38"),
                         HOST_SPRINT_LISTED: bytes.fromhex("897b38")}
TOGGLE_SET_VALUE = 0x091160          # thiscall toggle, (value)
GUI_ENABLE = 0x192C90                # thiscall control, (0 or 1)
BE_THE_COP_TEXT = 0x2BD
BE_THE_COP_RACE_KIND = 10
BE_THE_COP_MAX_HUMAN_COPS = 2
# Cops vs racers: the LAN Choose Car dialog (pc\pc.dlg.client.choosecar, class vtable 0x663AD0, init
# VA 0x4DEF60) gets a <ROLE> toggle, Racer or Police. The mod adds the control to the game copy's
# FrontEnd\gui\GUI.viv (hidden) and, when the dialog opens, finds it (VA 0x58F4E0, by name), replays
# the transmission item block (VA 0x4DF23F) on it with texts 0x6A1 "Racer" (value 0) and 0x18 "Police"
# (value 1), and shows it. On Choose Car (VA 0x4DF8E0, result 2) a Police choice sets the row's skin
# (+0x40) to 0x10, the police appearance; it reaches every PC with the roster.
ROLE_GUI_FILE = "pc\\pc.dlg.client.choosecar"
ROLE_GUI_SECTION = (
    "[<ROLE>.ToggleButton]\r\n"
    "CHILDREN=pc\\pc.cnt.toggle\r\n"
    "GUI.mStyle=GS_TAB|GS_OVERLAP|GS_MOUSEFOCUS|GS_NOTIFY|GS_HIDE\r\n"
    "GUI.mBounds=[220, 234] 200, 18\r\n"
    "GUI.mFont=Pmedium\r\n"
    "GUI.mPalette=P_TOGGLE\r\n"
    "GUI.mTabOrder=7\r\n"
    "GUI.mZOrder=8\r\n"
    "GUI.mText=kTxtCopVSPerp\r\n\r\n\r\n")
ROLE_CONTROL_NAME = b"<ROLE>\0"
CHOOSECAR_BLOCK = 0x0DF23F       # transmission items: [dialog+0x12C], texts 0x2B2 / 1, values 1 / 0
CHOOSECAR_END = 0x0DF3ED         # or edi, -1 (edi = dialog until here)
CHOOSECAR_END_NEXT = 0x0DF3F0
ROLE_TEXT_FIRST = 0x0DF254       # after push 0x2B2
ROLE_VALUE_FIRST = 0x0DF271      # after push 1
ROLE_TEXT_SECOND = 0x0DF31E      # after push 1 (text)
ROLE_VALUE_SECOND = 0x0DF33A     # after push esi (value 0)
CHOOSECAR_SELECT = 0x0DF9A5      # Choose Car: row being built at [ebp-0x90], skin at [ebp-0x50]; esi = dialog
CHOOSECAR_SELECT_NEXT = 0x0DF9AA
CAR_REFUSED = 0x0F4C65           # the host turns a car request down: esi = request, [ebp+0xC] = lock taken
CAR_REFUSED_NEXT = 0x0F4C68
RACE_OPTION_VALUES = 0x1910C     # race config: a pointer to each option's value (VA 0x536270)
CAR_CLASS_OPTION = 0xF           # the host's car class: 1-5, 6 = any
GUI_FIND_CONTROL = 0x18F4E0      # thiscall dialog, (name) -> control
TOGGLE_VALUE = 0x0911E0          # thiscall toggle -> selected item's value
DIALOG_TRANSMISSION = 0x12C
GUI_STYLE = 0x3C
GS_HIDE = 2
ROLE_RACER, ROLE_POLICE = 0, 1
ROLE_TEXTS = (0x6A1, 0x18)
# Switching the toggle switches the car list: Police lists the class's police cars ("Police <name>"),
# Racer gives back the dialog's own list. The dialog's notify (VA 0x4DF740, thiscall dialog,
# (control, event, ...)) gets event 0x44 from the toggle; the mod then runs, one native call at a
# time returning to VA 0x4DF3F3 (init code, idle while the dialog is open): the toggle's value,
# the list's items (list = car list +0x108: vtable +0x04 clear, +0x20 add item, +0x24 item(index, 0),
# +0x28 select(index, 1); count +0x10; item +0x18 car id), item construction VA 0x59E2C0 (name, id)
# and the list's 0x44 notify (VA 0x5925F0) so the dialog shows the first car.
CHOOSECAR_NOTIFY = 0x0DF740
# The HUD's message line (<TITLE_1>) updates in its GUI event handler "HudView_Message" (VA 0x476E60,
# cdecl (control, event, ...), event 0x15 each frame), which shows it with the race's text; in a
# LAN Be the Cop race that is "Busted!" behind the Choose Car dialog of the Setup Phase. Until the
# race runs (network phase 5) the mod hides the line (style GS_HIDE) and skips the handler.
HUD_MESSAGE_EVENT = 0x076E60
# Whole-map ground. The track's drivable surface is cut in compartments (mesh.sim in compNN.viv); the
# game keeps three of them, around the local player, and its ground query (VA 0x43B140) looks only in
# those. When a track has loaded (VA 0x43943D, esi = track manager: +4 count, compartment ids at
# +0xA8 + 0x150 * n) the mod puts every compartment's mesh in the game's memory and the query's
# "not found" exit (VA 0x43B2FE) goes on through all of them. The game's own streaming is unchanged.
TRACK_LOADED = 0x03943D
TRACK_LOADED_NEXT = 0x039441
GROUND_MISS = 0x03B2FE
GROUND_MISS_CODE = bytes.fromhex("5f66c746500000")   # pop edi; mov word ptr [esi+0x50], 0
GROUND_CELL = 0x03BA80           # thiscall mesh, (point) -> grid cell or 0
GROUND_TEST = 0x03AE10           # cdecl (cell, mesh, point, result, flag) -> found
GROUND_MESH = 0x1C
# The game moves its three compartments one neighbour at a time (VA 0x439F40), so a long jump leaves
# the walls and the drawn map behind. Its own car reset (VA 0x4F0FF7) calls this to load around a new
# place: thiscall track manager, (local player, compartment index), ret 8.
TRACK_MOVE_PLAYER = 0x0396A0
TRACK_SECTOR = 0x30             # track manager: the first local player's compartment index
GROUND_MESHES = 64
QUOTA_MAP_CHECK = 0.5           # seconds between two looks at the loaded map
QUOTA_MAP_START = 15.0          # so long after the start it must be loaded around the car's own compartment
QUOTA_MAP_PAUSE = 3.0           # after a load, which stops the game for a moment
QUOTA_MAP_LOADS = 6             # a race
HUD_MESSAGE_NEXT = 0x076E61     # mov ebp, esp: re-arms the entry once the handler runs
CHOOSECAR_NOTIFY_NEXT = 0x0DF741
ROLE_CHAIN_RETURN = 0x0DF3F3
DIALOG_CAR_LIST = 0x134
CAR_LIST_ITEMS = 0x108
CAR_ITEM_NEW = 0x19E2C0
GUI_NOTIFY = 0x1925F0
CAR_NAMES = 0x29D2A8              # (name pointer, car id) pairs, id -1 ends
CAR_ORDER = (7, 9, 21, 17, 18, 3, 22, 14, 23, 13, 5, 6, 20, 15, 0, 19, 1, 8, 2, 16, 4, 12, 10, 11)
# Single-player Be the Cop roster captured on this build (Single Challenge, Be the Cop).
QUOTA_HUMAN_POLICE_GRID = (8, 9)    # first and second police driver
QUOTA_AI_POLICE = (10, 11)    # two AI police cars on patrol next to the police drivers
# Roadblocks draw on reserve rows (+0x0C = 1). Single player has two at grid 13 and 14.
QUOTA_RESERVES = (12, 13, 14, 15)   # grid places for the roadblock cars and for spare backup cars
QUOTA_ROADBLOCK_CARS = 2       # one roadblock at a time, so its two cars are all there are
# The line-up, at most 16 cars: QUOTA_RACERS racers, human or AI in any mix, up to two police drivers, two
# AI cops, a backup car for each of those cops, and the two cars of the roadblock.
# A backup call (VA 0x4AB6C0) takes the first idle car of the manager's patrol list, which was one of the
# two AI cops, and none was left while both chased. The roster adds patrol-list cars that are never sent on
# patrol and COP_UNITS gives each cop its own.
# With two PCs each one runs one AI cop with its backup and its driver's backup. The roadblock cars belong
# to the PC whose cop called them (_share_roadblock).
QUOTA_RACERS = 6
# Code patched in the game (cop_units_code): backup pick, unit number of an AI cop's pursuit (VA 0x524BE0
# took the first free channel, 0, the driver's own) and the channel of a pursuit's first unit
# (VA 0x5261F0, -1 for an AI cop, which its callers turn into 0). Channels 0-3 have different unit numbers:
# the human drivers take the first ones, AI cop n the one after them.
COP_BACKUP = 0x0AB6C0
COP_BACKUP_CODE = bytes.fromhex("558bec0fb75150")
COP_BACKUP_NEXT, COP_BACKUP_TAKE, COP_BACKUP_NONE = 0x0AB6C7, 0x0AB6EA, 0x0AB6E2
COP_CHANNEL = 0x124BE0
COP_CHANNEL_CODE = bytes.fromhex("558bec568bf1")
COP_CHANNEL_NEXT = 0x124BE6
COP_VOICE = 0x12621B
COP_VOICE_CODE = bytes.fromhex("568bb1c848010033d23bc60f94c25e8d5412ff8bc25dc20400")
# Two PCs: each one runs its own police cars, and the other's stand in its game as copies. The game's own
# picks (`cmp [unit+0x23C], 0`: first idle roadblock car or patrol) took copies too, so a roadblock
# had one car; they skip the other PC's units. A pursuit of the other police driver is refused
# (VA 0x4AAC3F, StartPursuit), and each driver speaks with his own channel (VA 0x526215 returned 0).
UNIT_PICKS = (0x0ABF14, 0x0AB345, 0x0AB477, 0x0AB5E8)       # cmp dword [esi+0x23C], 0
UNIT_PICK_CODE = bytes.fromhex("83be3c02000000")
UNIT_LOADS = (0x0ABF74, 0x0AC012)                           # mov edx, [edi+0x23C]
UNIT_LOAD_CODE = bytes.fromhex("8b973c020000")
PURSUIT_REFUSE = 0x0AAC3F
PURSUIT_REFUSE_CODE = bytes.fromhex("8a8854020000")
DRIVER_VOICE = 0x126215
DRIVER_VOICE_CODE = bytes.fromhex("33c05dc20400")
COP_UNITS_CODE = {COP_BACKUP: COP_BACKUP_CODE, COP_CHANNEL: COP_CHANNEL_CODE, COP_VOICE: COP_VOICE_CODE,
                  PURSUIT_REFUSE: PURSUIT_REFUSE_CODE, DRIVER_VOICE: DRIVER_VOICE_CODE,
                  **dict.fromkeys(UNIT_PICKS, UNIT_PICK_CODE), **dict.fromkeys(UNIT_LOADS, UNIT_LOAD_CODE)}
COP_UNITS_DATA = 0x70          # bytes of data, see cop_units_code
OTHER_UNITS, OTHER_DRIVERS, OTHER_UNITS_MOST = 0x18, 0x30, 6
# The siren key takes the closest car ahead (VA 0x4C2090) and never asks whether it has been arrested: the
# driver chased a racer who was out. StartPursuit refuses these too, right after the drivers in the list.
CLOSED_CASES, CLOSED_CASES_MOST = 0x38, 14
UNIT_NUMBERS = 0x2A35B0        # four radio unit numbers, one per channel, shuffled by each PC
COP_PATROL_INDEX = 0x234       # police controller: its place in the manager's patrol list
COP_CHANNELS = 4
# An AI cop calls its own support while it leads a pursuit: (kind, seconds after the pursuit started).
QUOTA_AI_CALLS = (("backup", 8.0), ("roadblock", 18.0), ("helicopter", 30.0))
QUOTA_AI_CALL_RETRY = 2.0
PURSUIT_ADD_BACKUP = 0x0A8BB0      # thiscall entry
PURSUIT_ROADBLOCK = 0x0ABED0       # thiscall manager, (entry) ret 4; entry+0x10 = 0 spikes, 1 cars, 2 both
# Radio events of a call, as the driver's own calls make them (VA 0x4C22F0, 0x4C2440, 0x4C25F0).
# One helicopter for everybody (track data): whoever calls first keeps it until it expires, then any cop
# may call it. The game sends it off after its barrels (VA 0x4B3162) or with the pursuit; the mod at the
# latest after QUOTA_HELICOPTER_SECONDS, for the driver and the AI cops alike, with the same routine.
PURSUIT_HELICOPTER_LEAVE = 0x0A8D00   # thiscall entry
QUOTA_HELICOPTER_SECONDS = 45.0
# One roadblock for everybody, two cars and a strip: whoever calls first has it and nobody calls another
# until it is gone. The game keeps it until the pursuit ends (VA 0x4AC6E0); the mod takes it away after
# QUOTA_ROADBLOCK_SECONDS with the same routine, a little later while a racer is about to reach it. Its cars
# then wait until the local player is 350 m away (VA 0x4A9680) and are free again.
ROADBLOCK_REMOVE = 0x0AEC10           # thiscall roadblock (table + 0x40 * index), entry+0x60 = -1 after it
QUOTA_ROADBLOCK_SECONDS = 60.0
QUOTA_ROADBLOCK_NEAR, QUOTA_ROADBLOCK_MOST = 150.0, 75.0      # metres, seconds
ROADBLOCK_PENDING = 0x238             # police driver: when the roadblock he called is built, 0 none
QUOTA_BACKUP_CHECK = 3.0           # seconds after a backup call its car's place is logged
QUOTA_CALL_SPEECH = {"backup": 0x00, "roadblock": 0x15, "helicopter": 0x0D}
# The race ends when every speeder has finished or been busted. Until then the host defers any
# native end (VA 0x4FD219); then it calls the race's end routine (vtable slot 3, VA 0x4FD1E0).
QUOTA_END_ROUTINE = 0x0FD1E0
# Race vtable slot 30 counts a completed lap (slot, lap, time). The Quota race leaves it empty
# (VA 0x4FB600, RET 0xC), so racers never finish; speeders use the Single Race one (VA 0x4FEBC0).
QUOTA_LAP_CALLBACK = 0x0FB600
LAN_LAP_CALLBACK = 0x0FEBC0
ACTOR_CONTROLLER = 0x1F34     # an actor's AI or human controller; its +0x170 points back to the actor
# Pursuits: two static suspect entries (VA 0x7030B0, 0x74 bytes each) hold the suspect's controller
# at +0x2C, the state at +0x58 and the roadblock's index at +0x60 (-1 when none). VA 0x4AC6E0 (police manager VA 0x703348,
# entry) ends a pursuit as escaped: event 7 (CopEventSpeederEscaped) to each police car, helicopter
# released. As the police driver, a speeder farther than QUOTA_LOSE_DISTANCE for QUOTA_LOSE_SECONDS
# is lost, the reverse of a racer escaping the police.
POLICE_MANAGER_OBJECT = 0x303348
PURSUIT_SUSPECTS = (0x3030B0, 0x303124)
# Four pursuits: the manager keeps its suspects in a static array of two 0x74-byte entries (VA 0x7030B0,
# constructed by VA 0x4A84B0) and refuses a third pursuit (word +0x58 < 2 at VA 0x4AAC90; entry
# accessors VA 0x4AAB30 / 0x4AAB70 take an index below 2). For two police drivers and two AI patrols
# the mod moves the array to four entries in the game's memory once, before the first Be the Cop race:
# every code reference to the array (base, end, +0x2C and +0x58 loops) is rewritten and the limits
# become four. The new entries copy an idle one. Image addresses assume base 0x400000.
SUSPECT_ENTRY = 0x74
SUSPECT_ENTRIES = 4
SUSPECT_TABLE = 0x7030B0
SUSPECT_REFS = (   # (code RVA of the 32-bit immediate, old VA, True for a loop end)
    (0x0AA68F, 0x7030B0, False), (0x0AA6BA, 0x7030B0, False), (0x0AA783, 0x7030B0, False), (0x0AA793, 0x703198, True),
    (0x0AA845, 0x7030B0, False), (0x0AA85C, 0x703198, True), (0x0AA896, 0x7030B0, False), (0x0AA8AC, 0x703198, True),
    (0x0AA96C, 0x7030B0, False), (0x0AA97C, 0x703198, True), (0x0AAA86, 0x7030B0, False), (0x0AAA9C, 0x703198, True),
    (0x0AAB46, 0x7030B0, False), (0x0AAB86, 0x7030B0, False), (0x0AACA2, 0x7030B0, False), (0x0AACC2, 0x703198, True),
    (0x0AACD2, 0x7030B0, False), (0x0AB0AA, 0x7030B0, False), (0x0AB0CD, 0x703198, True), (0x0AB288, 0x7030B0, False),
    (0x0AB2AD, 0x703198, True), (0x0AB3FA, 0x7030B0, False), (0x0AB41D, 0x703198, True), (0x0AB567, 0x7030B0, False),
    (0x0AB58D, 0x703198, True), (0x0AB68B, 0x7030B0, False), (0x0AB6AA, 0x703198, True), (0x0ABC62, 0x7030B0, False),
    (0x0ABC82, 0x703198, True), (0x0AD5F5, 0x7030B0, False), (0x0AD614, 0x703198, True), (0x0AD622, 0x7030B0, False),
    (0x0AD63B, 0x703198, True),
    (0x0ABD81, 0x703108, False), (0x0ABD8F, 0x7031F0, True), (0x0ABDAD, 0x7030DC, False), (0x0ABEA2, 0x7031C4, True),
)
SUSPECT_LIMITS = (0x0AAB39, 0x0AAB79, 0x0AAC92)   # imm16 of `cmp ax, 2`
PURSUIT_ESCAPED = 0x0AC6E0
SUSPECT_STATE = 0x58
SUSPECT_ARRESTED = 3
SPEECH_EVENT = 0x124C40       # thiscall speech manager [game+0x54], 11 arguments
SPEECH_LOST_EVENT = 8         # VA 0x4A8A60: a racer got away: event 8 (far) or 9, police channel
SPEECH_POLICE_CHANNEL = 0x44  # [speech+0x44], ninth argument 2; Be the Cop skips this call
SUSPECT_RESULT = 0x0A8C20   # thiscall entry, (result) ret 4: 1 arrested (state 3), 2 got away (state 0)
SUSPECT_GOT_AWAY = 2
QUOTA_LOSE_DISTANCE = 250.0
QUOTA_LOSE_SECONDS = 5.0
# Lost suspect, as in single player: VA 0x4A8C20(entry, 1) sets the result escaped (+0x58 = 3) and tells
# the racer and the pursuing units. The manager's update
# (VA 0x4ABDA0) then runs the escape handler VA 0x4AC370(entry, index): in Be the Cop it takes the
# pursuing unit's voice channel (VA 0x5261F0), queues the game's own radio call on the speech manager
# ([game+0x54], VA 0x524C40) and ends the pursuit (VA 0x4AC6E0).
# Arrest bar: the cuffometer (WCuffometer, VA 0x453A40) shows the viewer car's own bust meter
# (VA 0x414100: controller suspect state +0x34; +0x14 progress / +0x10 needed) and hides itself in
# Be the Cop (race kind 10 or 4). While somebody is chased, the code after the viewer lookup
# (VA 0x453A55) takes that racer's actor instead (cuffo_code). Without a pursuit the widget runs
# natively (hidden).
# Stars: the cuffometer lights [state+0] of its five stars ([ebp-8] at VA 0x453B0C). For the chased
# racer they count the support the police called in this pursuit (backup, helicopter, roadblock or
# spikes; SUPPORT_STARS, five with all three).
# A human racer is busted by damage (see _quota_damage_tick), so his bar, on his own screen and on that of
# the police driver who chases him, shows the damage: the cave hands the widget a meter of its own.
CUFFO_CODE = {0x053A55: bytes.fromhex("8bc833f63bce"), 0x053B0C: bytes.fromhex("8b45f48b4dfc")}
CUFFO_NATIVE, CUFFO_READ, CUFFO_METER, CUFFO_STARS_NEXT = 0x053A5B, 0x053A8C, 0x053AB0, 0x053B12
CUFFO_FULL = 100
FRAME_COST_SECONDS = 10.0
QUOTA_SLOW_SECONDS = 0.045     # most of the Be the Cop rules need no more than twenty looks a second
QUOTA_SLOW_SHARE = 8           # on a PC where they take long: one part of the time for them, seven for the game
QUOTA_SLOW_MOST = 0.3
QUOTA_SLOW_WHOLE = 0.006       # above this the rules are done in two halves, in different frames
QUOTA_FINISH_SECONDS = 6.0     # a pursuit of a racer arrested on another PC ends within this
SUPPORT_TYPES = (3, 7, 8)
SUPPORT_KINDS = ("backup", "helicopter", "roadblock")
SUPPORT_STARS = (1, 2, 2)      # backup, helicopter, roadblock or spikes: once each per pursuit
SUPPORT_USED = 0x37C           # race record: calls made, per support type
# AI police hunt: the police manager only starts a pursuit when a police controller asks for one,
# vtable slot 57 (+0xE4) RequestPursuit(suspect controller, 0): VA 0x4C1C90 for the police driver,
# VA 0x4A9CD0 for an AI police car (vtable VA 0x6625B0), both into VA 0x4AAC10 on the manager.
# The AI patrols never ask on their own for racers, so the PC that owns the AI asks for them: an idle
# patrol within QUOTA_AI_SIGHT of a racer nobody chases starts a pursuit, at most
# QUOTA_MAX_PURSUITS racers chased at once: four once the suspect table is moved (two police
# drivers and two AI patrols), two on the stock table, where the AI patrols leave room for the drivers.
AI_REQUEST_PURSUIT = 0x0A9CD0
QUOTA_AI_SIGHT = 80.0           # metres: an idle AI patrol takes a racer this close (racers pass the police first)
QUOTA_MAX_PURSUITS = 4
QUOTA_STOCK_AI_PURSUITS = 1    # stock table: the AI patrols hunt only while no racer is chased
QUOTA_AI_HUNT_SECONDS = 1.0
QUOTA_AI_REST_SECONDS = 10.0   # after its own arrest: in a pile-up one AI cop arrested four racers in a row
# Siren assist: the police driver's own target pick (VA 0x4C2090) runs once per key press and takes
# only a car ahead within a narrow angle. While the siren is on (actor+0x62B) without a pursuit, the
# mod asks (VA 0x4C1C90, slot 57) for the nearest racer within QUOTA_SIREN_REACH, any direction.
DRIVER_REQUEST_PURSUIT = 0x0C1C90
# One-pursuit lock: the manager (VA 0x4AAC10) refuses a pursuit on a Quota-style suspect while the
# byte at VA 0x70319A (or 0x70319B) is set, and sets it when such a pursuit starts. Once the AI patrol
# chases a racer, the police driver could not start his own; the siren assist clears the lock first.
PURSUIT_LOCKS = 0x30319A
QUOTA_SIREN_REACH = 120.0
# AI reset: VA 0x4C3B80/0x4C3CF0 reset a stuck AI car back onto the track only when
# (race clock - controller+0x25C) exceeds Racer.ManualResetTime. Keeping +0x25C at the race clock
# leaves a crashed or stuck racer where it is, so the police can arrest it.
AI_LAST_RESET = 0x25C
# Start grid: VA 0x41B290 fills the start positions (world+0x2BC, 12 bytes per grid index). When every
# human row is police (+0x00 and +0x08 set) it uses the Hot Pursuit layout: police at the police
# spawn points and the AI racers spread around the whole track. Be the Cop wants a normal race
# start, so the human police flags are cleared while it runs and set again at its two returns.
START_GRID_BUILD = 0x01B290
START_GRID_RETURNS = (0x01AFFF, 0x01B14E)
# The start grid keeps a 3x3 matrix per grid index at world+0x3DC (36 bytes each). After the builder,
# the human police drivers' grid entries are moved QUOTA_POLICE_LEAD metres ahead of the leading racer
# along the track's racing line: spline [0x722F88] -> data +0x1C, node count +0x14, nodes +0x20
# (x, y, -z floats, 12 bytes each; VA 0x4D8A90 / 0x4D8CB0). The police matrix is the leading racer's
# turned by the change of road direction.
GRID_MATRIX_OFFSET = 0x3DC
TRACK_SPLINE = 0x322F88
LINE_CLOSED = 150.0            # metres between the ends: 0 to 6 on the circuits, 540 and more point to point
LINE_LEVEL = 4.0               # metres between the line and a car on its road
LINE_WRONG_WAY = 40.0          # the other carriageway or a hairpin's other leg is that much further away
LEVEL_TABLES = (0x24, 0x14, 0x78, 0x38, 0x44, 0x74, 0x10, 0x24, 0xC)
LEVEL_FINISH = 5
QUOTA_POLICE_LEAD = 300.0
QUOTA_POLICE_GAP = 25.0
# Each police driver has a place of his own: the second one waits QUOTA_SECOND_DRIVER metres further on,
# at most a third of the lap, and each driver has one AI cop ahead of him.
QUOTA_SECOND_DRIVER = 500.0
QUOTA_ROAD_STEP = 25.0         # metres between two looks at the road's height on the way there
# The AI patrols start QUOTA_PATROL_LEAD beyond the last police driver (QUOTA_POLICE_GAP apart), so no
# patrol starts among the racers and takes one at the line; placed once by the native police placement
# (VA 0x4A6380, position and rotation arrays) when the race runs. The hunt waits for it.
QUOTA_PATROL_LEAD = 50.0
QUOTA_PATROL_WAIT = 5.0
QUOTA_PATROL_CLEARANCE = 0.5   # metres above the road (spawn point or police driver)
# The AI patrols start at single player's own police spawn points (on the road, at road height):
# the first ones ahead of the police driver on the racing line, at least QUOTA_PATROL_MIN_GAP from
# the driver and from each other. Without them, the planned points at the driver's height.
QUOTA_PATROL_MIN_GAP = 35.0
QUOTA_PATROL_FAR = 1200.0
QUOTA_PATROL_BESIDE = 50.0     # metres from the racing line: further away is a shortcut nobody may take
QUOTA_POLICE_DROP = 25.0
QUOTA_END_SECONDS = 4
QUOTA_SPEEDERS = ((40, 17), (37, 17), (9, 21), (11, 21), (10, 9), (39, 9))  # single player: (AI profile, car)
QUOTA_SPEEDER_PROFILES = tuple(profile for profile, _ in QUOTA_SPEEDERS)
# With a police driver on the grid, the AI spawn (VA 0x4C9DB0, flag argument at [esp+0xC] of the
# call at VA 0x4C8E6B) builds speeders with the Quota "perp" controller (prototype 5), which the
# Be the Cop race releases one at a time. Clearing the flag builds stock racers (prototype 0):
# all of them race from the start to the finish, as in Hot Pursuit on PS2.
QUOTA_RACER_PROFILE = 3       # the LAN bots' AI racer profile
QUOTA_SPEEDERS_RACE = True
# Race option +0xBC holds the host's class setting: kClass1..kClass5 = 38..42 (enum table at VA 0x6983A0);
# kRandomClass (43) and kClassSame (44) mean no class. Without a class, police drive a Diablo or a Murcielago.
QUOTA_CLASS_OPTION = 0xBC
QUOTA_FIRST_CLASS = 38
QUOTA_DEFAULT_POLICE = (8, 16)        # Lamborghini Diablo VT, Lamborghini Murcielago
QUOTA_DEFAULT_CLASS = 2
QUOTA_SPEEDER_GRIDS = (7, 6, 5, 4, 3, 2, 1, 0)  # the first free ones, after human racers
# Player police support: VA 0x502A60(type, count) stores counts at VA 0x72CB00 + 4 * type.
# Single-player Be the Cop calls it for type 8 (roadblock), 7 (helicopter) and 3 (backup);
# the LAN race never does, so the HUD shows 0. Events in Top Cop.ini use at most 3 of each.
POLICE_SUPPORT_COUNTS = 0x32CB00
# A virtual race routine (VA 0x502C20) copies them into the race config at +0x8DC + 4 * type, which
# the HUD (VA 0x476230) and the race (VA 0x4FEB76, 0x503657) read. The LAN race skips the copy.
RACE_SUPPORT_COUNTS = 0x8DC
QUOTA_SUPPORT = {"roadblock": (8, 10), "helicopter": (7, 10), "backup": (3, 10)}
# HudStaticArt VA 0x476660 shows the backup/helicopter/roadblock icons (top left) only for a police
# player when no network game runs (VA 0x4E49A0 == 0): `jne` at VA 0x476755 hides them on LAN.
SUPPORT_ICONS_LAN_CHECK = 0x076755
SUPPORT_ICONS_ORIGINAL = b"\x75\x11"
COP_SIREN_FLAG = 0x62B
COP_REMOTE_AUDIO = 0x11B2A3
COP_REMOTE_SIREN_PATH = 0x11B2AC
COP_REMOTE_HORN_PATH = 0x11B3C7
# Sirens: actor+0x62B is the siren, for its sound, the roof lights and the mod's map icons. The game never
# sends it, so on the other PC a police car was silent and dark. Each PC sends the sirens of the police cars
# it runs (CHASES) and sets them on its copies of the others'. The sound code (VA 0x51B29F) plays a siren only
# for cars it built as police (type 3), not for a remote police driver: with the siren on he now has one too.
SIREN_CODE = {0x11B29F: bytes.fromhex("837f18038b5f0c")}
# The map (HudMap, VA 0x474250) shows an AI police car only while it chases the viewer's own suspect
# (VA 0x4741E0), a remote police driver with a racer's icon, and copies never flash since their pursuit runs
# on the other PC. Now every police car with its siren on is shown, the other PC's cars have the police
# icon (map+0x1D8), blue, and they flash like the others while the siren is on.
RADAR_CHASING, RADAR_COLOUR, RADAR_DRAW = 0x0741E0, 0x073D20, 0x073E30
RADAR_CODE = {0x0742EC: bytes.fromhex("e8effeffff"), 0x0742FC: bytes.fromhex("e81ffaffff"),
              0x07430F: bytes.fromhex("e81cfbffff")}
RADAR_CLOCK, RADAR_COP_SHAPE = 0x3221DC, 0x1D8
RADAR_IDLE, RADAR_CHASE = 0xFF00009F, 0xFF0000FF
RADAR_CARS = 12
SIREN_SECONDS = 0.1
COP_BUSTED_HUD = 0x077711
COP_BUSTED_HUD_TEST = 0x077714
COP_SIREN_KEY = 0x76  # F7
COP_ARREST_KEY = 0x77  # F8
# Catch-up for a police driver left behind: F6 (not while in a pursuit, once every
# QUOTA_CATCH_UP_SECONDS) puts the car QUOTA_POLICE_LEAD ahead of the leading racer still racing,
# turned along the road, on the road (without ground data QUOTA_CATCH_UP_LIFT above that racer),
# at rest. The leader is the racer furthest along the racing line, laps counted from the finish line.
QUOTA_CATCH_UP_KEY = 0x75  # F6
QUOTA_CATCH_UP_SECONDS = 10.0
QUOTA_CATCH_UP_LIFT = 12.0     # without ground data
QUOTA_CATCH_UP_CLEARANCE = 1.0 # above the road
QUOTA_CATCH_UP_LEADS = (QUOTA_POLICE_LEAD, 280.0, 320.0, 260.0, 340.0)
# In a pursuit: ahead of the chased racer, inside QUOTA_LOSE_DISTANCE so the pursuit goes on.
QUOTA_CATCH_UP_CHASE_LEADS = (150.0, 130.0, 170.0, 110.0, 190.0)
# Point to point: never beyond QUOTA_CATCH_UP_FINISH metres before the finish, and not at all when that leaves
# less than QUOTA_CATCH_UP_LEAST ahead of the racer.
QUOTA_CATCH_UP_FINISH = 50.0
QUOTA_CATCH_UP_LEAST = 60.0
COP_ARREST_DISTANCE = 15.0
COP_ARREST_SPEED = 10.0
COP_ARREST_STEPS = 180  # 3 seconds of game simulation
# Human racers are busted by damage, as in the PS2 Cops vs Racers, much as the AI racers below: the
# racer's own PC watches every police car (human or AI). A hit is the jolt his car takes with a police car
# touching it (contact starts below QUOTA_CONTACT metres between the cars' centres and ends beyond
# QUOTA_CONTACT_END), at most QUOTA_HIT_MOST %. Copies of the other PC's cars may push him without a jolt, so a
# new contact counts at least QUOTA_TOUCH_RATE % per km/h of closing speed above QUOTA_HIT_FLOOR, at most
# QUOTA_TOUCH_MOST. Being held in contact below QUOTA_PIN_SPEED adds QUOTA_PIN_RATE % a second.
# At 100 % the racer is busted; the police car with the most damage makes the arrest.
QUOTA_CONTACT = 5.0
QUOTA_CONTACT_END = 6.5
QUOTA_HIT_FLOOR = 8.0
QUOTA_TOUCH_RATE = 0.25
QUOTA_TOUCH_MOST = 10.0
QUOTA_TOUCH_REACH = 2.0        # metres: cars whose centres would pass farther apart than this do not touch
QUOTA_PIN_SPEED = 8.0          # m/s, about 29 km/h
QUOTA_PIN_RATE = 15.0
QUOTA_HIT_RATE = 0.385         # % per km/h of jolt above AI_HIT_FLOOR: the most from 30 km/h on
QUOTA_HIT_MOST = 10.0
QUOTA_ROADBLOCK_DAMAGE = 15.0
QUOTA_REPAIR_RATE = 1.5        # % a second, once nobody has chased or touched him for QUOTA_REPAIR_WAIT
QUOTA_REPAIR_WAIT = 10.0
COP_ARREST_MAX_GAP = 15
# Damage of the AI racers, kept by the PC that owns them. A hit is the jolt itself: how much the racer's
# horizontal speed changes beyond what driving can do (AI_HIT_GRIP) with a police car within
# QUOTA_CONTACT_END; so a close pass costs nothing and being pushed into a wall counts.
AI_HIT_GRIP = 35.0             # m/s2
AI_HIT_WINDOW = 0.25           # seconds without a jolt that end a hit
AI_HIT_FLOOR = 4.0             # km/h of jolt that do nothing
AI_HIT_RATE = 0.75             # % per km/h of jolt above it
AI_HIT_MOST = 15.0             # % of one hit
AI_HIT_BY_AI = 0.5             # hits of AI cops and backup cars count half
AI_ROADBLOCK_DAMAGE = 20.0     # crashing into a roadblock car; its spikes only burst tyres
AI_ROADBLOCK_JOLT = 10.0       # km/h of jolt that make it a crash into the roadblock
AI_REPAIR_RATE = 1.0           # % a second while nobody chases the racer
AI_DAMAGE_SPEED = ((75.0, 0.75), (50.0, 0.85), (25.0, 0.93))   # from this damage on: share of its speed
FLAT_TYRES = 0x1F10            # actor: one bit per flat tyre (VA 0x429050)
# Spikes: the game's test (VA 0x4C2FC0) skips a racer nobody chases (`jne` at VA 0x4C2FE1); in Be the Cop
# it is a `jmp`, so a strip flattens every racer's tyres. A racer that stays without a pursuit for
# TYRE_REPAIR_SECONDS gets them back, as the game's car reset does (VA 0x4290A0).
SPIKE_IMMUNE = 0x0C2FE1
SPIKE_IMMUNE_CODE, SPIKE_ALL_CODE = b"\x75\x17", b"\xeb\x17"
# The spike test runs in the think step (vtable +0xA0) of human racers and of single player's speeders (vtable
# VA 0x663080), not of a stock AI racer (VA 0x662DB8), and those are the racers here: no strip ever burst an
# AI racer's tyre. At the call of that step (VA 0x4A5075) racer_spikes_code runs the test for them first; the
# speeders' own step (VA 0x4C0070) does the same: the test, then the racer's step.
RACER_SPIKES_CODE = {0x0A5075: bytes.fromhex("ff92a0000000")}
SPIKE_TEST, AI_RACER_VTABLE = 0x0C2FC0, 0x262DB8
# A driver's roadblock call (VA 0x4C2440) draws its kind at random: 0 a car and a strip, 1 two cars, 2 both.
# In Be the Cop it is always 2.
ROADBLOCK_CALL_CODE = {0x0C24BF: bytes.fromhex("89974c020000")}
# The AI spawn (VA 0x4C9DB0) picks a paint with the game's own random numbers (VA 0x430650), so each PC saw the
# same car in another colour. In Be the Cop it takes the slot's number from a table all PCs share.
RACER_PAINT_CODE = {0x0C9ED7: bytes.fromhex("e87467f6ff")}
RACER_PAINT = 0x030650
SPIKE_HIT = 0x244              # controller: drove over spikes (byte)
TYRE_REPAIR_SECONDS = 15.0
TYRE_CHECK_SECONDS = 0.25
# After 600 ticks on flat tyres the game holds the brake of a human racer (VA 0x4C156B): in single player the
# chase is over then. Here he may still shake the police off and get his tyres back, so the time since the
# tyres burst (actor+0x1F14; the tyres sink with it) stays below that.
TYRE_FLAT_TICKS = 540
COPY_TYRE_SECONDS = 1.0        # a copy's own flat tyres go when their owner has said this long there are none
# The speed share: every AI car's driving routine (vtable +0x84, VA 0x4A50E0) gets the speed it should
# drive; at VA 0x4A5140 the mod multiplies it for the controllers (esi) in its table.
AI_DRIVE = 0x0A5140
AI_DRIVE_CODE = bytes.fromhex("d945088b5508")
AI_DRIVE_NEXT = 0x0A5146
# The game's own arrest (racetune.ini: under 10 mph within 15 m for 3 s) is a little easier.
AI_TUNING = 0x4C               # game state: AI tunables
BUST_SPEED, BUST_TIME = 0x14A4C, 0x14A50
QUOTA_BUST_SPEED = 18.6        # mph, 30 km/h
QUOTA_BUST_TIME = 2.0
COP_NOTICE_SECONDS = 4.0
QUOTA_BUSTED_SECONDS = 5.0     # the game's flashing "Busted!" on an arrested racer's own screen
POLICE_ROSTER_SPAWN = 0x0C8DFD
POLICE_PATROL_REGISTERED = 0x0ABACD
POLICE_RESERVE_REGISTERED = 0x0ABB15
POLICE_PURSUIT_STARTED = 0x0A9D29
POLICE_PURSUIT_REARM = 0x0A9D2B
POLICE_SYNC_EVENTS = {
    0x0A8BCB: (BACKUP, b"\x8b", 0x0A8BCE, b"\x50"),
    0x0AC09E: (ROADBLOCK, b"\x8b", 0x0AC0A4, b"\x8b"),
    0x0AF1BF: (SPIKES, b"\x8b", 0x0AF1C2, b"\x8b"),
    0x0ACBB1: (HELICOPTER, b"\x5f", 0x0ACBB2, b"\x5e"),
}
# PC 242 native pools and placement routine, verified against BUILD_SHA256.
POLICE_MANAGER = 0x303348
HELICOPTER_POOL = 0x3031AC
SPIKE_ENABLE = 0x0C72D0
SPIKE_DISABLE = 0x0C7330
PLACE_SPIKE = 0x0C7390
PLACE_ROADBLOCK_CAR = 0x0A6380
SET_ACTOR_ENABLED = 0x0CC920
SET_ACTOR_ENABLED_RETURN = 0x0CC94E
BODY_SHOWN = 0x2D8             # body: 1 in the world, 0 hidden, set by SET_ACTOR_ENABLED
# The cars have made their step (the next instruction arms it again). The game moves the replicas too, distant ones every
# second step at a speed of their own: put back here they are in place for everything that follows, drawn or not.
VEHICLE_RENDER_CALLS = {0x0D021C: 0x0D021E}
LAN_PLAYER_BUSTED = 0x103EE0             # the LAN race's own routine: record the arrest, end the race if it was the last one
SIMULATION_STEP = 0x3221DC                # counts the steps of 1 / 60 s; the world stands still between them
BODY_VELOCITY = 0x08                      # world axes, metres a second
# The arrest: with fewer than two people on this PC the game shows its single-player scene and switches off
# every computer car for good (the race is over there). A network race goes on for the others, so it takes
# the branch of the split-screen game: jg -> jmp.
ARREST_SCENE = 0x0AC417, b"\x0f\x8f\x07\x01\x00\x00", b"\x90\xe9\x07\x01\x00\x00"
# With one player in the race (config+0xB0 = 1) the game marks his record busted (+0x3AC) as the arrest begins
# and takes the mark back after 300 ticks: he drives on, as in Hot Pursuit. Both branches: jne -> jmp.
ALONE_BUSTED_ON = 0x0ABDF2, b"\x75\x44", b"\xeb\x44"
ALONE_BUSTED_OFF = 0x0ABE56, b"\x75\x44", b"\xeb\x44"
PLACE_POLICE_RETURN = 0x0A642A
SPIKE_VTABLE = 0x263638
HELICOPTER_VTABLE = 0x262918              # set last by the constructor; 0x2629D0 is only its base class
HELICOPTER_ENABLE = 0x0B1C60              # its own +0x18: no physics (body +0x2D8), body and rotors shown (+0x2D9)
HELICOPTER_ENABLE_INNER = 0x0B1C70        # return address of its call to SET_ACTOR_ENABLED
# A helicopter of the other PC is only drawn here: the game's flight step (called at VA 0x4B4391) and its
# two thinking steps would move it, or look for the pursuit it does not have. The cave skips all three for
# the helicopters listed in its data, and only turns their rotors.
HELICOPTER_CODE = {0x0B4391: bytes.fromhex("e87adeffff"), 0x0B1A60: bytes.fromhex("568bf18a86d4000000"),
                   0x0B2550: bytes.fromhex("568bf1e868a60100")}
POLICE_CAR_VTABLE = 0x2625B0
START_NATIVE_PATROL = 0x0AB860
NATIVE_PATROL_POINT_CALL = 0x0AB91D
NATIVE_PATROL_POINT_RETURN = 0x0AB920
SET_CAR_FORWARD_SPEED = 0x0164D0
PATROL_START_SPEED = 15.0
POLICE_POOL_SELECTORS = {
    0x0AB750: (0x0AB776, b"\x56", "patrol"),
    0x0AB780: (0x0AB7B6, b"\x0f", "reserve"),
    0x0AB7C0: (0x0AB7E5, b"\x0f", "reserve_count"),
}
PROJECTILE_VTABLE = 0x262B58
SET_PROJECTILE_ENABLED = 0x0B49D0
PROJECTILE_SOUND = 0x119480
PROJECTILE_PARTICLES = 0x01CB50
CAMERA_MATRIX_READY = 0x00D649
CAMERA_MATRIX_NEXT = 0x00D64C
MAIN_VIEWPORT = 0x322C08
MAIN_VIEW_RETURN = (0x045BED, 0x04D5AD, 0x09C3FD, 0x0D7739)
IMPACT_SHAKE_SECONDS = 0.42
SPEECH_BANK_TABLE = 0x42E838
SPEECH_BANK_STRIDE = 0x60
PLAY_SPEECH = 0x1239D0
SPEECH_SAMPLE = 0x123A09
SPEECH_STREAM_STARTED = 0x123A31
SPEECH_EPILOGUE = 0x123A86
SPEECH_RETURN = 0x123A8C
SPEECH_CALLBACK_RETURN = 0x123AAE
AUDIO_CHANNEL_TABLE = 0x44E240
AUDIO_CHANNEL_COUNT = 0x44E33F
RADIO_CHANNEL_SERVICE = 0x1EDD27
RADIO_CHANNEL_NEXT = 0x1EDDD4
SPIKE_CONTACT = 0x0C3065
SPIKE_CONTACT_NEXT = 0x0C312B
TIRE_STATE_OFFSET = 0x1F10
WHEEL_VISUAL_ENTRY = 0x02C210
WHEEL_VISUAL_READY = 0x02C4FE
SKELETON_POSE_BUFFER = 0x443124
SKELETON_NODE_SIZE = 0x30
# Front left, front right, rear right, rear left in the native physics array.
WHEEL_NODE_ORDER = (0, 1, 3, 2)
FLAT_WHEEL_SCALE = (1.04, 0.78, 0.78)
FLAT_WHEEL_DROP = 0.06
RACE_CLOCK = 0x3221DC
TIRE_POP_SOUND = 0x119020
FLAT_TIRE_SPARK_CALL = 0x017359
FLAT_TIRE_SPARK_NEXT = 0x01735E
FLAT_TIRE_SPARKS = 0x01F500
TIRE_SMOKE_EMITTER = 5
NATIVE_SKID_CREATE = 0x0CECE0
NATIVE_SKID_APPEND = 0x0CED90
PAVED_WHEEL_SURFACES = (0, 1, 11, 12, 13, 17, 18, 19, 20, 22)
WHEEL_FX_INTERVAL = 0.1
POLICE_ARCHIVES = {"radio.viv", "rtrloc.viv", "disploc.viv",
                   "19loc.viv", "27loc.viv", "31loc.viv", "46loc.viv"}
PROJECTILE_LOCAL_LAUNCH = 0x0B3C91
PROJECTILE_LOCAL_RETURN = 0x0B3D3B
PROJECTILE_COLLISION = 0x0B4F65
PROJECTILE_COLLISION_RETURN = 0x0B5026
PROJECTILE_COLLISION_AUDIO = 0x0B4F57
PROJECTILE_IMPULSE_START = 0x0B4FC8
PROJECTILE_IMPULSE_END = 0x0B5012
PROJECTILE_AUDIO_PROBES = {
    0x0B4CD2: (PROJECTILE_LAUNCH, 0x0B4CD7),
    0x0B4DEE: (PROJECTILE_LAUNCH, 0x0B4DF3),
    0x0B4D5B: (PROJECTILE_IMPACT, 0x0B4D60),
    PROJECTILE_COLLISION_AUDIO: (PROJECTILE_IMPACT, 0x0B4F5C),
}
POLICE_SYNC_REARM = {after: offset for offset, (_, _, after, _) in POLICE_SYNC_EVENTS.items()}
POLICE_SPAWN_ON_APPROACH = 0x0AFAA4
POLICE_SPAWN_AHEAD = 0x0AFB4C
BUSTED_OVERLAY = 0x077721
RACE_END_SCHEDULED = 0x0FD237
RACE_RESULTS_WINDOW = 0x08C15B
LAN_RACE_END_CHECK = 0x0FD219
LAN_RACE_END_RETURN = 0x0FD2B2
LAN_OBSERVER_EMPTY_GRID = 0x0C8C39
LAN_OBSERVER_DUMMY_ROW = 0x0DCEB6
LAN_CLIENT_TICK = 0x0DBEBB
LAN_CLIENT_TICK_NEXT = 0x0DBEC2
LAN_OBSERVER_CAMERA = 0x0DB9B0
LAN_OBSERVER_MAX_TICKS = 240
LAN_OBSERVER_PROBES = {
    LAN_CLIENT_TICK: (b"\x0f", "lan_observer_tick"),
}
NETSTATS_INITIAL_LIST = 0x0ED6C3
NETSTATS_REFRESH_LIST = 0x0EDAC3
NETSTATS_LIST_ENDS = (NETSTATS_INITIAL_LIST, NETSTATS_REFRESH_LIST)
NETSTATS_RENDER_ROW = 0x0EDE30
NETSTATS_VTABLE = 0x263EE8
NETSTATS_NEXT_INSTRUCTION = 6
NETSTATS_PROBES = {
    NETSTATS_INITIAL_LIST: (b"\x8b", "netstats_list_end"),
    NETSTATS_REFRESH_LIST: (b"\x8b", "netstats_list_end"),
    NETSTATS_INITIAL_LIST + NETSTATS_NEXT_INSTRUCTION: (b"\x68", "netstats_rearm"),
    NETSTATS_REFRESH_LIST + NETSTATS_NEXT_INSTRUCTION: (b"\x68", "netstats_rearm"),
}
GAME_STATE_POINTER = 0x43C024
LAN_RACE_VTABLE = 0x264A98
QUOTA_RACE_VTABLE = 0x264828             # Be the Cop (Quota) race: same records as the LAN race
# Quota race vtable slot 31 (+0x7C): a police car busted a suspect. Callers pass
# (police slot, suspect slot, time); the police code at VA 0x4A87EA calls it after a bust.
QUOTA_BUST_HANDLER = 0x0FB470
QUOTA_BUST_NEXT = 0x0FB471
AI_PROTOTYPES = 0x303288
COP_PROTOTYPE_VTABLE = 0x2634AC
VEHICLE_PROBES = {
    VEHICLE_BUDGET: (b"\x8b", "vehicle_budget"),
    LAN_AI_TUNE: (b"\xe8", "lan_ai_tune"),
    LAN_CONNECTED_COUNT: (b"\x8b", "lan_connected_count"),
    LAN_NETWORK_ROSTER: (b"\x53", "lan_network_roster"),
    WORLD_GRID_BUILD: (b"\x55", "world_grid_build"),
    LAN_SETUP_TIMER: (b"\x8b", "lan_setup_timer"),
    LAN_SERVER_DEFAULTS: (b"\x89", "lan_server_defaults"),
    RACE_TYPE_ITEMS_ADDED: (b"\x8b", "race_type_items_added"),
    QUOTA_BUST_HANDLER: (b"\x55", "quota_bust"),
    QUOTA_BUST_NEXT: (b"\x8b", "quota_bust_rearm"),
    QUOTA_LAP_CALLBACK: (b"\xc2", "quota_lap"),
    CHOOSECAR_END: (b"\x83", "role_dialog_end"),
    CHOOSECAR_END_NEXT: (b"\x89", "role_dialog_rearm"),
    ROLE_TEXT_FIRST: (b"\x8d", "role_text_first"),
    ROLE_VALUE_FIRST: (b"\x8d", "role_value_first"),
    ROLE_TEXT_SECOND: (b"\x8d", "role_text_second"),
    ROLE_VALUE_SECOND: (b"\x8d", "role_value_second"),
    CHOOSECAR_SELECT: (b"\xb8", "role_select"),
    CHOOSECAR_NOTIFY: (b"\x55", "role_notify"),
    HUD_MESSAGE_EVENT: (b"\x55", "hud_message_setup"),
    TRACK_LOADED: (b"\xc6", "ground_track_loaded"),
    TRACK_LOADED_NEXT: (b"\x8d", "ground_track_rearm"),
    HUD_MESSAGE_NEXT: (b"\x8b", "hud_message_rearm"),
    CHOOSECAR_NOTIFY_NEXT: (b"\x8b", "role_notify_rearm"),
    ROLE_CHAIN_RETURN: (b"\x89", "role_chain_return"),
    CHOOSECAR_SELECT_NEXT: (b"\x89", "role_select_rearm"),
    CAR_REFUSED: (b"\x8b", "role_refused"),
    CAR_REFUSED_NEXT: (b"\x53", "role_refused_rearm"),
    START_GRID_BUILD: (b"\x55", "quota_start_grid"),
    START_GRID_RETURNS[0]: (b"\x8b", "quota_start_grid_done"),
    START_GRID_RETURNS[1]: (b"\x8b", "quota_start_grid_done"),
    RACE_TYPE_ITEMS_NEXT: (b"\x56", "race_type_items_rearm"),
    RACE_TYPE_ITEM_TEXT: (b"\xe8", "race_type_item_text"),
    RACE_TYPE_ITEM_VALUE: (b"\x8d", "race_type_item_value"),
    TRAFFIC_SPAWN: (b"\xe8", "native_traffic_spawn"),
    TRAFFIC_CREATED: (b"\x8b", "native_traffic_created"),
    POLICE_ROSTER_SPAWN: (b"\xe8", "native_police_spawn_call"),
    POLICE_PATROL_REGISTERED: (b"\xb0", "native_police_patrol_registered"),
    POLICE_RESERVE_REGISTERED: (b"\xb0", "native_police_reserve_registered"),
    POLICE_PURSUIT_STARTED: (b"\x6a", "native_police_pursuit_started"),
    POLICE_PURSUIT_REARM: (b"\x8b", "native_police_pursuit_rearm"),
    POLICE_SPAWN_ON_APPROACH: (b"\x49", "native_police_spawn_on_approach"),
    POLICE_SPAWN_AHEAD: (b"\x89", "native_police_spawn_ahead"),
    BUSTED_OVERLAY: (b"\x6a", "native_busted_overlay"),
    COP_BUSTED_HUD: (b"\x8a", "cop_busted_hud"),
    COP_REMOTE_AUDIO: (b"\x8b", "cop_remote_audio"),
    RACE_END_SCHEDULED: (b"\x89", "race_end_scheduled"),
    LAN_RACE_END_CHECK: (b"\x8b", "lan_race_end_check"),
    LAN_RACE_END_RETURN: (b"\x5f", "lan_race_end_rearm"),
    LAN_OBSERVER_EMPTY_GRID: (b"\xe8", "lan_observer_empty_grid"),
    LAN_OBSERVER_DUMMY_ROW: (b"\x8d", "lan_observer_dummy_row"),
    RACE_RESULTS_WINDOW: (b"\x68", "race_results_window"),
}
for offset, (_, opcode, after, after_opcode) in POLICE_SYNC_EVENTS.items():
    VEHICLE_PROBES[offset] = (opcode, "native_police_sync_event")
    VEHICLE_PROBES[after] = (after_opcode, "native_police_sync_rearm")
for offset, (_, after) in PROJECTILE_AUDIO_PROBES.items():
    VEHICLE_PROBES[offset] = (b"\xe8", "native_projectile_effect")
    VEHICLE_PROBES[after] = (b"\x83", "native_projectile_rearm")
PROJECTILE_REARM = {after: offset for offset, (_, after) in PROJECTILE_AUDIO_PROBES.items()}
for call in VEHICLE_RENDER_CALLS:
    VEHICLE_PROBES[call] = (b"\x84", "replica_vehicle_render")
POLICE_SELECTOR_REARMS = {end: entry for entry, (end, _, _) in POLICE_POOL_SELECTORS.items()}
for entry, (end, opcode, _) in POLICE_POOL_SELECTORS.items():
    VEHICLE_PROBES[entry] = (opcode, "police_replica_pool")
    VEHICLE_PROBES[end] = (b"\xc3", "police_replica_pool_return")
VEHICLE_PROBES[NATIVE_PATROL_POINT_CALL] = (b"\xff", "native_patrol_seed_point")
VEHICLE_PROBES[PLACE_ROADBLOCK_CAR] = (b"\x55", "police_replica_place")
VEHICLE_PROBES[PLACE_POLICE_RETURN] = (b"\xc2", "police_replica_place_return")
VEHICLE_PROBES[SET_ACTOR_ENABLED] = (b"\x55", "police_replica_enable")
VEHICLE_PROBES[PROJECTILE_COLLISION] = (b"\x8b", "native_projectile_collision")
VEHICLE_PROBES[PROJECTILE_COLLISION_RETURN] = (b"_", "native_projectile_collision_return")
VEHICLE_PROBES[PROJECTILE_IMPULSE_START] = (b"\xd8", "native_projectile_impulse_start")
VEHICLE_PROBES[PROJECTILE_IMPULSE_END] = (b"\x8b", "native_projectile_impulse_end")
VEHICLE_PROBES[PROJECTILE_LOCAL_LAUNCH] = (b"\x8d", "native_projectile_local_launch")
VEHICLE_PROBES[PROJECTILE_LOCAL_RETURN] = (b"_", "native_projectile_local_return")
VEHICLE_PROBES[CAMERA_MATRIX_READY] = (b"\x8b", "projectile_camera_matrix")
VEHICLE_PROBES[CAMERA_MATRIX_NEXT] = (b"\x8d", "projectile_camera_rearm")
VEHICLE_PROBES[SPEECH_SAMPLE] = (bytes((0x85,)), "police_radio_sample")
VEHICLE_PROBES[SPEECH_STREAM_STARTED] = (bytes((0x6A,)), "police_radio_started")
VEHICLE_PROBES[SPEECH_RETURN] = (bytes((0xC2,)), "police_radio_rearm")
VEHICLE_PROBES[RADIO_CHANNEL_SERVICE] = (bytes((0x8B,)), "police_radio_channel")
VEHICLE_PROBES[RADIO_CHANNEL_NEXT] = (bytes((0x33,)), "police_radio_channel_next")
VEHICLE_PROBES[SPIKE_CONTACT] = (bytes((0xA8,)), "spike_tire_contact")
VEHICLE_PROBES[SPIKE_CONTACT_NEXT] = (bytes((0x8B,)), "spike_tire_contact_next")
VEHICLE_PROBES[FLAT_TIRE_SPARK_CALL] = (bytes((0xE8,)), "flat_tire_effect")
VEHICLE_PROBES[FLAT_TIRE_SPARK_NEXT] = (bytes((0x8B,)), "flat_tire_effect_next")
VEHICLE_PROBES[WHEEL_VISUAL_ENTRY] = (bytes((0x55,)), "flat_wheel_visual_entry")
VEHICLE_PROBES[WHEEL_VISUAL_READY] = (bytes((0x5F,)), "flat_wheel_visual_ready")
X86_REGISTERS = 0x10003
X86_REGISTERS_WITH_FPU = 0x1002B

write_process = _api("WriteProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, C.c_void_p,
                     C.c_size_t, C.POINTER(C.c_size_t))
flush_instruction_cache = _api("FlushInstructionCache", W.BOOL, W.HANDLE,
                               C.c_void_p, C.c_size_t)
virtual_alloc = _api("VirtualAllocEx", C.c_void_p, W.HANDLE, C.c_void_p, C.c_size_t,
                     W.DWORD, W.DWORD)
set_context = _api("Wow64SetThreadContext", W.BOOL, W.HANDLE, C.POINTER(Wow64Context))
user32 = C.WinDLL("user32")
get_foreground_window = user32.GetForegroundWindow
get_foreground_window.argtypes = ()
get_foreground_window.restype = W.HWND
get_window_pid = user32.GetWindowThreadProcessId
get_window_pid.argtypes = (W.HWND, C.POINTER(W.DWORD))
get_window_pid.restype = W.DWORD
get_key_state = user32.GetAsyncKeyState
get_key_state.argtypes = (C.c_int,)
get_key_state.restype = C.c_short


def _write_byte(handle, address: int, value: bytes) -> None:
    raw = C.create_string_buffer(value)
    begun = monotonic()
    require(write_process(handle, address, raw, 1, None))
    memory.writes += 1
    memory.write_seconds += monotonic() - begun
    memory.wrote(address, value[:1])
    require(flush_instruction_cache(handle, address, 1))


def warning_sound() -> None:
    """Windows' own error sound, heard over the game: nobody looks at the Tab screen right after the start."""
    message_beep = getattr(getattr(C, "windll", None), "user32", None)
    if message_beep is not None:
        message_beep.MessageBeep(0x10)


def _write_data(handle, address: int, data: bytes) -> None:
    raw = C.create_string_buffer(data)
    begun = monotonic()
    require(write_process(handle, address, raw, len(data), None))
    memory.writes += 1
    memory.write_seconds += monotonic() - begun
    memory.wrote(address, data)


def _native_bot_row(car_selection: int, number: int, grid_index: int = 0) -> bytes:
    row = bytearray(0x54)
    name = f"LAN AI {number}".encode("ascii")
    row[0x18:0x18 + len(name)] = name
    pack_into("<I", row, 0x14, grid_index)
    pack_into("<I", row, 0x34, 3)
    pack_into("<I", row, 0x3C, car_selection)
    return bytes(row)


def _lan_bot_allowance(humans: int) -> int:
    return max(0, LAN_RACER_TARGET - humans)


def _lan_human_rows(handle, config: int, count: int) -> tuple:
    rows = tuple(read_words(handle, config + 0xF8 + slot * 0x54, 21) for slot in range(count))
    if any(not row or row[2] or not (row[0] or row[1]) for row in rows):
        return ()
    return rows


def _quota_row(grid_index: int, profile: int, car: int, police: bool = False,
               reserve: bool = False) -> bytes:
    row = bytearray(0x54)
    pack_into("<2I", row, 0x08, int(police), int(reserve))
    pack_into("<I", row, 0x14, grid_index)
    pack_into("<I", row, 0x34, profile)
    pack_into("<I", row, 0x3C, car)
    pack_into("<I", row, 0x44, 1)
    return bytes(row)


def _quota_class(setting: int) -> int | None:
    """The host's class (1-5) from race option +0xBC, or None when no class is set."""
    car_class = setting - QUOTA_FIRST_CLASS + 1
    return car_class if 1 <= car_class <= 5 else None


def _quota_cars(car_ids: tuple[int, ...], setting: int, police_count: int,
                speeder_count: int) -> tuple[list[int], list[int]]:
    """Police and speeder cars for Be the Cop, the same on every PC for the same roster.

    Police: random police cars of the host's class; classes without a police model and races
    without a class use the Diablo or the Murcielago. Speeders: random racers of the class
    (class 2 without one). The Crown Victoria is used only for class 5 police.
    """
    car_class = _quota_class(setting)
    police_pool = list(POLICE_BY_CLASS.get(car_class, ())) or list(QUOTA_DEFAULT_POLICE)
    racer_pool = [car for car in RACERS_BY_CLASS[car_class or QUOTA_DEFAULT_CLASS] if car != 7]
    rng = _lan_lineup_random(car_ids, b"be-the-cop" + bytes((setting & 0xFF,)))
    police = [rng.choice(police_pool) for _ in range(police_count)]
    speeders = rng.sample(racer_pool, min(speeder_count, len(racer_pool)))
    speeders.extend(rng.choice(racer_pool) for _ in range(speeder_count - len(speeders)))
    return police, speeders


HUD_GUI_FILE = "pc\\pc.view.hud.1p"
# The HUD's message line (<TITLE_1>, FlashText, centre of the screen) is authored with the text
# "Busted!" and no GS_HIDE; behind the LAN Choose Car dialog it shows that text. The race sets the
# line's text for each message, so the authored text becomes a blank.
HUD_PLACEHOLDER = (b"GUI.mText=Busted!\r\n", b"GUI.mText= \r\n")


def _role_dialog_text(text: bytes) -> bytes:
    section = ROLE_GUI_SECTION.encode("ascii")
    if section in text:
        return text
    # An older copy of the section (drawn behind the dialog's background) is replaced.
    return text.split(b"[<ROLE>.ToggleButton]")[0] + section


def _hud_text(text: bytes) -> bytes:
    return text.replace(*HUD_PLACEHOLDER)


def add_role_toggle(viv: bytes) -> bytes | None:
    """GUI.viv with the mod's GUI changes; None when they are all there already.

    BIGF: magic, archive size, file count and header size (big-endian), then per file offset,
    size (big-endian) and a NUL-terminated name. A changed file's text is appended at the end
    and only its directory entry and the archive size change. Changes: the <ROLE> toggle in the
    Choose Car dialog, and a blank authored text for the HUD's message line.
    """
    if viv[:4] != b"BIGF":
        raise ValueError("GUI.viv is not a BIGF archive")
    changes = {ROLE_GUI_FILE: _role_dialog_text, HUD_GUI_FILE: _hud_text}
    count, = unpack(">I", viv[8:12])
    out = bytearray(viv)
    position, found = 16, set()
    for _ in range(count):
        offset, size = unpack(">II", viv[position:position + 8])
        end = viv.index(b"\0", position + 8)
        name = viv[position + 8:end].decode("latin-1")
        change = changes.get(name)
        if change is not None:
            found.add(name)
            text = viv[offset:offset + size]
            new = change(text)
            if new != text:
                start = len(out) + (-len(out)) % 4
                out += bytes(start - len(out)) + new
                pack_into(">II", out, position, start, len(new))
        position = end + 1
    if ROLE_GUI_FILE not in found:
        raise ValueError("GUI.viv has no Choose Car dialog")
    if len(out) == len(viv):
        return None
    total, = unpack(">I", viv[4:8])
    pack_into(">I", out, 4, total + (len(out) - len(viv)))
    return bytes(out)


def ensure_role_toggle(game_dir: Path) -> str:
    """Add the role toggle to the game copy's GUI.viv once (keeps GUI.viv.orig)."""
    path = game_dir / "FrontEnd" / "gui" / "GUI.viv"
    if "program files" in str(path).casefold():
        return "skipped: game copy in Program Files"
    patched = add_role_toggle(path.read_bytes())
    if patched is None:
        return "present"
    backup = path.with_name("GUI.viv.orig")
    if not backup.exists():
        backup.write_bytes(path.read_bytes())
    path.write_bytes(patched)
    return "added"


def viv_file(viv: bytes, wanted: str) -> bytes | None:
    """One file of a BIGF archive."""
    if viv[:4] != b"BIGF":
        return None
    position = 16
    for _ in range(unpack(">I", viv[8:12])[0]):
        offset, size = unpack(">II", viv[position:position + 8])
        end = viv.index(b"\0", position + 8)
        if viv[position + 8:end].decode("latin-1").casefold() == wanted:
            return viv[offset:offset + size]
        position = end + 1
    return None


def ground_mesh(data: bytes, address: int) -> tuple[bytes, bytes]:
    """mesh.sim as the game holds it at address (VA 0x43C540): (data with pointers, 0x1C-byte object).

    File: count, pointer, count * 0x40 faces; origin x, z; cell size x, z; grid width, height;
    cells (faces, walls, pointer); then every cell's face indices, 16 bits each.
    """
    out = bytearray(data)
    faces, = unpack_from("<I", data, 0)
    origin = 8 + faces * 0x40
    width, height = unpack_from("<2I", data, origin + 16)
    cells = origin + 24
    indices = cells + width * height * 8
    if not faces or not 0 < width * height <= 0x10000 or indices > len(data):
        raise ValueError("unknown mesh.sim layout")
    pack_into("<I", out, 4, address + 8)
    for cell in range(cells, indices, 8):
        count, = unpack_from("<H", data, cell)
        if count:
            pack_into("<I", out, cell + 4, address + indices)
            indices += count * 2
    if indices > len(data):
        raise ValueError("unknown mesh.sim layout")
    return bytes(out), pack("<7I", address + origin, address + origin + 8, address + origin + 16,
                            address, address + cells, 0, 1)


def ground_heights(data: bytes, x: float, z: float) -> list[float]:
    """Heights of the mesh.sim faces over (x, z), by the game's own test (VA 0x43AE10)."""
    faces, = unpack_from("<I", data, 0)
    header = 8 + faces * 0x40
    left, near, cell_x, cell_z = unpack_from("<4f", data, header)
    width, height = unpack_from("<2I", data, header + 16)
    if not cell_x or not cell_z:
        return []
    column, row = round((x - left) / cell_x), round((z - near) / cell_z)   # fistp
    if not (0 <= column < width and 0 <= row < height):
        return []
    cells = header + 24
    wanted, position = row * width + column, cells + width * height * 8
    for cell in range(wanted):
        position += unpack_from("<H", data, cells + cell * 8)[0] * 2
    found = []
    for face in unpack_from(f"<{unpack_from('<H', data, cells + wanted * 8)[0]}H", data, position):
        corners = unpack_from("<12f", data, 8 + face * 0x40)
        points = [corners[i:i + 3] for i in range(0, 12, 3)]
        if any((x - b[0]) * (a[2] - b[2]) < (z - b[2]) * (a[0] - b[0])
               for a, b in zip(points, points[1:] + points[:1])):
            continue
        normal = unpack_from("<3h", data, 8 + face * 0x40 + 0x34)
        if normal[1]:
            first = points[0]
            found.append(first[1] - (normal[0] * (x - first[0]) + normal[2] * (z - first[2])) / normal[1])
    return found


def ground_cave(cave: int, base: int, count: int, table: int) -> bytes:
    """Code run where the ground query gave up: the same lookup over count meshes at table.

    edi = point, esi = result, [ebp-4] = flag; ends the query itself (its epilogue is repeated).
    """
    code = bytearray()

    def call(rva):
        code.extend(b"\xe8" + pack("<i", base + rva - (cave + len(code) + 5)))
    code += b"\xbb" + pack("<I", table)              # mov ebx, table
    code += b"\xa1" + pack("<I", count)              # mov eax, [count]
    code += b"\x89\x45\x08"                         # mov [ebp+8], eax
    loop = len(code)
    code += b"\x83\x7d\x08\x00\x7e\x00"            # cmp dword ptr [ebp+8], 0; jle miss
    miss = len(code)
    code += b"\x57\x8b\xcb"                         # push edi; mov ecx, ebx
    call(GROUND_CELL)
    code += b"\xff\x75\xfc\x56\x57\x53\x50"        # push flag, result, point, mesh, cell
    call(GROUND_TEST)
    code += b"\x83\xc4\x14\x85\xc0\x75\x00"        # add esp, 0x14; test eax, eax; jne found
    found = len(code)
    code += b"\x83\xc3" + bytes((GROUND_MESH,)) + b"\xff\x4d\x08"   # add ebx, 0x1c; dec [ebp+8]
    code += b"\xeb" + pack("<b", loop - (len(code) + 2))
    code[miss - 1] = len(code) - miss
    code += b"\x33\xc0\xeb\x05"                     # xor eax, eax; jmp done
    code[found - 1] = len(code) - found
    code += b"\xb8\x01\x00\x00\x00"                 # mov eax, 1
    code += b"\x5f\x66\xc7\x46\x50\x00\x00\x5e\x5b\x8b\xe5\x5d\xc3"
    return bytes(code)


def quota_human_cops(rows) -> tuple[int, ...]:
    """Roster slots of the humans who chose Police, at most two, in join order.

    0x10 from the lobby, or the police appearance this setup put there for the last race.
    """
    return tuple(slot for slot, row in enumerate(rows) if row[16] in (PLAYER_POLICE_SKIN, POLICE_LIVERY))[:BE_THE_COP_MAX_HUMAN_COPS]


def role_police_cars(racer_ids) -> list[int]:
    """Police cars for the Choose Car list: the class's, from the racers the dialog listed.

    One class: its police models (the Crown Victoria only in class 5); class 1 has none, so the
    Diablo and the Murcielago. Several classes (no class set): every LAN police model.
    """
    classes = {CAR_CLASSES[car] for car in racer_ids if car in CAR_CLASSES}
    if len(classes) == 1:
        pool = set(POLICE_BY_CLASS.get(classes.pop(), ())) or set(QUOTA_DEFAULT_POLICE)
    else:
        pool = set(PLAYER_POLICE_CARS)
    return [car for car in CAR_ORDER if car in pool]


def quota_sent_car(car: int, racer_ids) -> int:
    """The car to ask the host for when a player picks this police car.

    The host takes the cars of the Choose Car list only (VA 0x4F4AB1: the race's class, never car 7). The police
    cars of class 1 are class 2 cars and class 5 has only car 7: a racer's car of the class stands for each of
    them, in the order of both tables, and quota_police_version turns it back.
    """
    if car in racer_ids:
        return car
    classes = {CAR_CLASSES[other] for other in racer_ids if other in CAR_CLASSES}
    if len(classes) != 1:
        return car
    car_class = classes.pop()
    pool = POLICE_BY_CLASS.get(car_class, ()) or QUOTA_DEFAULT_POLICE
    stands = _stand_in_cars(car_class)
    return stands[pool.index(car)] if car in pool else car


def _stand_in_cars(car_class: int) -> tuple[int, ...]:
    return tuple(car for car in RACERS_BY_CLASS[car_class] if car != CROWN_VICTORIA)


def quota_police_version(car: int, fallback: int, setting: int) -> int:
    """The police car of a player who chose Police: his car, the one it stands for, else the random pick."""
    car_class = _quota_class(setting)
    if not car_class:
        return car if car in PLAYER_POLICE_CARS else fallback
    pool = POLICE_BY_CLASS.get(car_class, ()) or QUOTA_DEFAULT_POLICE
    if car in pool:
        return car
    # Only where no police car is on the host's list; elsewhere a racer's car is just that.
    if not set(pool) & set(_stand_in_cars(car_class)):
        return dict(zip(_stand_in_cars(car_class), pool)).get(car, fallback)
    return fallback


def _lan_lineup_random(car_ids: tuple[int, ...], group: bytes) -> Random:
    return Random(group + pack(f"<{len(car_ids)}I", *car_ids))


def _lan_racer_cars(car_ids: tuple[int, ...], count: int) -> tuple[int, list[int]]:
    host = car_ids[0]
    car_class = CAR_CLASSES[host]
    # The Crown Victoria is loaded as a police vehicle. Its racer initialization
    # failed repeatedly before the native LAN grid finished building.
    eligible = [car for car in RACERS_BY_CLASS[car_class] if car != 7]
    unused = [car for car in eligible if car not in car_ids]
    candidates = unused or eligible
    rng = _lan_lineup_random(car_ids, b"racers")
    cars = rng.sample(candidates, min(count, len(candidates)))
    cars.extend(rng.choices(candidates, k=count - len(cars)))
    return car_class, cars


def _native_police_row(car_selection: int, index: int, patrol_count: int = LAN_PATROL_COUNT) -> bytes:
    row = bytearray(0x54)
    pack_into("<2I", row, 0x08, 1, int(index >= patrol_count))
    pack_into("<I", row, 0x14, 10 + index)
    pack_into("<I", row, 0x3C, car_selection)
    return bytes(row)


def _netstats_row_frame(stack: int, return_address: int, screen: int, name: bytes) -> tuple[int, bytes]:
    # This descriptor belongs only to the UI call. State 0 and slot -1 tell the
    # native renderer to skip race-place lookups. Its scalar stats are zeroed.
    descriptor = bytearray(0x88)
    descriptor[4:4 + len(name)] = name
    pack_into("<h", descriptor, 0x1C, -1)
    frame = stack - len(descriptor) - 5 * 4
    return frame, pack("<5I", return_address, frame + 5 * 4, 0, 0, screen) + descriptor


def _grid_row(handle, address: int) -> dict:
    row = read_words(handle, address, 0x54 // 4)
    if row is None:
        return {"unreadable": True}
    return {"field_00": row[0], "field_04": row[1], "field_08": row[2],
            "police_reserve": row[0x0C // 4] if row[2] else None,
            "grid_index": row[0x14 // 4], "field_34": row[0x34 // 4], "field_3c": row[0x3C // 4],
            "field_40": row[0x40 // 4]}


def struct_iter_unpack(fmt: str, data: bytes):
    import struct as _struct
    return _struct.iter_unpack(fmt, data)


def _flat(a, b):
    """Planar (x, z) direction from a to b, unit length, or None."""
    dx, dz = b[0] - a[0], b[2] - a[2]
    length = (dx * dx + dz * dz) ** 0.5
    return (dx / length, dz / length) if length > 1e-3 else None


class RacingLine:
    """The track's racing line as metres from its first node, in the race direction.

    nodes: (x, y, z). A circuit's line ends where it starts; a point-to-point one has two far ends. Roads cross,
    and run side by side both ways, so a place on it is looked for by height and direction too.
    """

    def __init__(self, nodes):
        self.nodes = list(nodes)
        ends = dist(self.nodes[0], self.nodes[-1]) if self.nodes else 0.0
        self.closed = ends < LINE_CLOSED
        after = self.nodes[1:] + (self.nodes[:1] if self.closed else [])
        self.parts, self.length = [], 0.0            # (metres at a, length, a, b, direction)
        for a, b in zip(self.nodes, after):
            direction, length = _flat(a, b), dist(a, b)
            if direction:
                self.parts.append((self.length, length, a, b, direction))
                self.length += length

    def position(self, point, heading=None) -> tuple[float, float]:
        """(metres, metres beside the line) of the place on the line that belongs to point."""
        best = float("inf"), 0.0, 0.0
        for start, length, a, b, direction in self.parts:
            flat = hypot(b[0] - a[0], b[2] - a[2])
            t = ((point[0] - a[0]) * direction[0] + (point[2] - a[2]) * direction[1]) / flat
            t = min(1.0, max(0.0, t))
            beside = hypot(point[0] - a[0] - t * (b[0] - a[0]), point[2] - a[2] - t * (b[2] - a[2]))
            cost = beside
            if a[1] and b[1]:                         # some nodes of Coastal Parklands have no height
                cost += max(0.0, abs(a[1] + t * (b[1] - a[1]) - point[1]) - LINE_LEVEL)
            if heading:                               # nothing the same way, half at a crossroads, all the other way
                along = heading[0] * direction[0] + heading[1] * direction[1]
                cost += LINE_WRONG_WAY * (1.0 - along / hypot(*heading)) / 2.0
            if cost < best[0]:
                best = cost, start + t * length, beside
        return best[1], best[2]

    def _part(self, metres: float) -> tuple:
        metres = metres % self.length if self.closed else min(self.length, max(0.0, metres))
        start, length, a, b, direction = next(
            (part for part in reversed(self.parts) if part[0] <= metres), self.parts[0])
        return min(1.0, (metres - start) / length), a, b, direction

    def height(self, metres: float) -> float | None:
        t, a, b, _ = self._part(metres)
        return a[1] + (b[1] - a[1]) * t if a[1] and b[1] else None

    def at(self, metres: float) -> tuple[tuple, tuple]:
        """(point, direction) at metres: round again on a circuit, its end on a point-to-point track."""
        t, a, b, direction = self._part(metres)
        return tuple(p + (q - p) * t for p, q in zip(a, b)), direction

    def ahead(self, place: float, other: float) -> float:
        """Metres from place on to other; on a point-to-point track negative when other is behind."""
        return (other - place) % self.length if self.closed else other - place


def level_finish(data: bytes, nodes) -> tuple | None:
    """The finish line's middle (x, y, z) in a level.dat, None when nodes is not its racing line.

    File: nine tables, each a count and its records (the last holds the racing line's nodes, z negated), then
    six point counts and six offsets from there; the sixth kind is the finish (records of 0x24 bytes).
    """
    try:
        offset = 0
        for size in LEVEL_TABLES:
            count, = unpack_from("<I", data, offset)
            table, offset = offset + 4, offset + 4 + count * size
        # All of them: both directions of a circuit have as many nodes and the same first and last one.
        if count < len(nodes) or any(hypot(x - node[0], z + node[2]) > 0.1 for node, (x, _, z) in zip(
                nodes, struct_iter_unpack("<3f", data[table:table + 12 * len(nodes)]))):
            return None
        if not unpack_from("<I", data, offset + 4 * LEVEL_FINISH)[0]:
            return None
        place, = unpack_from("<I", data, offset + 0x18 + 4 * LEVEL_FINISH)
        x, y, z = unpack_from("<3f", data, offset + place)
        return x, y, -z
    except StructError:
        return None


def leading_racer(line: RacingLine, racers: dict) -> tuple:
    """(grid index, metres) of the racer furthest along the line on the start grid."""
    centre = tuple(sum(p[k] for p in racers.values()) / len(racers) for k in range(3))
    _, forward = line.at(line.position(centre)[0])
    front = max(racers, key=lambda g: (racers[g][0] - centre[0]) * forward[0]
                + (racers[g][2] - centre[2]) * forward[1])
    return front, line.position(racers[front], forward)[0]


def plan_police_starts(nodes, racers: dict, count: int, lead: float, gap: float):
    """Police start points along the racing line, `lead` metres ahead of the leading racer.

    nodes: spline points (x, y, z) or their RacingLine; racers: grid index -> start position. Returns
    (front grid, [((x, y, z), (cos, sin)), ...]) where (cos, sin) turns the leading racer's
    heading onto the road direction at that point, or None.
    """
    line = nodes if isinstance(nodes, RacingLine) else RacingLine(nodes)
    if not line.parts:
        return None
    front, metres = leading_racer(line, racers)
    _, start_dir = line.at(metres)
    gaps = list(gap) if isinstance(gap, (list, tuple)) else [gap] * max(0, count - 1)
    places = []
    for step in range(count):
        point, direction = line.at(metres + lead + sum(gaps[:step]))
        places.append((point, line_turn(start_dir, direction)))
    return front, places


def line_turn(start_dir, direction) -> tuple:
    """turn_matrix's arguments from one road direction to another."""
    return (start_dir[0] * direction[0] + start_dir[1] * direction[1],
            start_dir[0] * direction[1] - start_dir[1] * direction[0], start_dir)


def quota_stars(mark, used) -> int:
    """Stars for the kinds of support called since the pursuit started (SUPPORT_STARS)."""
    if mark is None or used is None:
        return 0
    return sum(stars for stars, before, now in zip(SUPPORT_STARS, mark, used) if now > before)


def ai_speed_share(damage: float) -> float:
    return next((share for least, share in AI_DAMAGE_SPEED if damage >= least), 1.0)


def ai_drive_code(cave: int, base: int, table: int) -> bytes:
    """Scale the wanted speed [ebp+8] of a controller (esi) in the table: +0 count, +0x10 (controller, share)."""
    code = (b"\x8b\x0d" + pack("<I", table) + b"\xb8" + pack("<I", table + 0x10)   # mov ecx, [count]; mov eax, entries
            + bytes.fromhex("49" "7812" "3930" "7405" "83c008" "ebf4")   # dec ecx; js end; cmp [eax], esi; je found; next
            + bytes.fromhex("d94508" "d84804" "d95d08")                  # found: [ebp+8] *= [eax+4]
            + AI_DRIVE_CODE)
    return code + b"\xe9" + pack("<i", base + AI_DRIVE_NEXT - (cave + len(code) + 5))


def _cave(cave: int, base: int, parts) -> bytes:
    """Machine code at cave from hex text, 32-bit values, and (hex text, RVA) for a rel32 jump or call."""
    code = bytearray()
    for part in parts:
        if isinstance(part, str):
            code += bytes.fromhex(part)
        elif isinstance(part, int):
            code += pack("<I", part)
        else:
            code += bytes.fromhex(part[0])
            code += pack("<i", base + part[1] - (cave + len(code) + 4))
    return bytes(code)


def cuffo_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """The arrest bar for a chased racer, and {RVA: jump into it}.

    data: +0 the racer's actor (0: off), +4 stars, +8 1 for the meter at +0x10 instead of the actor's own.
    """
    viewer = _cave(cave, base, (
        "833d", data, "00", "7422",                 # cmp dword [data], 0; je native
        "8b0d", data, "33f6", "894df0",             # mov ecx, [data]; xor esi, esi; mov [ebp-0x10], ecx
        "833d", data + 8, "00", ("0f84", CUFFO_READ),
        "b8", data + 0x10, ("e9", CUFFO_METER),     # mov eax, meter
        CUFFO_CODE[0x053A55].hex(), ("e9", CUFFO_NATIVE)))
    place = cave + len(viewer)
    stars = _cave(place, base, (
        "833d", data, "00", "7408", "a1", data + 4, "8945f8",      # mov eax, [data+4]; mov [ebp-8], eax
        CUFFO_CODE[0x053B0C].hex(), ("e9", CUFFO_STARS_NEXT)))
    return viewer + stars, {
        0x053A55: b"\xe9" + pack("<i", cave - (base + 0x053A55 + 5)) + b"\x90",
        0x053B0C: b"\xe9" + pack("<i", place - (base + 0x053B0C + 5)) + b"\x90"}


def helicopter_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See HELICOPTER_CODE. data: +0 and +4 the helicopters flown by other PCs."""
    def rotor(field: int):                          # shown: [[esi+field]+0x50]+0x2D9 = 1, where they exist
        return ("8b86", field, "85c0740e", "8b4050", "85c07407", "c680d902000001")
    def listed(skip: int):                          # cmp ecx, [data]; je; cmp ecx, [data+4]; je: over skip bytes
        return "3b0d", data, f"74{skip + 8:02x}", "3b0d", data + 4, f"74{skip:02x}"
    fly = _cave(cave, base, (
        *listed(5), ("e9", 0x0B2210),
        "568bf1", "8b8e", 0x170, ("e8", 0x033870),                 # the picture follows the body
        "d905", base + 0x29A044, "d886", 0x678,                    # rotor angle, below 360
        "d815", base + 0x25D8D8, "dfe0f6c4017506", "d825", base + 0x25D8D8, "d99e", 0x678,
        "8bce", ("e8", 0x0B25C0), "8bce", ("e8", 0x0B2880),
        *rotor(0x174), *rotor(0x178), "5ec3"))
    think = cave + len(fly)
    first = _cave(think, base, (*listed(2), "eb01", "c3", "568bf18a86", 0xD4, ("e9", 0x0B1A69)))
    second = _cave(think + len(first), base, (*listed(2), "eb03", "c20400", "568bf1", ("e8", 0x0CCBC0), ("e9", 0x0B2558)))
    return fly + first + second, {
        0x0B4391: b"\xe8" + pack("<i", cave - (base + 0x0B4391 + 5)),
        0x0B1A60: b"\xe9" + pack("<i", think - (base + 0x0B1A60 + 5)) + b"\x90" * 4,
        0x0B2550: b"\xe9" + pack("<i", think + len(first) - (base + 0x0B2550 + 5)) + b"\x90" * 3}


def radar_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See RADAR_CODE. data: +0 1 in Be the Cop, +4 how many police cars of other PCs, +8 their actors."""
    seen = _cave(cave, base, (
        "833d", data, "00", "740e", "80bf", COP_SIREN_FLAG, "00", "7405", "b001", "c20400",
        ("e9", RADAR_CHASING)))
    place = cave + len(seen)
    # ZF set when the actor in edx is in the list
    scan = _cave(place, base, ("8b0d", data + 4, "85c9", "740d", "3b148d", data + 4, "7403", "49", "ebf0", "c3",
                               "85e4", "c3"))
    colour_at = place + len(scan)
    colour = _cave(colour_at, base, (
        "8b542408", ("e8", place - base), "7405", ("e9", RADAR_COLOUR),
        "80ba", COP_SIREN_FLAG, "00", "b8", RADAR_IDLE, "7419",
        "a1", base + RADAR_CLOCK, "99", "b9", 30, "f7f9", "33c0", "83fa0f", "7d05", "b8", RADAR_CHASE,
        "8b4c2404", "8901", "8bc1", "c20800"))
    shape_at = colour_at + len(colour)
    shape = _cave(shape_at, base, (
        "51", "8b54240c", ("e8", place - base), "59", "750a", "8d81", RADAR_COP_SHAPE, "89442410",
        ("e9", RADAR_DRAW)))
    return seen + scan + colour + shape, {
        rva: b"\xe8" + pack("<i", target - (base + rva + 5))
        for rva, target in zip(RADAR_CODE, (cave, colour_at, shape_at))}


def racer_spikes_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See RACER_SPIKES_CODE. data: 1 in Be the Cop."""
    code = _cave(cave, base, (
        "833d", data, "00", "7411", "8139", base + AI_RACER_VTABLE, "7509",     # another class: only its own step
        "51", ("e8", SPIKE_TEST), "59", "8b11", "ffa2", 0xA0))
    rva, = RACER_SPIKES_CODE
    return code, {rva: b"\xe8" + pack("<i", cave - (base + rva + 5)) + b"\x90"}


def roadblock_call_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See ROADBLOCK_CALL_CODE. data: +0 1 in Be the Cop."""
    code = _cave(cave, base, ("833d", data, "00", "7405", "ba", 2, "89974c020000", "c3"))
    rva, = ROADBLOCK_CALL_CODE
    return code, {rva: b"\xe8" + pack("<i", cave - (base + rva + 5)) + b"\x90"}


def race_type_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See RACE_TYPE_SPRINT. data: +0 the race type shown last on a point-to-point track, -1 on a circuit."""
    sprint = _cave(cave, base, (
        "8bcf", ("e8", TOGGLE_VALUE), "83f801", "7518",                         # not Lap Knockout: keep it
        "33c0", "833d", data, "00", "7505", "b8", BE_THE_COP_RACE_KIND,         # 0, after Single Race 10
        "50", "8bcf", ("e8", TOGGLE_SET_VALUE),
        "8bcf", ("e8", TOGGLE_VALUE), "a3", data,
        "6a01", "8bcf", ("e8", GUI_ENABLE), ("e9", RACE_TYPE_SPRINT_NEXT)))
    place = cave + len(sprint)
    circuit = _cave(place, base, (
        "c705", data, 0xFFFFFFFF, "8bcf", ("e8", TOGGLE_VALUE), ("e9", RACE_TYPE_CIRCUIT_NEXT)))
    here = place + len(circuit)
    host = _cave(here, base, (
        "6a016a078bce", ("e8", SET_RACE_OPTION), "837b38", f"{BE_THE_COP_RACE_KIND:02x}", "7403", "897b38",
        ("e9", HOST_SPRINT_NEXT)))
    return sprint + circuit + host, {HOST_SPRINT_LISTED: b"\x90" * 3, **{
        rva: (b"\xe9" + pack("<i", there - (base + rva + 5))).ljust(len(RACE_TYPE_SPRINT_CODE[rva]), b"\x90")
        for rva, there in ((RACE_TYPE_SPRINT, cave), (RACE_TYPE_CIRCUIT, place), (HOST_SPRINT, here))}}


def racer_paint_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See RACER_PAINT_CODE. data: +0 1 in Be the Cop, +4 a number for each of the 16 slots."""
    code = _cave(cave, base, (
        "833d", data, "00", "741f", "8b5508", "83fa10", "7317",                 # edx = [ebp+8], the slot
        "83793c00", "7e11", "8b0495", data + 4, "33d2", "f7713c", "8bc2", "c20400",
        ("e9", RACER_PAINT)))
    rva, = RACER_PAINT_CODE
    return code, {rva: b"\xe8" + pack("<i", cave - (base + rva + 5))}


def siren_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """See SIREN_CODE."""
    code = _cave(cave, base, (
        "8b5f0c", "837f1803", ("0f84", COP_REMOTE_SIREN_PATH),
        "80ba", COP_SIREN_FLAG, "00", ("0f85", COP_REMOTE_SIREN_PATH), ("e9", COP_REMOTE_HORN_PATH)))
    rva, = SIREN_CODE
    return code, {rva: b"\xe9" + pack("<i", cave - (base + rva + 5)) + b"\x90" * 2}


def cop_units_code(cave: int, base: int, data: int) -> tuple[bytes, dict]:
    """The per-cop code (see COP_BACKUP) at cave and the jumps into it, {RVA: bytes}.

    data: +0 cars in the patrol list (0: off), +4 the driver's backup index, +8 and +0xC the AI cops',
    +0x10 human drivers (0: the game's own radio numbers), +0x14 the local driver's radio channel,
    +0x18 up to six units of the other PC, +0x30 up to two police drivers of other PCs,
    +0x38 up to 14 racers who are out (arrested or finished).
    """
    code = bytearray()
    fixes, labels = [], {}

    def emit(text: str, *values: int) -> None:
        code.extend(bytes.fromhex(text) + pack(f"<{len(values)}I", *values))

    def jump(text: str, target) -> None:       # rel32 to a label or an RVA
        code.extend(bytes.fromhex(text) + bytes(4))
        fixes.append((len(code), target))

    labels["backup"] = len(code)
    emit("558bec0fb75150")                     # push ebp; mov ebp, esp; movzx edx, word [ecx+0x50]
    emit("3b15", data)                         # cmp edx, [data]
    jump("0f85", COP_BACKUP_NEXT)
    emit("8b45088b401c5657")                   # mov eax, [ebp+8]; mov eax, [eax+0x1C]; push esi; push edi
    emit("8b35", data + 4)                     # mov esi, [data+4]
    emit("3b017506" "8b35", data + 8)          # cmp eax, [ecx]; jne +6; mov esi, [data+8]
    emit("3b41047506" "8b35", data + 12)       # cmp eax, [ecx+4]; jne +6; mov esi, [data+0xC]
    emit("3bf2")                               # cmp esi, edx
    jump("0f83", COP_BACKUP_NONE)
    emit("8b34b1" "83be3c02000000")            # mov esi, [ecx+esi*4]; cmp dword [esi+0x23C], 0
    jump("0f85", COP_BACKUP_NONE)
    jump("e9", COP_BACKUP_TAKE)

    labels["channel"] = len(code)
    emit("833d", data + 16)
    emit("00")                                 # cmp dword [data+0x10], 0
    jump("0f85", "own")
    code.extend(COP_CHANNEL_CODE)
    jump("e9", COP_CHANNEL_NEXT)
    labels["own"] = len(code)
    emit("8b442408" "0305", data + 16)         # mov eax, [esp+8]; add eax, [data+0x10]
    emit("83f803" "7605" "b8", 3)              # cmp eax, 3; jbe +5; mov eax, 3
    emit("807c240400" "7406")                  # cmp byte [esp+4], 0; je player
    emit("894144" "c20800")                    # mov [ecx+0x44], eax; ret 8
    emit("894140" "8b542408" "895148" "c6413400" "c20800")

    labels["voice"] = len(code)                # eax = the pursuit's first unit, no driver of this PC
    emit("833d", data + 16)
    emit("00")
    emit("750783c8ff5dc20400")                 # jne +7; or eax, -1; pop ebp; ret 4
    emit("8b80", COP_PATROL_INDEX)             # mov eax, [eax+0x234]
    emit("0305", data + 16)
    emit("83f803" "7605" "b8", 3)
    emit("5dc20400")
    labels["mine"] = len(code)
    emit("a1", data + 0x14)                    # mov eax, [channel]
    emit("5dc20400")
    # Called in place of the compare: the zero flag is set for an idle unit of this PC.
    labels["pick"] = len(code)
    emit("51" "b9", OTHER_UNITS_MOST)          # push ecx; mov ecx, 6
    emit("3b348d", data + OTHER_UNITS - 4)     # next: cmp esi, [others + ecx * 4 - 4]
    emit("740c" "49" "75f4")                   # je other; dec ecx; jne next
    emit("59" "83be3c02000000" "c3")           # pop ecx; cmp dword [esi+0x23C], 0; ret
    emit("59" "85e4" "c3")                     # other: pop ecx; test esp, esp; ret
    labels["load"] = len(code)
    emit("51" "b9", OTHER_UNITS_MOST)
    emit("3b3c8d", data + OTHER_UNITS - 4)     # cmp edi, [others + ecx * 4 - 4]
    emit("740b" "49" "75f4")
    emit("59" "8b973c020000" "c3")             # pop ecx; mov edx, [edi+0x23C]; ret
    emit("59" "ba", 1)                         # other: edx = 1, busy
    emit("c3")
    labels["refuse"] = len(code)
    code.extend(PURSUIT_REFUSE_CODE)           # mov cl, [eax+0x254]: 1 refuses the pursuit
    emit("52" "ba", 2 + CLOSED_CASES_MOST)     # push edx; mov edx, 16
    emit("3b3495", data + OTHER_DRIVERS - 4)   # next: cmp esi, [drivers + edx * 4 - 4]
    emit("7405" "4a" "75f4")                   # je refuse; dec edx; jne next
    emit("5a" "c3" "b101" "5a" "c3")           # pop edx; ret; refuse: mov cl, 1; pop edx; ret
    for end, target in fixes:
        there = cave + labels[target] if isinstance(target, str) else base + target
        pack_into("<i", code, end - 4, there - (cave + end))

    def to(rva: int, label: str, size: int, opcode: bytes = b"\xe9") -> bytes:
        return (opcode + pack("<i", cave + labels[label] - (base + rva + 5))).ljust(size, b"\x90")
    voice = bytes.fromhex("3b81c84801007507" "6a01585dc20400")   # cmp eax, [ecx+0x148C8]; jne; return 1
    return bytes(code), {
        COP_BACKUP: to(COP_BACKUP, "backup", len(COP_BACKUP_CODE)),
        COP_CHANNEL: to(COP_CHANNEL, "channel", len(COP_CHANNEL_CODE)),
        COP_VOICE: (voice + to(COP_VOICE + len(voice), "voice", 5)).ljust(len(COP_VOICE_CODE), b"\x90"),
        PURSUIT_REFUSE: to(PURSUIT_REFUSE, "refuse", len(PURSUIT_REFUSE_CODE), b"\xe8"),
        DRIVER_VOICE: to(DRIVER_VOICE, "mine", len(DRIVER_VOICE_CODE)),
        **{rva: to(rva, "pick", len(UNIT_PICK_CODE), b"\xe8") for rva in UNIT_PICKS},
        **{rva: to(rva, "load", len(UNIT_LOAD_CODE), b"\xe8") for rva in UNIT_LOADS}}


def turn_matrix(m, cos: float, sin: float, heading):
    """Turn a 3x3 orientation (9 floats) about the vertical axis in the (x, z) plane.

    The car's axes are the rows or the columns; the set that holds a vector along `heading`
    (the road direction at the leading racer, whose matrix this is) is the one turned.
    """
    rows = [m[0:3], m[3:6], m[6:9]]
    cols = [m[0::3], m[1::3], m[2::3]]
    def along(vectors):
        best = 0.0
        for x, _, z in vectors:
            length = (x * x + z * z) ** 0.5
            if length > 1e-3:
                best = max(best, abs(x * heading[0] + z * heading[1]) / length)
        return best
    def turn(v):
        x, y, z = v
        return (x * cos - z * sin, y, x * sin + z * cos)
    if along(rows) >= along(cols):
        out = [turn(r) for r in rows]
        return tuple(v for r in out for v in r)
    out = [turn(c) for c in cols]
    return tuple(out[c][r] for r in range(3) for c in range(3))


class LogWriter:
    """The session's log, written by a thread of its own.

    Opening the file for every line cost the stopped game 4 to 8 ms each time, more as the file grew, and one
    radio message writes up to ten lines at once.
    """

    def __init__(self, path: Path):
        self.path = path
        self.lines = Queue()
        self.thread = None

    def open(self, *_, **__):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def write(self, text: str) -> None:
        if self.thread is None:
            self.thread = Thread(target=self._run, name="log", daemon=True)
            self.thread.start()
            atexit.register(self.close)
        self.lines.put(text)

    def _run(self) -> None:
        with self.path.open("a", encoding="utf-8") as file:
            while (text := self.lines.get()) is not None:
                file.write(text)
                if self.lines.empty():
                    file.flush()

    def close(self) -> None:
        """Write what is left."""
        thread, self.thread = self.thread, None
        if thread is not None:
            self.lines.put(None)
            thread.join(5)


def read_through(paths) -> None:
    """Read files once, so that the system has them in memory when the game wants a piece in the middle of a race."""
    for path in paths:
        try:
            with path.open("rb") as file:
                while file.read(1 << 20):
                    pass
        except OSError:
            continue


class RaceSetupTrace:
    def __init__(self, report: Path, native_lan_bot: bool = False,
                 native_lan_traffic: bool = False, native_lan_police: bool = False,
                 lan_setup_10s: bool = False, sync_settings: tuple[str, bytes] | None = None,
                 game_dir: Path | None = None, shared_police: bool = False,
                 lan_be_the_cop: bool = False, lan_be_the_cop_menu: bool = False):
        self.report = LogWriter(report)
        self.lan_be_the_cop_menu = lan_be_the_cop_menu
        self.race_type_injecting = False
        self.ground_page = 0
        self.cop_units_page = 0
        self.ai_drive_page = 0
        self.cop_units = {}
        self.closed_cases = None                 # who is out, as the patched code has it
        self.other_units = None
        self.quota_ai_calls = {}
        self.quota_ai_used = {}
        self.quota_backup_checks = []
        self.quota_helicopters = None
        self.quota_helicopter_held = {}
        self.quota_roadblock_held = {}
        self.quota_roadblock_yield = False
        self.ai_damage = {}
        self.ai_speed_shares = {}
        self.bust_rule_set = False
        self.flat_tyres = {}
        self.tyre_check_at = 0.0
        self.ground_track = 0
        self.ground_parts = []
        self.ground_folder, self.finish_seen = None, (None, None)
        self.ground_data = 0
        self.ground_size = 0
        self.quota_config = 0
        self.quota_patrol_slots = set()
        self.quota_racer_slots = ()
        self.quota_race = False
        self.quota_police_slots = frozenset()
        self.quota_speeder_humans = frozenset()
        self.quota_bust_queue = deque()
        self.quota_applied = set()
        self.quota_replaying = False
        self.quota_arrest_pending = None
        self.quota_hold = None
        self.quota_speeder_slots = frozenset()
        self.quota_end_allowed = False
        self.quota_busted = set()
        self.quota_shown = {}
        self.quota_show_at = 0.0
        self.quota_far = {}
        self.quota_local_police = None
        self.quota_enabled = set()
        self.quota_start_logged = False
        self.quota_eliminate = deque()
        self.quota_finished = set()
        self.quota_cuffo_actor = 0
        self.cuffo_page, self.cuffo_shown = 0, (0, 0, None)
        self.helicopter_page, self.helicopters_listed = 0, ()
        self.chases_at = 0.0
        self.quota_chases, self.quota_own_stars = {}, None
        self.frame_costs, self.frame_costs_at, self.last_frame = {}, None, None
        self.frame_gaps = []
        self.this_frame, self.longest_frame, self.tick_parts, self.frame_passed = {}, (0.0, {}), {}, False
        self.checked_probes = set()
        self.quota_slow_at = float("-inf")
        self.quota_slow_gap, self.quota_slow_cost, self.quota_slow_turn = QUOTA_SLOW_SECONDS, 0.0, False
        self.frame_cpu = 0.0
        self.quota_finish = {}
        self.quota_support_mark = None
        self.quota_stars = 0
        self.quota_support_seen = None
        self.quota_support_left = (10, 10, 10)
        self.quota_ai_police = frozenset()
        self.quota_hunt_at = 0.0
        self.suspect_entries = None
        self.quota_all_police = frozenset()
        self.quota_damage = {}
        self.quota_contacts = set()
        self.quota_damage_at = None
        self.quota_damage_logged = 0
        self.quota_damage_done = set()
        self.quota_hurt = self.quota_hit = self.quota_safe_since = None
        self.quota_laps = {}
        self.quota_catch_up_held = False
        self.quota_catch_up_at = float("-inf")
        self.role_call = None
        self.role_name = 0
        self.role_control = 0
        self.role_transmission = 0
        self.role_filling = False
        self.role_chain = None
        self.hud_message_hidden = False
        self.role_chain_context = None
        self.role_racer_ids = None
        self.role_shown = ROLE_RACER
        self.quota_patrol_targets = {}
        self.quota_patrols_placed = set()
        self.quota_patrol_since = None
        self.quota_patrol_spawns = None
        self.quota_host_units = frozenset()
        self.quota_roadblock_slots = frozenset()
        self.quota_local_racer = None
        self.copy_tyres = {}
        self.radar_page = self.siren_page = 0
        self.racer_spikes_page = self.racer_paint_page = self.roadblock_call_page = 0
        self.race_type_page = 0                  # the host's options dialog: see RACE_TYPE_SPRINT
        self.quota_rest = {}
        self.quota_map_since, self.quota_map_at, self.quota_map_wrong, self.quota_map_loads = None, 0.0, None, 0
        self.radar_listed = None
        self.sirens_at = 0.0
        self.sirens_logged = None
        self.quota_safe_since = None        # since when nobody chases or touches him
        self.quota_hurt = None              # this PC's human racer: (velocity, point) of the last look
        self.quota_hit = None
        self.quota_patrol_basis = self.quota_patrol_from = None
        self.quota_siren_at = 0.0
        self.quota_grid_config = 0
        self.quota_grid_flags = []
        self.quota_grid_pass = 0
        self.quota_grid_world = 0
        self.armed = {}
        self.native_lan_bot = native_lan_bot
        self.native_lan_traffic = native_lan_traffic
        self.native_lan_police = native_lan_police
        self.shared_police = shared_police
        self.lan_be_the_cop = lan_be_the_cop
        self.cop_grid_config = 0
        self.game_pid = 0
        self.cop_controls = False
        self.cop_siren = False
        self.cop_siren_key_down = False
        self.cop_audio_actor = 0
        self.cop_hold = None
        self.cop_arrest_event = None
        self.cop_arrested = False
        self.cop_notice_until = 0.0
        self.cop_hud_seen = False
        self.physical_patrols = False
        self.remote_patrols = {}
        self.paired_pursuit = False
        self.step_offset = None
        self.bust_told = False
        self.remote_busts = deque()
        self.lan_setup_ms, self.lan_setup_logged, self.lan_setup_players = LAN_SETUP_MILLISECONDS, None, None
        self.local_patrol_slots = set()
        self.foreign_patrols = set()
        self.last_pursuit_replicas = ()
        self.patrol_seed_points = {}
        self.patrol_seed_at = 0.0
        self.pursuit_motion = {}
        self.pursuit_motion_at = 0.0
        self.last_hazard_capture = ()
        self.last_hazard_replication = ()
        self.lan_setup_10s = lan_setup_10s
        self.bot_rows = ()
        self.previous_bots = {}
        self.netstats_bots = {}
        self.netstats_call = None
        self.netstats_logged = False
        self.observer_ticks = 0
        self.observer_call = None
        self.hazard_call = None
        self.remote_spikes = {}
        self.remote_helicopters = {}
        self.placed_spikes = {}
        self.placed_roadblock_cars = {}
        self.remote_projectiles = {}
        self.projectile_effects = deque(maxlen=64)
        self.projectile_hits = deque(maxlen=32)
        self.projectile_shakes = deque(maxlen=8)
        self.radio_queue = deque(maxlen=32)
        self.radio_archives = {}
        self.radio_clips = {}
        self.radio_pending = None
        self.radio_holds = {}
        self.tire_state = {}
        self.visual_tire_masks = (0,) * 24
        self.flat_visual_pending = None
        self.flat_visual_restore = {}
        self.puncture_sounds = {}
        self.tire_role_at = 0.0
        self.wheel_fx_world = 0
        self.wheel_fx_at = {}
        self.skid_render_at = 0.0
        self.wheel_fx_playback = deque(maxlen=192)
        self.game_dir = game_dir
        self.projectile_impulse = None
        self.projectile_collision = {}
        self.projectile_collision_audio = {}
        self.shared_racers = ()
        self.last_pending_finish = ()
        self.police_rows = ()
        self.previous_police = {}
        self.police_calls_remaining = 0
        self.traffic_config = None
        self.traffic_remaining = 0
        self.traffic_cars = ()
        self.busted = False
        self.prepared_grid = None
        self.sync_settings = sync_settings
        self.sync_started = 0.0
        self.sync = None
        self.sync_config = 0
        self.sync_cars = ()
        self.sync_actors = {}
        self.vehicle_render_poses = {}
        self.world_step = 0
        self.authoritative_vehicle_samples = {}
        self.sync_notices = deque(maxlen=3)
        self.sync_reported = False
        self.sync_failed = False
        self.sync_last_pose = None
        self.last_sync_status = None
        self.sync_metrics_at = 0.0
        self.sync_applied_count = 0
        self.traffic_correction_max = 0.0

    def _close_sync(self) -> None:
        if self.sync is not None:
            self.sync.close()
        self.sync = None
        self.cop_controls = False
        self.cop_siren = False
        self.cop_siren_key_down = False
        self.cop_audio_actor = 0
        self.cop_hold = None
        self.cop_arrest_event = None
        self.cop_arrested = False
        self.cop_notice_until = 0.0
        self.cop_hud_seen = False
        self.sync_config = 0
        self.sync_cars = ()
        self.sync_actors.clear()
        self.bust_told = False
        self.remote_busts.clear()
        self.vehicle_render_poses.clear()
        self.authoritative_vehicle_samples.clear()
        self.physical_patrols = False
        self.remote_patrols.clear()
        self.paired_pursuit = False
        self.local_patrol_slots.clear()
        self.foreign_patrols.clear()
        self.last_pursuit_replicas = ()
        self.patrol_seed_points = {}
        self.patrol_seed_at = 0.0
        self.pursuit_motion = {}
        self.pursuit_motion_at = 0.0
        self.last_hazard_capture = ()
        self.last_hazard_replication = ()
        self.remote_spikes.clear()
        self.placed_spikes.clear()
        self.remote_helicopters.clear()
        self.placed_roadblock_cars.clear()
        self.remote_projectiles.clear()
        self.projectile_effects.clear()
        self.projectile_hits.clear()
        self.projectile_shakes.clear()
        self.radio_queue.clear()
        self.radio_pending = None
        self.radio_holds.clear()
        self.tire_state.clear()
        self.visual_tire_masks = (0,) * 24
        self.flat_visual_pending = None
        self.puncture_sounds = {}
        self.tire_role_at = 0.0
        self.wheel_fx_world = 0
        self.wheel_fx_at.clear()
        self.skid_render_at = 0.0
        self.wheel_fx_playback.clear()
        self.projectile_impulse = None
        self.projectile_collision = {}
        self.projectile_collision_audio = {}
        self.sync_notices.clear()
        self.sync_reported = False
        self.sync_failed = False
        self.sync_last_pose = None
        self.last_sync_status = None
        self.sync_metrics_at = 0.0
        self.sync_applied_count = 0
        self.traffic_correction_max = 0.0

    def _sync_status(self, now: float) -> str:
        if self.sync is None:
            if self.sync_failed:
                return "LAN Sync: setup error"
            return "LAN Sync: waiting" if self.sync_settings else "LAN Sync: off"
        if self.sync.hosting:
            count = len(self.sync.peers)
            if count:
                return f"LAN Sync: {count} {'peer' if count == 1 else 'peers'}"
            return self._sync_waiting(now)
        received = self.sync.last_received
        if received is None:
            return self._sync_waiting(now)
        if now - received >= SESSION_TIMEOUT:
            return "LAN Sync: signal lost"
        if self.sync_last_pose is None or now - self.sync_last_pose >= SESSION_TIMEOUT:
            return "LAN Sync: no poses"
        return "LAN Sync: live"

    def _sync_waiting(self, now: float) -> str:
        """Nobody has answered: right after the start that is normal, later the players have to know."""
        if now - self.sync_started < SYNC_PATIENCE:
            return "LAN Sync: waiting"
        problems = self.sync.problems
        return f"LAN Sync: {max(problems, key=problems.get)}" if problems else "LAN Sync: NOT CONNECTED"

    def _start_sync(self, handle, base: int, state: int) -> dict:
        if not (self.sync_settings and self.sync_config and self.sync_cars and state):
            return {}
        network, server, client = read_words(handle, state + 0x68, 3) or (0, 0, 0)
        if not all((network, server, client)):
            return {}
        hosting, = read_words(handle, server + 0x2C, 1) or (0,)
        if not hosting and read_words(handle, client + 0x44, 1) in (None, (0,)):
            return {}
        level, = read_words(handle, state + 0x18, 1) or (0,)
        count, = (read_words(handle, level + 0x3C, 1) if level else None) or (0,)
        records, = (read_words(handle, level + 0x54, 1) if level else None) or (0,)
        if not records or not 1 <= count <= 24:
            return {"status": "stock track identity unavailable"}
        first = read_words(handle, records, 3)
        last = read_words(handle, records + (count - 1) * 0x24, 3)
        if first is None or last is None:
            return {"status": "stock track identity unreadable"}
        identity, client_state = read_words(handle, client + 0x178, 2) or (0xFFFFFFFF, 0)
        racing_client = client_state & 0xFFFF == 9 and identity >> 16 < LAN_MAX_HUMANS
        self.cop_controls = self.cop_controls and bool(
            hosting or (racing_client and identity >> 16 == SUSPECT_SLOT))
        track = pack("<7I", count, *first, *last)
        if self.cop_controls:
            track += COP_SIGNATURE
        if self.quota_race:
            track += QUOTA_SIGNATURE   # peers must run the same Be the Cop race code
        try:
            self.sync = LanVehicleSync(bool(hosting), self.sync_settings, self.sync_cars, track)
            self.sync_started = monotonic()
        except OSError as error:
            return {"status": "socket unavailable", "error": str(error)}
        first_row = self.sync_config + 0xF8
        self.physical_patrols = (self.native_lan_police or self.quota_race) and (bool(hosting) or racing_client)
        self.paired_pursuit = (self.physical_patrols and len(self.sync_cars) == 2
                               and len(self.previous_police) == (len(self.police_rows) if self.quota_race
                                                                 else PAIRED_POLICE_COUNT))
        if self.paired_pursuit:
            owner = 0 if hosting else 1
            self.local_patrol_slots = {(address - first_row) // 0x54
                                       for index, address in enumerate(sorted(self.previous_police))
                                       if index % 2 == owner}
            if self.quota_race:
                slots = {(address - first_row) // 0x54 for address in self.previous_police}
                self.local_patrol_slots = slots & self.quota_host_units if hosting else slots - self.quota_host_units
        roster = [(RACER, self.previous_bots)]
        if self.shared_police or self.physical_patrols:
            roster.append((POLICE, self.previous_police))
        for kind, entries in roster:
            for address, row in entries.items():
                slot = (address - first_row) // 0x54
                if 0 <= slot < 24 and row[15] < 38:
                    self.sync_actors[slot] = kind, row[15]
        self._arm(handle, base, LAN_CLIENT_TICK)
        self._patch(handle, base, ARREST_SCENE, True)
        if self.physical_patrols and (not hosting or self.paired_pursuit):
            self._arm(handle, base, PLACE_ROADBLOCK_CAR)
            self._arm(handle, base, SET_ACTOR_ENABLED)
        if self.paired_pursuit:
            for entry in POLICE_POOL_SELECTORS:
                self._arm(handle, base, entry)
        if self.native_lan_police or self.quota_race:
            self._arm(handle, base, SPEECH_SAMPLE)
        if self.native_lan_police and self.shared_police:
            self._arm(handle, base, SPIKE_CONTACT)
            offsets = POLICE_SYNC_EVENTS if hosting else (0x0AC09E,)
            for offset in offsets:
                self._arm(handle, base, offset)
            if hosting:
                for offset in (*PROJECTILE_AUDIO_PROBES, PROJECTILE_COLLISION, PROJECTILE_IMPULSE_START):
                    self._arm(handle, base, offset)
            else:
                self._arm(handle, base, PROJECTILE_LOCAL_LAUNCH)
        return {"role": "host" if hosting else "client", "actors_at_grid": len(self.sync_actors),
                "be_the_cop_controls": self.cop_controls,
                "police_scope": "paired" if self.paired_pursuit else "shared" if self.shared_police else
                "physical_patrols" if self.physical_patrols else "local",
                "local_patrol_slots": sorted(self.local_patrol_slots)}

    def _sync_event(self, handle, base: int, kind: int) -> None:
        if self.sync is None or (not self.shared_police and kind != BUSTED):
            return
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        client, = (read_words(handle, state + 0x70, 1) if state else None) or (0,)
        identity, = (read_words(handle, client + 0x178, 1) if client else None) or (0xFFFFFFFF,)
        slot = identity >> 16
        player = slot if kind == BUSTED and slot < LAN_MAX_HUMANS else UNKNOWN_PLAYER
        self.sync.note(kind, player)
        if self.sync.hosting:
            self._display_sync_event(self.sync.events[-1], monotonic())
        self._sync_tick(handle, base)

    def _display_sync_event(self, event, now: float) -> None:
        number, kind, player = event[:3]
        if kind in PROJECTILE_EVENTS:
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_projectile", "sequence": number,
                                       "event": EVENT_LABELS[kind], "target_slot": player,
                                       "position": event[3:6],
                                       "impulse": event[6:9] if kind == PROJECTILE_IMPACT else (),
                                       "effects": bool(event[9]) if kind == PROJECTILE_IMPACT else True}) + "\n")
            return
        if kind == TIRE_PUNCTURE:
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_tire_puncture", "sequence": number,
                                       "target_slot": player, "new_wheels": event[3]}) + "\n")
            return
        label = EVENT_LABELS[kind]
        suffix = "" if player == UNKNOWN_PLAYER else f" P{player + 1}"
        if kind in QUOTA_EVENTS:
            police, suspect = quota_slots(player)
            suffix = f" #{suspect + 1}" + (f" by #{police + 1}" if police >= 0 else "")
        self.sync_notices.append(((label + suffix).encode("ascii"), now + 10))
        with self.report.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"probe": "lan_sync_event", "sequence": number,
                                   "event": label, "player_slot": player}) + "\n")

    @staticmethod
    def _roadblock_table(handle, base: int):
        count, table = read_words(handle, base + POLICE_MANAGER + 0x80, 2) or (0, 0)
        return table, count if table and 0 < count <= 255 else 0

    @staticmethod
    def _spike_pool(handle, base: int):
        spikes = read_words(handle, base + POLICE_MANAGER + 0x88, 2) or (0, 0)
        for slot, strip in zip(SPIKE_SLOTS, spikes):
            if not strip or read_words(handle, strip, 1) != (base + SPIKE_VTABLE,):
                continue
            body, owner, flags = read_words(handle, strip + 0xE0, 3) or (0, 0, 0)
            if body and owner and read_words(handle, owner + 0x50, 1) == (body,):
                yield slot, (strip, body, flags & 0xFF)

    @staticmethod
    def _helicopter_pool(handle, base: int):
        pool = read_words(handle, base + HELICOPTER_POOL, 3) or (0, 0, 0)
        if not 1 <= pool[2] <= len(HELICOPTER_SLOTS):
            return
        for slot, heli in zip(HELICOPTER_SLOTS, pool[:pool[2]]):
            if not heli or read_words(handle, heli, 1) != (base + HELICOPTER_VTABLE,):
                continue
            flags, = read_words(handle, heli + 0x15C, 1) or (0,)
            body, = read_words(handle, heli + 0x144, 1) or (0,)
            visual, = read_words(handle, heli + 0x170, 1) or (0,)
            if body and visual and read_words(handle, visual + 0x50, 1) == (body,):
                yield slot, (heli, body, visual, flags & 0xFFFF)

    @staticmethod
    def _projectile_pool(handle, base: int):
        pool = read_words(handle, base + HELICOPTER_POOL + 0x0C, 6)
        if not pool or not 1 <= pool[-1] <= len(PROJECTILE_SLOTS):
            return
        for slot, projectile in zip(PROJECTILE_SLOTS, pool[:pool[-1]]):
            if (not projectile
                    or read_words(handle, projectile, 1) != (base + PROJECTILE_VTABLE,)):
                continue
            body, index, state, visual = read_words(handle, projectile + 0xE0, 4) or (0, 0, 0, 0)
            if not visual or index != slot - PROJECTILE_SLOTS.start:
                continue
            active, = read_words(handle, projectile + 0x104, 1) or (0,)
            if body and read_words(handle, visual + 0x50, 1) == (body,):
                yield slot, (projectile, body, visual, bool(state & 0xFF), bool(active & 0xFF))

    @staticmethod
    def _police_wrappers(handle, base: int, cars):
        manager = base + POLICE_MANAGER
        counts, = read_words(handle, manager + 0x50, 1) or (0,)
        patrols, reserves = counts & 0xFFFF, counts >> 16
        if patrols > 8 or reserves > 4:
            return {}
        slots = {actor: slot for slot, actor in enumerate(cars) if actor}
        wrappers = {}
        active = read_words(handle, manager, patrols) if patrols else ()
        standby = read_words(handle, manager + 0x20, reserves) if reserves else ()
        for police in (*(active or ()), *(standby or ())):
            if not police or read_words(handle, police, 1) != (base + POLICE_CAR_VTABLE,):
                continue
            actor, = read_words(handle, police + 0x170, 1) or (0,)
            if actor in slots:
                wrappers[slots[actor]] = police
        return wrappers

    def _local_police_selection(self, handle, base: int, mode: str) -> int | None:
        manager = base + POLICE_MANAGER
        counts, = read_words(handle, manager + 0x50, 1) or (0xFFFFFFFF,)
        reserve = mode != "patrol"
        count = counts >> 16 if reserve else counts & 0xFFFF
        if not 0 <= count <= (4 if reserve else 8):
            return None
        pool = read_words(handle, manager + (0x20 if reserve else 0), count) if count else ()
        if pool is None:
            return None
        idle = [unit for unit in pool if unit and unit not in self.foreign_patrols
                and read_words(handle, unit, 1) == (base + POLICE_CAR_VTABLE,)
                and read_words(handle, unit + 0x23C, 1) == (0,)]
        if mode == "reserve_count":
            return len(idle)
        unit = idle[0] if idle else 0
        if unit and reserve:
            try:
                # The native reserve selector marks its choice with event 9.
                _write_data(handle, unit + 0x23C, pack("<I", 3))
            except OSError:
                return None
        return unit

    def _log_pursuit_motion(self, handle, wrappers, bodies, now) -> None:
        if now < self.pursuit_motion_at:
            return
        self.pursuit_motion_at = now + 2.0
        tracked = {}
        rows = []
        for slot, unit in wrappers.items():
            owned = slot in self.local_patrol_slots
            if not owned and self.remote_patrols.get(slot) != unit:
                continue
            flags = read_words(handle, unit + 0x23C, 1)
            _, body = bodies.get(slot, (None, 0))
            if not flags or not body:
                continue
            if owned and flags[0] != 5:
                continue
            words = read_words(handle, body + 0x2A8, 3)
            if not words:
                continue
            point = unpack("<3f", pack("<3I", *words))
            if not all(isfinite(value) and abs(value) <= 100_000 for value in point):
                continue
            key = slot, unit, owned
            tracked[key] = point
            previous = self.pursuit_motion.get(key)
            rows.append({"slot": slot, "role": "owner" if owned else "replica",
                         "state": flags[0], "position": point,
                         "distance_m": round(dist(previous, point), 2) if previous is not None else None})
        self.pursuit_motion = tracked
        if rows:
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_pursuit_motion", "host": self.sync.hosting,
                                       "cars": rows}) + "\n")

    def _plan_patrol_seed(self, handle, base, world, wrappers, now, *, patrol_slots=None, racer_slots=None):
        if now < self.patrol_seed_at:
            return
        self.patrol_seed_at = now + 0.5
        pending = []
        cars = read_words(handle, world + 0x14, 24) or ()
        if patrol_slots is None:
            patrol_slots = self.local_patrol_slots
            if self.quota_race:
                patrol_slots = patrol_slots & self.quota_ai_police   # the backup cars wait to be called
        for slot in sorted(patrol_slots - self.patrol_seed_points.keys()):
            unit = wrappers.get(slot)
            if not unit:
                continue
            flags = read_words(handle, unit + 0x23C, 2)
            if flags and not flags[1] & 0xFF:
                if flags[0] == 0:
                    pending.append((slot, unit))
                else:
                    # Do not move a patrol that the stock game already deployed.
                    self.patrol_seed_points[slot] = None
        if not pending or not cars:
            return
        manager = base + POLICE_MANAGER
        pool = manager + 0x5C
        header = read_words(handle, pool + 4, 6)
        if not header:
            return
        group, count, entries, available, _, _ = header
        if group != 1 or not 1 <= count <= 255 or not entries or not available:
            return
        racer_positions = []
        racers = (cars[:len(self.sync_cars)] if racer_slots is None
                  else tuple(cars[slot] for slot in racer_slots if slot < len(cars)))
        for actor in racers:
            if not actor:
                continue
            body, = read_words(handle, actor + 0x6E8, 1) or (0,)
            raw = read_words(handle, body + 0x2A8, 3) if body else None
            if raw:
                point = unpack("<3f", pack("<3I", *raw))
                if all(map(isfinite, point)):
                    racer_positions.append(point)
        if not racer_positions:
            return
        candidates = []
        used = [value for value in self.patrol_seed_points.values() if value is not None]
        for index in range(count):
            entry = entries + index * 0x28
            record, = read_words(handle, entry + 0xC, 1) or (0,)
            if not record or read_words(handle, entry + 0x1C, 1) != (0,):
                continue
            words = read_words(handle, record, 7)
            if not words:
                continue
            x, y, z, qx, qy, qz, qw = unpack("<7f", pack("<7I", *words))
            point = (x, y, z)
            quat = (qx, qy, qz, qw)
            if not all(map(isfinite, (*point, *quat))) or not 0.9 <= sum(v*v for v in quat) <= 1.1:
                continue
            if min(dist(point, racer) for racer in racer_positions) < 70:
                continue
            if any(dist(point, previous) < 120 for previous, _ in used):
                continue
            heading = (2 * (qx*qz + qy*qw), 1 - 2 * (qx*qx + qy*qy))
            candidates.append((index, entry, point, heading))
        if not candidates:
            return
        slot, unit = pending[0]
        if used:
            previous_heading = used[0][1]
            opposed = [row for row in candidates
                       if sum(a*b for a,b in zip(row[3], previous_heading)) < -0.5]
            if opposed:
                candidates = opposed
        rng = _lan_lineup_random(self.sync_cars, b"moving-patrol" + bytes((slot,)))
        index, entry, point, heading = rng.choice(candidates)
        self._arm(handle, base, NATIVE_PATROL_POINT_CALL)
        return START_NATIVE_PATROL, manager, (unit,), None, ("seed_patrol", slot, unit, (entry, index, point, heading))

    def _use_patrol_seed(self, handle, base, tid, context):
        if self.hazard_call is None:
            return
        call_tid, _, completion = self.hazard_call
        if call_tid != tid or not completion or completion[0] != "seed_patrol":
            return
        _, _, unit, detail = completion
        entry = detail[0]
        pool = base + POLICE_MANAGER + 0x5C
        counts = read_words(handle, pool + 0x10, 3)
        saved = read_words(handle, entry + 0x1C, 3)
        if (context.ebx != unit or context.ecx != pool or not counts or not counts[0]
                or not saved or saved[0]):
            return
        available, maximum, active = counts
        try:
            _write_data(handle, entry + 0x1C, pack("<3I", unit, saved[1], 0))
            try:
                _write_data(handle, pool + 0x10, pack("<3I", available - 1, maximum, active + 1))
            except OSError:
                _write_data(handle, entry + 0x1C, pack("<3I", *saved))
                raise
        except OSError:
            return
        context.eax = entry
        context.esp += 4  # Match the stock selector's RET 4.
        context.eip = base + NATIVE_PATROL_POINT_RETURN

    def _capture_hazards(self, handle, base: int, table, count):
        for slot, (strip, body, active) in self._spike_pool(handle, base):
            if not active:
                continue
            entry, = read_words(handle, strip + 0x11C, 1) or (0,)
            index, remainder = divmod(entry - table, 0x40)
            if not remainder and 0 <= index < count:
                if read_words(handle, entry + 0x2C, 1) == (strip,):
                    yield slot, (SPIKE_OBJECT, index), body

        for slot, (heli, body, _, flags) in self._helicopter_pool(handle, base):
            # Also while it flies off: reserved and shown, but no longer in a pursuit.
            if flags & 0x0100 or (flags & 0xFF and heli not in self.remote_helicopters.values()
                                  and (read_words(handle, heli + 0xD4, 1) or (0,))[0] & 0xFF):
                yield slot, (HELICOPTER_OBJECT, 0), body
        for slot, (_, body, _, reserved, flying) in self._projectile_pool(handle, base):
            if reserved and flying:
                yield slot, (PROJECTILE_OBJECT, 0), body

    def _prepare_spike(self, handle, slot: int, native, entry: int, pose, *, new=False):
        strip, body, active = native
        occupant, = read_words(handle, entry + 0x2C, 1) or (0,)
        linked, = read_words(handle, strip + 0x11C, 1) or (0,)
        if occupant not in (0, strip) or linked not in (0, entry):
            return
        if not active and not linked and not occupant:
            return SPIKE_ENABLE, strip, (), None, ("spike", slot, strip, (entry, pose))
        if not active:
            return
        if (strip, entry) == self.remote_spikes.get(slot):
            try:
                # The stock effect test needs both directions of this link.
                if not linked:
                    _write_data(handle, strip + 0x11C, pack("<I", entry))
                if not occupant:
                    _write_data(handle, entry + 0x2C, pack("<I", strip))
            except OSError:
                return
        elif not (linked == entry and occupant == strip):
            return
        # Against the place asked for last, not the strip's own: the game lays the strip on the road
        # (VA 0x4C7B00), so its own never matched, and placing it again in every frame left no turn for
        # the cars of the roadblock.
        placed = self.placed_spikes.get(slot)
        if (new or placed is None or placed[0] != strip or dist(placed[1][:3], pose[:3]) > 0.02
                or dist(placed[1][3:], pose[3:]) > 0.01):
            self.placed_spikes[slot] = strip, pose
            return PLACE_SPIKE, strip, (), pose, None

    def _release_hazard(self, handle, slot, spikes, helicopters, active_slots, table, count):
        if slot in self.remote_spikes:
            strip, entry = self.remote_spikes[slot]
            native = spikes.get(slot)
            if not native or native[0] != strip or not native[2]:
                self.remote_spikes.pop(slot)
            elif (slot, (SPIKE_OBJECT, entry)) not in active_slots:
                # If local gameplay reassigned it, relinquish ownership.
                link, = read_words(handle, strip + 0x11C, 1) or (0,)
                if link not in (0, entry):
                    self.remote_spikes.pop(slot)
                    return
                try:
                    if (table <= entry < table + count * 0x40
                            and read_words(handle, entry + 0x2C, 1) == (strip,)):
                        _write_data(handle, entry + 0x2C, pack("<I", 0))
                except OSError:
                    return
                return SPIKE_DISABLE, strip, (), None, ("unspike", slot, strip, 0)
        if slot in self.remote_helicopters:
            heli = self.remote_helicopters[slot]
            native = helicopters.get(slot)
            if not native or native[0] != heli or native[3] != 1:
                self.remote_helicopters.pop(slot)
                self._list_helicopters(handle, self.remote_helicopters.values())
            elif (slot, (HELICOPTER_OBJECT, 0)) not in active_slots:
                return HELICOPTER_ENABLE, heli, (0,), None, ("unheli", slot, heli, 0)

    def _world_time(self, handle, base: int, now: float) -> tuple[float, bool]:
        """The time of the world's last step on this PC's clock, even from step to step, and whether that step
        moved the distant cars."""
        step, = read_words(handle, base + SIMULATION_STEP, 1) or (0,)
        self.world_step = step
        offset = now - step / 60
        if self.step_offset is None or abs(offset - self.step_offset) > 0.25:
            self.step_offset = offset
        else:
            self.step_offset += (offset - self.step_offset) * 0.02
        return step / 60 + self.step_offset, step % 2 == 0

    def _race_record(self, handle, base: int, state: int, slot: int) -> tuple[int, int]:
        manager, = read_words(handle, state + 0x5C, 1) or (0,)
        race, = (read_words(handle, manager + 4, 1) if manager else None) or (0,)
        if not race or read_words(handle, race, 1) not in ((base + LAN_RACE_VTABLE,), (base + QUOTA_RACE_VTABLE,)):
            return 0, 0
        return race, race + 0x248 + slot * 0x3DC

    def _tell_own_arrest(self, handle, base: int, state: int) -> None:
        """The stock LAN game has no police and no message for an arrest: the others would wait for this player."""
        client, = read_words(handle, state + 0x70, 1) or (0,)
        identity, = (read_words(handle, client + 0x178, 1) if client else None) or (0xFFFFFFFF,)
        slot = identity >> 16
        if self.bust_told or slot >= LAN_MAX_HUMANS:
            return
        _, record = self._race_record(handle, base, state, slot)
        flags, = (read_words(handle, record + 0x3AC, 1) if record else None) or (0,)
        if flags & 0xFF and read_words(handle, record + 0x20, 1) not in (None, (0,)):
            self.bust_told = True
            self.sync.note(BUSTED, slot)
            if self.sync.hosting:
                self._display_sync_event(self.sync.events[-1], monotonic())

    def _next_remote_arrest(self, handle, base: int, state: int):
        while self.remote_busts:
            slot = self.remote_busts[0]
            race, record = self._race_record(handle, base, state, slot)
            words = read_words(handle, record + 0x374, 1) if record else None
            if words and words[0] >= 0x80000000:
                return LAN_PLAYER_BUSTED, race, (0xFFFFFFFF, slot, 0), None, None
            self.remote_busts.popleft()         # it is in the record now

    @staticmethod
    def _human_actor(handle, world: int, slot: int) -> tuple[int, int]:
        actor, = read_words(handle, world + 0x14 + slot * 4, 1) or (0,)
        body, actual = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
        return (actor, body) if body and actual == slot else (0, 0)

    @staticmethod
    def _cop_arrest_range(handle, cop_body: int, suspect_body: int) -> bool:
        if not (cop_body and suspect_body):
            return False
        points = []
        for body in (cop_body, suspect_body):
            position = read_words(handle, body + 0x2A8, 3)
            velocity = read_words(handle, body + BODY_VELOCITY, 3)
            if position is None or velocity is None:
                return False
            point = unpack("<3f", pack("<3I", *position))
            speed = unpack("<3f", pack("<3I", *velocity))
            if not all(isfinite(x) and abs(x) <= 100_000 for x in point):
                return False
            if not sum(x * x for x in speed) <= COP_ARREST_SPEED ** 2:
                return False
            points.append(point)
        return dist(*points) <= COP_ARREST_DISTANCE

    @staticmethod
    def _cop_slot_state(handle, record: int) -> str:
        places = read_words(handle, record + 0x370, 2) if record else None
        flags = read_words(handle, record + 0x3AC, 1) if record else None
        if places is None or flags is None:
            return "unavailable"
        place, finish_time = places
        if 0 < place < 0x80000000:
            return "finished"
        if flags[0] & 0xFF:
            return "busted"
        if flags[0] & 0xFFFF00 or finish_time < 0x80000000:
            return "finished"
        return "racing"

    def _apply_cop_siren(self, handle, base: int, world: int, on: bool) -> int:
        actor, body = self._human_actor(handle, world, COP_SLOT)
        if not body:
            self.cop_audio_actor = 0
            return 0
        flags = read_words(handle, actor + COP_SIREN_FLAG, 1)
        if flags is None:
            return 0
        if (flags[0] & 0xFF) != on:
            _write_data(handle, actor + COP_SIREN_FLAG, bytes((on,)))
        self.cop_audio_actor = actor if on and not self.sync.hosting else 0
        if self.cop_audio_actor:
            self._arm(handle, base, COP_REMOTE_AUDIO)
        return body

    def _complete_cop_arrest(self, handle, base: int, record: int) -> None:
        event = self.cop_arrest_event
        self.cop_arrest_event = None
        if self.sync is None or not self.cop_controls or self._cop_slot_state(handle, record) != "busted":
            return
        now = monotonic()
        self.cop_arrested = True
        self.cop_notice_until = now + COP_NOTICE_SECONDS
        self._arm(handle, base, COP_BUSTED_HUD)
        if self.sync.hosting:
            self.sync.note(COP_ARREST, SUSPECT_SLOT, send_at=now)
            event = self.sync.events[-1]
        else:
            self.bust_told = True
        if event is not None:
            self._display_sync_event(event, now)
        with self.report.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"probe": "lan_manual_arrest", "suspect_slot": SUSPECT_SLOT,
                                   "host": self.sync.hosting, "result": "busted"}) + "\n")

    def _cop_tick(self, handle, base: int, state: int, world: int, phase: int, now: float):
        race, suspect = self._race_record(handle, base, state, SUSPECT_SLOT)
        suspect_state = self._cop_slot_state(handle, suspect)
        client, = read_words(handle, state + 0x70, 1) or (0,)
        identity, status = (read_words(handle, client + 0x178, 2) if client else None) or (0xFFFFFFFF, 0)
        if not self.sync.hosting:
            online = self.sync.last_received is not None and now - self.sync.last_received < SESSION_TIMEOUT
            self._apply_cop_siren(handle, base, world, online and phase == 5 and self.cop_siren)
            if self.cop_arrest_event is not None and identity >> 16 == SUSPECT_SLOT:
                if suspect_state == "busted":
                    self._complete_cop_arrest(handle, base, suspect)
                elif suspect_state == "racing":
                    return LAN_PLAYER_BUSTED, race, (COP_SLOT, SUSPECT_SLOT, 0), None, (
                        "manual_arrest", SUSPECT_SLOT, race, suspect)
            return

        key_down = bool(get_key_state(COP_SIREN_KEY) & 0x8000)
        toggle = key_down and not self.cop_siren_key_down
        self.cop_siren_key_down = key_down
        foreground_pid = W.DWORD()
        window = get_foreground_window()
        if window:
            get_window_pid(window, C.byref(foreground_pid))
        driving = phase == 5 and identity >> 16 == COP_SLOT and status & 0xFFFF == 9
        _, cop = self._race_record(handle, base, state, COP_SLOT)
        driving = driving and self._cop_slot_state(handle, cop) == "racing"
        focused = driving and foreground_pid.value == self.game_pid
        if toggle and focused:
            self.cop_siren = not self.cop_siren
            self.sync.note(COP_SIREN_ON if self.cop_siren else COP_SIREN_OFF, COP_SLOT, send_at=now)
            self._display_sync_event(self.sync.events[-1], now)
        cop_body = self._apply_cop_siren(handle, base, world, driving and self.cop_siren)
        held = focused and bool(get_key_state(COP_ARREST_KEY) & 0x8000)
        _, suspect_body = self._human_actor(handle, world, SUSPECT_SLOT)
        step, = read_words(handle, base + SIMULATION_STEP, 1) or (0,)
        if not (held and self.cop_siren and self.sync.peers and not self.cop_arrested
                and suspect_state == "racing" and step
                and self._cop_arrest_range(handle, cop_body, suspect_body)):
            self.cop_hold = None
            return
        start, last = self.cop_hold or (step, step)
        if not 0 <= step - last <= COP_ARREST_MAX_GAP:
            start = step
        self.cop_hold = start, step
        if step - start >= COP_ARREST_STEPS:
            return LAN_PLAYER_BUSTED, race, (COP_SLOT, SUSPECT_SLOT, 0), None, (
                "manual_arrest", SUSPECT_SLOT, race, suspect)

    def _sync_tick(self, handle, base: int, *, on_game_tick: bool = False):
        if self.sync is None:
            return
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        world, config = (read_words(handle, state + 0x44, 2) if state else None) or (0, 0)
        network, = (read_words(handle, state + 0x68, 1) if state else None) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        phase = phase & 0xFFFF
        continuing = False
        if world and config == self.sync_config and phase == 6 and self.sync.hosting:
            manager, = read_words(handle, state + 0x5C, 1) or (0,)
            race, = (read_words(handle, manager + 4, 1) if manager else None) or (0,)
            continuing = bool(race and self._pending_lan_finish(handle, base, state, race))
        if not world or config != self.sync_config or (phase != 5 and not continuing):
            if not world or config != self.sync_config or phase != 6:
                self.vehicle_render_poses.clear()
                self.authoritative_vehicle_samples.clear()
            self.projectile_effects.clear()
            self.projectile_hits.clear()
            self.projectile_shakes.clear()
            self.radio_queue.clear()
            self.radio_holds.clear()
            self.wheel_fx_playback.clear()
            self.puncture_sounds.clear()
            self.wheel_fx_world = 0
            self.visual_tire_masks = (0,) * 24
            if not world or config != self.sync_config or (phase & 0xFFFF) != 6:
                self.cop_hold = None
                self.cop_audio_actor = 0
                if self.cop_controls and on_game_tick and world and config == self.sync_config:
                    self._apply_cop_siren(handle, base, world, False)
                return

        playing = phase == 5 or continuing
        rendering = playing or (phase == 6 and not self.sync.hosting)
        now = monotonic()
        if playing:
            self._tell_own_arrest(handle, base, state)
        world_time, settled = self._world_time(handle, base, now)
        if playing and not self.wheel_fx_world and self.native_lan_police and self.shared_police:
            self._arm(handle, base, FLAT_TIRE_SPARK_CALL)
        self.wheel_fx_world = world if playing else 0
        if not playing:
            self.wheel_fx_playback.clear()

        def actors_in_world():
            cars = read_words(handle, world + 0x14, 24) or (0,) * 24
            wrappers = self._police_wrappers(handle, base, cars)
            bodies = {}
            for slot, identity in self.sync_actors.items():
                if not cars[slot]:
                    continue
                body, actual = read_words(handle, cars[slot] + 0x6E8, 2) or (0, 0xFFFFFFFF)
                if body and actual == slot:
                    bodies[slot] = identity, body
            return wrappers, bodies

        def capture_actors():
            if not playing:
                self.authoritative_vehicle_samples.clear()
                return []
            wrappers, bodies = actors_in_world()
            sources = []
            if self.shared_police or self.paired_pursuit:
                table, count = self._roadblock_table(handle, base)
                captured = self._capture_hazards(handle, base, table, count)
                if self.paired_pursuit:
                    for slot, identity, body in captured:
                        if (identity[0] not in (SPIKE_OBJECT, HELICOPTER_OBJECT)
                                or slot in self.remote_spikes or slot in self.remote_helicopters):
                            continue
                        sources.append((slot, identity, body))
                else:
                    sources.extend(captured)
            for slot, ((kind, model), body) in bodies.items():
                police = wrappers.get(slot)
                if kind == POLICE:
                    if self.paired_pursuit and slot not in self.local_patrol_slots:
                        continue
                    if not police:
                        continue
                    if read_words(handle, police + 0x23C, 1) == (3,):
                        if not (self.shared_police or self.paired_pursuit):
                            continue
                        kind = ROADBLOCK_POLICE
                    elif self.physical_patrols and not self.shared_police:
                        enabled, = read_words(handle, body + 0x2D8, 1) or (0,)
                        shown, = read_words(handle, police + 0xD4, 1) or (0,)
                        if not (enabled | shown) & 0xFF:
                            continue
                sources.append((slot, (kind, model), body))
            actors = []
            for slot, (kind, model), body in sources:
                words = read_words(handle, body + 0x2A8, 12)
                if words is not None:
                    pose = unpack("<12f", pack("<12I", *words))
                    if valid_pose(pose):
                        row = (slot, kind, model, pose)
                        actors.append(row)
                        if kind in (RACER, TRAFFIC):
                            self.authoritative_vehicle_samples[slot] = now, row
            present = {row[0] for row in actors}
            for slot, (captured, row) in tuple(self.authoritative_vehicle_samples.items()):
                if now - captured > 0.25:
                    self.authoritative_vehicle_samples.pop(slot)
                elif slot not in present:
                    actors.append(row)
            if self.paired_pursuit:
                hazards = tuple((slot, kind) for slot, kind, _, _ in actors
                                if kind in (POLICE, ROADBLOCK_POLICE, SPIKE_OBJECT, HELICOPTER_OBJECT))
                if hazards != self.last_hazard_capture:
                    self.last_hazard_capture = hazards
                    with self.report.open("a", encoding="utf-8") as file:
                        file.write(json.dumps({"probe": "lan_pursuit_hazards_sent",
                                               "host": self.sync.hosting, "objects": hazards}) + "\n")
            return actors

        if (self.shared_police and playing and not self.sync.hosting
                and self.sync.tire_slot == UNKNOWN_PLAYER and now >= self.tire_role_at):
            self.tire_role_at = now + 0.25
            guest = self._active_lan_guest(handle, base)
            if guest:
                self.sync.tire_slot = guest[2]
                self.sync.last_send = float("-inf")
        validate_slot = None
        if self.shared_police and playing and self.sync.hosting:
            client, = read_words(handle, state + 0x70, 1) or (0,)
            identity, = (read_words(handle, client + 0x178, 1) if client else None) or (0xFFFFFFFF,)

            def validate_guest_slot(slot):
                return (slot != identity >> 16
                        and read_words(handle, config + 0xF8 + slot * 0x54, 3) == (1, 0, 0))
            validate_slot = validate_guest_slot

        previous_stream = self.sync.stream
        seed_action = None
        if playing and self.paired_pursuit:
            wrappers, bodies = actors_in_world()
            self._log_pursuit_motion(handle, wrappers, bodies, now)
            connected = bool(self.sync.peers) if self.sync.hosting else self.sync.last_received is not None
            if connected:
                seed_action = self._plan_patrol_seed(handle, base, world, wrappers, now)
            self._share_roadblock(handle, wrappers, now)
            self.foreign_patrols = {wrapper for slot, wrapper in wrappers.items()
                                    if slot in self.sync_actors and self.sync_actors[slot][0] == POLICE
                                    and slot not in self.local_patrol_slots}
        clock = self._part("start", now)
        _, notices = self.sync.tick(now, capture_actors, validate_slot,
                                    guest_pursuit=self.paired_pursuit and playing,
                                    captured=world_time, settled=settled)
        clock = self._part("network", clock)
        if not self.shared_police:
            notices = [event for event in notices if event[1] in (BUSTED, POLICE_RADIO, *COP_EVENTS, *QUOTA_EVENTS)]
        if previous_stream != self.sync.stream:
            self.cop_siren = False
            self.cop_arrest_event = None
            self.tire_state.clear()
            self.puncture_sounds.clear()
            self.projectile_effects.clear()
            self.projectile_hits.clear()
            self.projectile_shakes.clear()
        if playing:
            for number, kind, slot, *data in notices:
                if kind != TIRE_PUNCTURE:
                    continue
                mask, occurred_at, *reported_age = data
                age = 0 if self.sync.hosting else self.sync.event_age_ms(occurred_at, reported_age[0], now)
                if age <= LIVE_EFFECT_MS:
                    for wheel in range(4):
                        bit = 1 << wheel
                        if mask & bit:
                            self.puncture_sounds[slot, bit] = now + (LIVE_EFFECT_MS - age) / 1000
                self._display_sync_event((number, kind, slot, mask), now)
        if self.shared_police and playing and (self.sync.hosting or self.sync.last_received is not None):
            self._sync_tires(handle, base, world, now)
            visual_masks = list(self.sync.tire_masks)
            local_slot = self.sync.tire_slot
            if 0 <= local_slot < 24:
                visual_masks[local_slot] |= self.sync.pending_tires
            self.visual_tire_masks = tuple(visual_masks)
            if ((self.native_lan_police or self.quota_race) and any(visual_masks)
                    and base + WHEEL_VISUAL_READY not in self.armed):
                self._arm(handle, base, WHEEL_VISUAL_ENTRY)
            if self.sync.wheel_effects:
                for key, (received, row) in self.sync.wheel_effects.items():
                    # Mod-controlled car poses already go through the client playback buffer.
                    delay = self.sync.pose_buffer.delay if not self.sync.hosting and key // 4 in self.sync_actors else 0.
                    self.wheel_fx_playback.append((received + delay, row[:5]))
                self.sync.wheel_effects.clear()
        applied = 0
        action = None
        hazard_matches = []
        frames = ()
        if rendering and (not self.sync.hosting or self.paired_pursuit):
            if self.sync.hosting:
                buffer = self.sync.guest_pursuit_buffer
                source_time = world_time
                received = buffer.last_arrival
            else:
                buffer = self.sync.pose_buffer
                source_time = self.sync.pose_host_time(world_time)
                received = self.sync.last_received
            last_playback = buffer.last_playback
            frames = buffer.playback(now, source_time)
            if self.paired_pursuit:
                frames = [frame for frame in frames
                          if frame[1] in (SPIKE_OBJECT, HELICOPTER_OBJECT)
                          or (frame[1] in (POLICE, ROADBLOCK_POLICE)
                              and frame[0] not in self.local_patrol_slots)
                          or (not self.sync.hosting and frame[1] in (RACER, TRAFFIC))]
            elif not self.shared_police:
                kinds = (RACER, TRAFFIC, POLICE) if self.physical_patrols else (RACER, TRAFFIC)
                frames = [frame for frame in frames if frame[1] in kinds]
            new_playback = buffer.last_playback != last_playback
            expired = received is not None and now - received > 1.0
            if expired:
                self.vehicle_render_poses.clear()
            if new_playback or (expired and (self.remote_spikes or self.remote_helicopters
                                             or self.remote_projectiles or self.remote_patrols)):
                self.vehicle_render_poses.clear()
                table, count = self._roadblock_table(handle, base)
                wrappers, bodies = actors_in_world() if frames or self.remote_patrols else ({}, {})
                spikes = dict(self._spike_pool(handle, base))
                helicopters = dict(self._helicopter_pool(handle, base))
                projectiles = dict(self._projectile_pool(handle, base))
                if self.paired_pursuit:
                    incoming = tuple((slot, kind) for slot, kind, _, _ in frames
                                     if kind in (POLICE, ROADBLOCK_POLICE, SPIKE_OBJECT, HELICOPTER_OBJECT))
                    diagnosis = incoming, tuple((slot, data[3]) for slot, data in helicopters.items()) if incoming else ()
                    if diagnosis != self.last_hazard_replication:
                        self.last_hazard_replication = diagnosis
                        with self.report.open("a", encoding="utf-8") as file:
                            file.write(json.dumps({"probe": "lan_pursuit_hazards_received",
                                                   "host": self.sync.hosting, "objects": incoming,
                                                   "helicopter_pool": diagnosis[1]}) + "\n")
                    remapped = []
                    for slot, kind, model, pose in frames:
                        if kind == SPIKE_OBJECT:
                            active = next((key for key, (_, entry) in self.remote_spikes.items()
                                           if entry == table + model * 0x40 and key in spikes), None)
                            slot = active if active is not None else next(
                                (key for key, (_, _, enabled) in spikes.items() if not enabled), None)
                        elif kind == HELICOPTER_OBJECT:
                            slot = next((key for key in self.remote_helicopters if key in helicopters), None)
                            if slot is None:
                                slot = next((key for key, (_, _, _, flags) in helicopters.items() if flags == 0), None)
                        if slot is not None:
                            remapped.append((slot, kind, model, pose))
                    frames = remapped
                active_slots = {(slot, (kind, table + model * 0x40 if kind == SPIKE_OBJECT
                                         else model)) for slot, kind, model, _ in frames
                                if kind != SPIKE_OBJECT or model < count}
                if self.physical_patrols and not self.shared_police:
                    active_patrols = {slot for slot, kind, _, _ in frames if kind in (POLICE, ROADBLOCK_POLICE)}
                    for slot, native in tuple(self.remote_patrols.items()):
                        if (wrappers.get(slot) != native
                                or (not self.paired_pursuit and read_words(handle, native + 0x23C, 1) == (3,))):
                            self.remote_patrols.pop(slot)
                        elif slot not in active_patrols:
                            action = (SET_ACTOR_ENABLED, native, (0,), None, ("patrol_off", slot, native, 0))
                            break
                if action is None:
                    for slot in (*self.remote_spikes, *self.remote_helicopters):
                        action = self._release_hazard(handle, slot, spikes, helicopters, active_slots,
                                                      table, count)
                        if action:
                            break
                if action is None:
                    for slot, native in tuple(self.remote_projectiles.items()):
                        current = projectiles.get(slot)
                        if not current or current[0] != native or current[3]:
                            self.remote_projectiles.pop(slot)
                        elif (slot, (PROJECTILE_OBJECT, 0)) not in active_slots:
                            action = (SET_PROJECTILE_ENABLED, native, (0,), None,
                                      ("unprojectile", slot, native, 0))
                            break
                for slot, kind, model, pose in frames:
                    if kind == SPIKE_OBJECT:
                        if slot in spikes and model < count and action is None:
                            action = self._prepare_spike(handle, slot, spikes[slot],
                                                         table + model * 0x40, pose)
                            hazard_matches.append(slot)
                        continue
                    if kind == HELICOPTER_OBJECT:
                        if slot not in helicopters:
                            continue
                        heli, body, visual, flags = helicopters[slot]
                        enabled, = read_words(handle, body + 0x2D8, 1) or (0,)
                        owned_replica = self.remote_helicopters.get(slot) == heli
                        if self.helicopter_page == 0:
                            self.helicopter_page = self._install_code(
                                handle, base, HELICOPTER_CODE, helicopter_code) or None
                        if self.helicopter_page is None:
                            continue
                        if action is None and (not flags or owned_replica and not enabled & 0xFF00):
                            action = (HELICOPTER_ENABLE, heli, (1,), None,
                                      ("heli", slot, heli, 0))
                        elif not (flags & 0x0100 or self.remote_helicopters.get(slot) == heli):
                            continue
                        hazard_matches.append(slot)
                    elif kind == PROJECTILE_OBJECT:
                        if slot not in projectiles:
                            continue
                        projectile, body, visual, reserved, _ = projectiles[slot]
                        if reserved:
                            continue
                        if self.remote_projectiles.get(slot) != projectile:
                            if action is not None:
                                continue
                            action = (SET_PROJECTILE_ENABLED, projectile, (1,), None,
                                      ("projectile", slot, projectile, 0))
                        hazard_matches.append(slot)
                    else:
                        identity, body = bodies.get(slot, (None, 0))
                        if identity != (POLICE if kind == ROADBLOCK_POLICE else kind, model):
                            continue
                        if (kind in (POLICE, ROADBLOCK_POLICE) and self.physical_patrols
                                and not self.shared_police):
                            police = wrappers.get(slot)
                            if not police or (not self.paired_pursuit
                                              and read_words(handle, police + 0x23C, 1) == (3,)):
                                continue
                            flags, = read_words(handle, body + 0x2D8, 1) or (0,)
                            raw = read_words(handle, body + 0x2A8, 3)
                            current = unpack("<3f", pack("<3I", *raw)) if raw else ()
                            limit = 1.5 if kind == ROADBLOCK_POLICE else 12.0
                            moved = not current or not all(map(isfinite, current)) or dist(current, pose[:3]) > limit
                            if self.remote_patrols.get(slot) != police or not flags & 0xFF or moved:
                                if action is None:
                                    action = (PLACE_ROADBLOCK_CAR, police, (1,), pose,
                                              ("patrol_place", slot, police, body))
                                continue
                        if kind == ROADBLOCK_POLICE and not self.paired_pursuit:
                            police = wrappers.get(slot)
                            last = self.placed_roadblock_cars.get(slot)
                            current = read_words(handle, body + 0x2A8, 3)
                            position = unpack("<3f", pack("<3I", *current)) if current else ()
                            relocated = (not position or not all(map(isfinite, position))
                                         or dist(position, pose[:3]) > 1.5)
                            if police and (last != police or relocated):
                                if action is None:
                                    action = (PLACE_ROADBLOCK_CAR, police, (1,), pose,
                                              ("roadblock", slot, police, 0))
                                continue
                        else:
                            self.placed_roadblock_cars.pop(slot, None)
                    rotation = pose[3:]
                    inverse = (*rotation[0::3], *rotation[1::3], *rotation[2::3])
                    try:
                        if kind in (RACER, TRAFFIC, POLICE) and (not self.sync.hosting or self.paired_pursuit):
                            self.vehicle_render_poses[body] = (now, pose, self.world_step,
                                                               buffer.velocities.get(slot, (0.0, 0.0, 0.0)))
                        if kind == TRAFFIC:
                            raw = read_words(handle, body + 0x2A8, 3)
                            if raw is not None:
                                local = unpack("<3f", pack("<3I", *raw))
                                if all(map(isfinite, local)):
                                    self.traffic_correction_max = max(
                                        self.traffic_correction_max, dist(local, pose[:3]))
                        _write_data(handle, body + 0x2A8, pack("<12f", *pose))
                        _write_data(handle, body + 0x48, pack("<9f", *inverse))
                        if kind in (RACER, TRAFFIC, POLICE):
                            # Without its speed the car falls behind in every physics step, spins its
                            # wheels on the spot and hits others as if it stood still.
                            _write_data(handle, body + BODY_VELOCITY,
                                        pack("<3f", *buffer.velocities.get(slot, (0.0, 0.0, 0.0))))
                        if kind in (HELICOPTER_OBJECT, PROJECTILE_OBJECT):
                            # Native 0x433870 maps the physics matrix into the render cache.
                            visual_pose = tuple(-value if i in (2, 5, 8, 9, 10) else value
                                                for i, value in enumerate(pose))
                            _write_data(handle, visual + 0x1C, pack("<12f", *visual_pose))
                    except OSError:
                        continue
                    applied += 1
        clock = self._part("playback", clock)
        for event in notices:
            if event[1] in QUOTA_EVENTS:
                self._accept_quota_event(handle, base, state, event, now)
                continue
            if event[1] in COP_EVENTS:
                if self.cop_controls and not self.sync.hosting:
                    if event[1] == COP_ARREST and event[2] == SUSPECT_SLOT and not self.cop_arrested:
                        self.cop_arrest_event = event
                        self.bust_told = True
                    elif event[1] in (COP_SIREN_ON, COP_SIREN_OFF) and event[2] == COP_SLOT:
                        self.cop_siren = event[1] == COP_SIREN_ON
                        self._display_sync_event(event, now)
                continue
            if event[1] == TIRE_PUNCTURE:
                continue
            if event[1] == POLICE_RADIO:
                if playing:
                    _, _, _, bank, offset, clip, starts_at, age = event
                    if age <= RADIO_MAX_AGE_MS:
                        play_at = starts_at if self.sync.hosting else self.sync.radio_play_at(starts_at, now)
                        self.radio_queue.append((now + (RADIO_MAX_AGE_MS - age) / 1000,
                                                 bank, offset, clip, play_at))
                continue
            self._display_sync_event(event, now)
            if event[1] == BUSTED and event[2] < LAN_MAX_HUMANS:
                self.remote_busts.append(event[2])
            if playing and not self.sync.hosting and event[1] in PROJECTILE_EVENTS:
                shake_at = self._accept_projectile_effect(event, now)
                if shake_at is not None:
                    self._queue_projectile_shake(handle, base, shake_at)
        # A buffered launch must not delay an impact or a puncture that is ready now.
        if len(self.projectile_effects) > 1:
            self.projectile_effects = deque(sorted(self.projectile_effects, key=lambda row: row[0]),
                                            maxlen=self.projectile_effects.maxlen)
        while self.projectile_hits and self.projectile_hits[0][0] <= now:
            _, deadline, target, delta = self.projectile_hits.popleft()
            if now <= deadline:
                self._apply_projectile_impulse(handle, base, world, target, delta)
        if self.vehicle_render_poses:
            for call in VEHICLE_RENDER_CALLS:
                self._arm(handle, base, call)
        if self.paired_pursuit:
            replicas = tuple(sorted((*self.remote_patrols, *self.remote_spikes, *self.remote_helicopters)))
            if replicas != self.last_pursuit_replicas:
                self.last_pursuit_replicas = replicas
                with self.report.open("a", encoding="utf-8") as file:
                    file.write(json.dumps({"probe": "lan_pursuit_replicas", "host": self.sync.hosting,
                                           "patrols": sorted(self.remote_patrols),
                                           "spikes": sorted(self.remote_spikes),
                                           "helicopters": sorted(self.remote_helicopters)}) + "\n")
        if frames:
            self.sync_applied_count = applied
        if applied:
            self.sync_last_pose = now
        status = self._sync_status(now)
        if status != self.last_sync_status:
            self.last_sync_status = status
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_sync_status", "status": status}) + "\n")
            if not (self.sync.peers or self.sync.heard is not None) and now - self.sync_started >= SYNC_PATIENCE:
                print(f"{status}: fiecare PC joaca singur. Opriti cursa si rulati testeaza-conexiunea.bat.", flush=True)
                warning_sound()
        if not self.sync.hosting and self.sync.snapshot_count and now >= self.sync_metrics_at:
            self.sync_metrics_at = now + 5.0
            buffer = self.sync.pose_buffer
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({
                    "probe": "lan_sync_quality",
                    "received_snapshots": self.sync.snapshot_count,
                    "skipped_sequences": self.sync.skipped_sequences,
                    "stale_packets": self.sync.stale_packets,
                    "event_gaps": self.sync.event_gaps,
                    "event_seen": self.sync.event_seen,
                    "event_duplicates": self.sync.event_duplicates,
                    "jitter_ms": round(buffer.jitter * 1000),
                    "playback_delay_ms": round(buffer.delay * 1000),
                    "ping_ms": None if self.sync.round_trip is None else round(self.sync.round_trip * 1000),
                    "pose_capture_age_ms": max(0, round((self.sync.pose_host_time(now) - self.sync.last_capture) * 1000)),
                    "remote_poses": len(buffer.samples[-1][1]) if buffer.samples else 0,
                    "applied_poses": self.sync_applied_count,
                    "max_traffic_correction_m": round(self.traffic_correction_max, 2),
                    "physical_patrol_slots": sorted(self.remote_patrols),
                    "matched_hazard_slots": hazard_matches,
                    "host_hazard_slots": [slot for slot, kind, _, _ in frames
                                          if kind in (SPIKE_OBJECT, HELICOPTER_OBJECT, PROJECTILE_OBJECT)],
                }) + "\n")
            self.traffic_correction_max = 0.0
        if not self.sync_reported and (applied or self.sync.peers):
            self.sync_reported = True
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_sync_active", "applied_poses": applied,
                                       "peer_count": len(self.sync.peers),
                                       "over": sorted({link_name(address[0]) for address in (
                                           self.sync.peers if self.sync.hosting else (self.sync.host,))})}) + "\n")
        cop_action = (self._cop_tick(handle, base, state, world, phase, now)
                      if self.cop_controls and on_game_tick else None)
        clock = self._part("events", clock)
        if cop_action is None and self.quota_race and on_game_tick and playing:
            cop_action = self._quota_tick(handle, base, state, world, now)
            self._part("quota", clock)
        arrest = self._next_remote_arrest(handle, base, state) if playing and action is None else None
        return cop_action or action or arrest or seed_action

    @staticmethod
    def _projectile_velocity(handle, body: int):
        words = read_words(handle, body + 0xC, 5) if body else None
        return unpack("<5f", pack("<5I", *words)) if words is not None else ()

    def _accept_projectile_effect(self, event, now: float):
        _, kind, target, x, y, z, *detail = event
        age = self.sync.event_age_ms(detail[-2], detail[-1], now)
        if age > LIVE_EFFECT_MS:
            return
        position = (x, y, z)
        deadline = now + (LIVE_EFFECT_MS - age) / 1000
        # Keep launch and burst at the same host time on the buffered world timeline.
        ready = now + max(0., self.sync.pose_buffer.delay - age / 1000)
        if kind == PROJECTILE_LAUNCH:
            self.projectile_effects.append((ready, deadline, "sound", 0x32, position))
            return
        dx, dy, dz, effects, _, _ = detail
        if target != UNKNOWN_PLAYER and any((dx, dy, dz)):
            self.projectile_hits.append((now, deadline, target, (dx, dy, dz)))
        if effects:
            self.projectile_effects.append((ready, deadline, "sound", 0x31, position))
            for particle in (0x10, 0x12):
                self.projectile_effects.append((ready, deadline, "particles", particle, position))
            return ready

    def _queue_projectile_shake(self, handle, base: int, starts_at: float) -> None:
        self.projectile_shakes.append(starts_at)
        # One of the probes can already be waiting to rearm the other.
        if base + CAMERA_MATRIX_NEXT not in self.armed:
            self._arm(handle, base, CAMERA_MATRIX_READY)

    def _prune_projectile_shakes(self, now: float) -> None:
        self.projectile_shakes = deque(
            (start for start in self.projectile_shakes if now - start < IMPACT_SHAKE_SECONDS),
            maxlen=self.projectile_shakes.maxlen,
        )

    def _apply_projectile_shake(self, handle, base: int, ebp: int, now: float) -> None:
        caller, viewport = read_words(handle, ebp + 4, 2) or (0, 0)
        if caller - base not in MAIN_VIEW_RETURN or not viewport:
            return
        if read_words(handle, base + MAIN_VIEWPORT, 1) != (viewport,):
            return
        horizontal = vertical = 0.0
        for start in self.projectile_shakes:
            elapsed = now - start
            if 0 <= elapsed < IMPACT_SHAKE_SECONDS:
                strength = (1 - elapsed / IMPACT_SHAKE_SECONDS) ** 2
                horizontal += 0.30 * strength * cos(tau * 12 * elapsed)
                vertical += 0.18 * strength * sin(tau * 17 * elapsed + tau / 8)
        if not (horizontal or vertical):
            return
        # The main view reads this temporary matrix just after the breakpoint.
        # Its camera-space translation is at +0x30, with no change to the rig.
        words = read_words(handle, ebp - 0x10, 2)
        if words is None:
            return
        x, y = unpack("<2f", pack("<2I", *words))
        if not all(isfinite(value) and abs(value) <= 100_000 for value in (x, y)):
            return
        try:
            _write_data(handle, ebp - 0x10, pack("<2f", x + min(0.35, max(-0.35, horizontal)),
                                                 y + min(0.22, max(-0.22, vertical))))
        except OSError:
            return

    def _apply_projectile_impulse(self, handle, base, world, target, delta):
        # The stock LAN protocol carries the resulting motion from the driver.
        # Spectators must not write a second impulse onto a remote car.
        guest = self._active_lan_guest(handle, base)
        if not guest or guest[2] != target:
            return
        actor, = read_words(handle, world + 0x14 + target * 4, 1) or (0,)
        body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
        velocity = self._projectile_velocity(handle, body)
        if slot != target or not velocity or not all(isfinite(v) for v in velocity):
            return
        a, b, c, d, e = velocity
        x, y, z = delta
        try:
            _write_data(handle, body + 0xC, pack("<5f", a + x, b, c + y, d, e + z))
        except OSError:
            return

    def _publish_projectile(self, handle, base: int, kind, target, values):
        if all(isfinite(v) and abs(v) <= 100_000 for v in values[:3]):
            now = monotonic()
            self.sync.note_timed(kind, target, values, now)
            self._display_sync_event(self.sync.events[-1], now)
            if kind == PROJECTILE_IMPACT and values[6]:
                self._queue_projectile_shake(handle, base, now)

    def _capture_spike_contact(self, handle, base: int, context: Wow64Context) -> None:
        self._arm(handle, base, SPIKE_CONTACT_NEXT)
        actor = context.edi
        wheels = context.eax & 15
        body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, 0xFFFFFFFF)
        if not body or not 0 <= slot < 24 or not wheels:
            return
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        world, config = (read_words(handle, state + 0x44, 2) if state else None) or (0, 0)
        if (not world or config != self.sync_config
                or read_words(handle, world + 0x14 + 4 * slot, 1) != (actor,)):
            return
        network, = read_words(handle, state + 0x68, 1) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        if phase & 0xFFFF != 5:
            return
        if self.sync.hosting:
            if any(owner == slot for _, owner in self.sync.peer_tire_slots.values()):
                context.eip = base + SPIKE_CONTACT_NEXT
                return
        elif slot != self.sync.tire_slot:
            received = self.sync.last_received
            if received is not None and monotonic() - received < SESSION_TIMEOUT:
                context.eip = base + SPIKE_CONTACT_NEXT
            return
        before = self.sync.event_number
        now = monotonic()
        self.sync.note_tires(slot, wheels, now)
        if self.sync.hosting and self.sync.event_number > before:
            self._display_sync_event(self.sync.events[-1], now)

    def _sync_tires(self, handle, base: int, world: int, now: float) -> None:
        masks = self.sync.tire_masks
        self.puncture_sounds = {key: deadline for key, deadline in self.puncture_sounds.items()
                                if deadline >= now}
        if not any(masks):
            return
        for slot, mask in enumerate(masks):
            if not mask:
                continue
            actor, = read_words(handle, world + 0x14 + slot * 4, 1) or (0,)
            if not actor or self.tire_state.get(slot) == (actor, mask):
                continue
            body, actual = read_words(handle, actor + 0x6E8, 2) or (0, 0xFFFFFFFF)
            if not body or actual != slot:
                continue
            wheel_state = read_words(handle, actor + TIRE_STATE_OFFSET, 2)
            if wheel_state is None:
                continue
            flags, stamp = wheel_state
            additions = mask & ~flags
            if additions:
                if not flags & 0xFF:
                    clock = read_words(handle, base + RACE_CLOCK, 1)
                    if clock is None:
                        continue
                    stamp = clock[0]
                try:
                    # This is the state updated by 0x429070 and read by the stock wheel physics.
                    _write_data(handle, actor + TIRE_STATE_OFFSET, pack("<2I", flags | mask, stamp))
                except OSError:
                    continue
                new_wheels = additions & sum(bit for wheel_slot, bit in self.puncture_sounds
                                             if wheel_slot == slot)
                if new_wheels:
                    self._queue_tire_sound(handle, actor, body, now, new_wheels)
            for wheel in range(4):
                bit = 1 << wheel
                if mask & bit:
                    self.puncture_sounds.pop((slot, bit), None)
            self.tire_state[slot] = actor, mask
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_spike_tires", "slot": slot,
                                       "wheel_mask": mask, "applied": additions}) + "\n")

    def _queue_tire_sound(self, handle, actor: int, body: int, now: float, wheels: int) -> None:
        source = read_words(handle, actor + 0xC58, 3)
        position = read_words(handle, body + 0x2A8, 3)
        if source is None or position is None:
            return
        words = (*source, *position)
        if not all(isfinite(x) and abs(x) <= 100_000 for x in unpack("<6f", pack("<6I", *words))):
            return
        for _ in range(wheels.bit_count()):
            self.projectile_effects.append((now, now + 0.35, "tire", 0, words))

    def _restore_flat_wheel_nodes(self, handle, pose_buffer: int) -> None:
        for address, (buffer, original, applied) in tuple(self.flat_visual_restore.items()):
            if buffer == pose_buffer and read_words(handle, address, len(applied)) == applied:
                try:
                    _write_data(handle, address, pack(f"<{len(original)}I", *original))
                except OSError:
                    continue
            self.flat_visual_restore.pop(address)

    def _begin_flat_wheel_visual(self, handle, base: int, tid: int, context: Wow64Context) -> None:
        pose_buffer, = read_words(handle, base + SKELETON_POSE_BUFFER, 1) or (0,)
        self._restore_flat_wheel_nodes(handle, pose_buffer)
        if not any(self.visual_tire_masks) or not self.wheel_fx_world:
            return
        actor, = (read_words(handle, context.ecx + 4, 1) if context.ecx else None) or (0,)
        body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, 0xFFFFFFFF)
        self.flat_visual_pending = None
        if (pose_buffer and body and slot < 24 and self.visual_tire_masks[slot]
                and read_words(handle, self.wheel_fx_world + 0x14 + slot * 4, 1) == (actor,)):
            self.flat_visual_pending = tid, context.ecx, pose_buffer, self.visual_tire_masks[slot]
        self._arm(handle, base, WHEEL_VISUAL_READY)

    def _finish_flat_wheel_visual(self, handle, base: int, tid: int, context: Wow64Context) -> None:
        pending, self.flat_visual_pending = self.flat_visual_pending, None
        if not pending or pending[:2] != (tid, context.esi):
            return
        _, _, pose_buffer, mask = pending
        if read_words(handle, base + SKELETON_POSE_BUFFER, 1) != (pose_buffer,):
            return
        nodes = read_words(handle, context.ebp - 0x30, 8)
        if nodes is None:
            return
        for index, wheel in enumerate(WHEEL_NODE_ORDER):
            if mask & (1 << wheel):
                # Translate the separate brake mesh with the hub and retain its shape.
                self._apply_flat_wheel_node(handle, pose_buffer, nodes[index], True)
                self._apply_flat_wheel_node(handle, pose_buffer, nodes[index + 4], False)

    def _apply_flat_wheel_node(self, handle, pose_buffer: int, node: int, is_wheel: bool) -> None:
        offset = node - pose_buffer
        if not 0 < offset < SKELETON_NODE_SIZE * 128 or offset % SKELETON_NODE_SIZE:
            return
        # The 0x30-byte EAGL node stores scale, quaternion and translation.
        # The renderer consumes this scratch pose after the wheel update returns.
        if is_wheel:
            self._patch_visual_floats(handle, pose_buffer, node, FLAT_WHEEL_SCALE)
        self._patch_visual_floats(handle, pose_buffer, node + 0x24, None)

    def _patch_visual_floats(self, handle, pose_buffer: int, address: int, factors) -> None:
        count = len(factors) if factors is not None else 1
        original = read_words(handle, address, count)
        if original is None or address in self.flat_visual_restore:
            return
        values = unpack(f"<{count}f", pack(f"<{count}I", *original))
        if factors is not None:
            if not all(isfinite(x) and 0.1 <= abs(x) <= 4 for x in values):
                return
            result = tuple(x * factor for x, factor in zip(values, factors))
        else:
            if not isfinite(values[0]) or abs(values[0]) > 10:
                return
            result = (values[0] - FLAT_WHEEL_DROP,)
        blob = pack(f"<{count}f", *result)
        try:
            _write_data(handle, address, blob)
        except OSError:
            return
        self.flat_visual_restore[address] = pose_buffer, original, unpack(f"<{count}I", blob)

    def _capture_flat_tire_effect(self, handle, base: int, context: Wow64Context) -> None:
        self._arm(handle, base, FLAT_TIRE_SPARK_NEXT)
        world = self.wheel_fx_world
        if not world or not self.sync:
            return
        now = monotonic()
        if self.sync.hosting:
            if not self.sync.peers:
                return
        elif self.sync.last_received is None or now - self.sync.last_received >= SESSION_TIMEOUT:
            return
        actor, wheel = context.ecx, context.edi
        body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, 0xFFFFFFFF)
        if (actor != context.esi or not body or not 0 <= slot < 24 or not 0 <= wheel < 4
                or read_words(handle, world + 0x14 + 4 * slot, 1) != (actor,)):
            return
        if self.sync.hosting:
            owned = all(other != slot for _, other in self.sync.peer_tire_slots.values())
        else:
            owned = slot == self.sync.tire_slot
        if owned:
            key = slot * 4 + wheel
            if now - self.wheel_fx_at.get(key, float("-inf")) >= WHEEL_FX_INTERVAL:
                args = read_words(handle, context.esp, 3)
                words = read_words(handle, args[0], 3) if args and args[0] else None
                if not words:
                    return
                position = unpack("<3f", pack("<3I", *words))
                intensity, = unpack("<f", pack("<I", args[1]))
                if not isfinite(intensity) or any(not isfinite(p) or abs(p) > 100_000 for p in position):
                    return
                strength = max(1, min(100, round(intensity * 100)))
                self.wheel_fx_at[key] = now
                self.wheel_fx_playback.append((now, (key, strength, *position)))
                height = self._skid_height(handle, actor, wheel, position)
                self.sync.note_wheel_effect(key, strength, position, now, height)
        # 0x41F500 is a thiscall with RET 12. Replay shares the sampled origin.
        context.esp += 12
        context.eip = base + FLAT_TIRE_SPARK_NEXT

    @staticmethod
    def _skid_height(handle, actor: int, wheel: int, position) -> int:
        contact = actor + 0x7CC + wheel * 0x128
        surface, = read_words(handle, contact + 0x4C, 1) or (0xFFFFFFFF,)
        if ((surface >> 16) & 31) not in PAVED_WHEEL_SURFACES:
            return NO_SKID_HEIGHT
        words = read_words(handle, contact, 19)
        if not words or not words[6]:
            return NO_SKID_HEIGHT
        values = unpack("<19f", pack("<19I", *words))
        ax, ay, az, nx, ny, nz = values[:6]
        corners = [(values[i], values[i + 2]) for i in (7, 10, 13, 16)]
        if (not all(isfinite(v) and abs(v) <= 100_002 for v in values[:6])
                or abs(ny) < 0.1
                or any(not isfinite(v) or abs(v) > 100_002 for pair in corners for v in pair)):
            return NO_SKID_HEIGHT
        x, y, visual_z = position
        z = -visual_z
        edges = [(bx - ax) * (z - az) - (bz - az) * (x - ax)
                 for (ax, az), (bx, bz) in zip(corners, corners[1:] + corners[:1])]
        area = sum(ax * bz - az * bx
                   for (ax, az), (bx, bz) in zip(corners, corners[1:] + corners[:1]))
        if abs(area) < 0.001 or (min(edges) < -0.02 and max(edges) > 0.02):
            return NO_SKID_HEIGHT
        pavement_y = ay - ((x - ax) * nx + (z - az) * nz) / ny
        correction = round((pavement_y - y) * 1000)
        return correction if -1500 <= correction <= 1500 else NO_SKID_HEIGHT

    def _next_skid_track(self, handle, base, address, tid, context):
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        manager, = (read_words(handle, state + 0x74, 1) if state else None) or (0,)
        graphics, = (read_words(handle, state + 0x8C, 1) if state else None) or (0,)
        settings, = (read_words(handle, graphics + 4, 1) if graphics else None) or (0,)
        if not manager or not settings >> 24:
            return context
        key, points = self.sync.skid_tracks.popleft()
        action = NATIVE_SKID_CREATE, manager, (), None, ("skid_create", manager, 0, (key, points))
        return self._invoke_hazard(handle, base, address, tid, context, action)

    def _append_skid(self, handle, base, address, tid, context, manager, trail, key, points):
        frame = context.esp - 48
        data = pack("<3I4fIf3f", address, trail, frame + 36, 0., 0., 0.,
                    0.24, 1, 0.66, *points[0])
        completion = ("skid_append", manager, trail, (key, points[1:]))
        result = self._invoke_wheel_fx(handle, base, tid, context, NATIVE_SKID_APPEND,
                                       frame, data, manager, completion)
        if result is context:
            self._close_skid(handle, trail)
        return result

    @staticmethod
    def _close_skid(handle, trail: int) -> None:
        try:
            # 0x4CE340 only sets this closed flag on the native trail.
            _write_data(handle, trail + 0x48, b"\x01")
        except OSError:
            return

    def _next_wheel_effect(self, handle, base, address, tid, context):
        now = monotonic()
        for entry in tuple(self.wheel_fx_playback):
            ready, row = entry
            if now < ready:
                continue
            self.wheel_fx_playback.remove(entry)
            if now - ready > WHEEL_FX_MAX_AGE:
                continue
            slot, wheel = divmod(row[0], 4)
            actor, = read_words(handle, self.wheel_fx_world + 0x14 + 4 * slot, 1) or (0,)
            if not actor:
                continue
            body, actual = read_words(handle, actor + 0x6E8, 2) or (0, 0xFFFFFFFF)
            flags, = read_words(handle, actor + TIRE_STATE_OFFSET, 1) or (0,)
            if not body or actual != slot or not flags & (1 << wheel):
                continue
            _, strength, *position = row
            frame = context.esp - 40
            data = pack("<2IfI6f", address, frame + 16, strength / 100, frame + 28,
                        *position, 0., 1., 0.)
            followup = ("wheel_smoke", 0, 0, (strength, position))
            return self._invoke_wheel_fx(handle, base, tid, context, FLAT_TIRE_SPARKS,
                                         frame, data, actor, followup)
        return context

    def _invoke_wheel_fx(self, handle, base, tid, context, routine, frame, data, actor, completion):
        try:
            _write_data(handle, frame, data)
        except OSError:
            return context
        self._arm(handle, base, LAN_CLIENT_TICK)
        self.hazard_call = tid, context, completion
        next_context = Wow64Context.from_buffer_copy(bytes(context))
        next_context.esp = frame
        next_context.ecx = actor
        next_context.eip = base + routine
        return next_context

    def _radio_bank(self, handle, base: int, index: int):
        if not 0 <= index < RADIO_BANK_COUNT:
            return
        entry = base + SPEECH_BANK_TABLE + index * SPEECH_BANK_STRIDE
        words = read_words(handle, entry, SPEECH_BANK_STRIDE // 4)
        if words is None or words[0] == 0xFFFFFFFF or not words[21]:
            return
        path = PureWindowsPath(pack("<20I", *words[1:21]).split(b"\0", 1)[0].decode("ascii", "ignore"))
        if path.name.casefold() in POLICE_ARCHIVES and len(path.parts) >= 2:
            return words[0], path, words[-1]

    def _radio_clip(self, path: PureWindowsPath, start: int, offset: int) -> int | None:
        if self.game_dir is None:
            return
        language = path.parent.name.casefold()
        if not language.isascii() or not language.isalpha():
            return
        archive = self.game_dir / "audio" / "speech" / language / path.name
        known = self.radio_clips.get((archive, start, offset))
        if known is not None:
            return known
        try:
            with archive.open("rb") as file:
                if archive not in self.radio_archives:
                    header = file.read(16)
                    if len(header) != 16 or header[:4] not in (b"BIGF", b"BIG4"):
                        return
                    count, end = unpack(">II", header[8:])
                    if not 0 < count <= 4096 or not 16 <= end <= 1_000_000:
                        return
                    directory = file.read(end - 16)
                    entries = {}
                    cursor = 0
                    for _ in range(count):
                        if cursor + 8 > len(directory):
                            return
                        member_start, size = unpack(">II", directory[cursor:cursor + 8])
                        end_name = directory.find(b"\0", cursor + 8)
                        if end_name < 0:
                            return
                        name = directory[cursor + 8:end_name].lower()
                        if name.endswith(b".dat"):
                            entries[member_start] = name, size
                        cursor = end_name + 1
                    self.radio_archives[archive] = entries
                member = self.radio_archives[archive].get(start)
                if member is None or offset < 0 or offset + 8 > member[1]:
                    return
                name, size = member
                file.seek(start + offset)
                sample = file.read(min(1024, size - offset))
                if len(sample) >= 8 and sample[:4] == b"SCHl":
                    clip = crc32(language.encode("ascii") + b"/" + name + sample)
                    self.radio_clips[archive, start, offset] = clip
                    return clip
        except OSError:
            return

    def _radio_sample_context(self, handle, base: int, tid: int, context: Wow64Context):
        self._arm(handle, base, SPEECH_RETURN)
        caller, _, offset = read_words(handle, context.ebp + 4, 3) or (0, 0, 0)
        if caller != base + SPEECH_CALLBACK_RETURN:
            return
        bank = self._radio_bank(handle, base, context.eax)
        if not bank:
            return
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        if not state or read_words(handle, state + 0x48, 1) != (self.sync_config,):
            return
        network, = read_words(handle, state + 0x68, 1) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        if phase & 0xFFFF != 5:
            return
        _, path, start = bank
        clip = self._radio_clip(path, start, offset)
        if clip is None:
            return
        if not self.sync.hosting:
            received = self.sync.last_received
            now = monotonic()
            if received is not None and now - received < SESSION_TIMEOUT:
                if self.sync.offer_guest_radio((context.eax, offset, clip), now):
                    context.eip = base + SPEECH_EPILOGUE
                    self._log_radio("offered", context.eax, offset, clip)
            return
        speech, = read_words(handle, state + 0x54, 1) or (0,)
        now = monotonic()
        planned = self._hold_radio_channel(handle, base, speech, now + RADIO_LEAD) if self.sync.peers else None
        self.radio_pending = tid, context.ebp, (context.eax, offset, clip), planned
        self._arm(handle, base, SPEECH_STREAM_STARTED)

    def _radio_started(self, handle, base: int, tid: int, context: Wow64Context) -> None:
        pending, self.radio_pending = self.radio_pending, None
        if (self.sync is None or not self.sync.hosting or not pending
                or pending[:2] != (tid, context.ebp)):
            return
        _, _, sample, planned = pending
        now = monotonic()
        start = now
        if planned:
            key, release = planned
            if context.eax == key[1]:
                start = max(now, release)
            else:
                self.radio_holds.pop(key, None)
        if context.eax >= 0x80000000:
            return
        self.sync.note_timed(POLICE_RADIO, UNKNOWN_PLAYER, sample, start)
        self.sync.send_events(now)              # at once; the rest waits for the next frame
        self._log_radio("scheduled" if planned and start > now else "sent", *sample)

    def _hold_radio_channel(self, handle, base: int, speech: int, release: float):
        if not speech or release <= monotonic():
            return
        channel_id, = read_words(handle, speech + 0x10, 1) or (0xFFFFFFFF,)
        channels, = read_words(handle, base + AUDIO_CHANNEL_COUNT, 1) or (0,)
        if not 0 <= channel_id < (channels & 0xFF):
            return
        channel, = read_words(handle, base + AUDIO_CHANNEL_TABLE + channel_id * 4, 1) or (0,)
        generation, = (read_words(handle, channel + 0xC, 1) if channel else None) or (0x80000000,)
        if generation & 0x800000FF:
            return
        following = generation + 0x100
        handle_id = (following if following < 0x80000000 else 0) | channel_id
        key = channel, handle_id
        self.radio_holds[key] = release
        if base + RADIO_CHANNEL_NEXT not in self.armed:
            self._arm(handle, base, RADIO_CHANNEL_SERVICE)
        return key, release

    def _service_radio_channel(self, handle, base: int, context: Wow64Context):
        now = monotonic()
        self.radio_holds = {key: release for key, release in self.radio_holds.items() if now < release}
        if not self.radio_holds:
            return
        self._arm(handle, base, RADIO_CHANNEL_NEXT)
        channel = context.ebp
        if not any(key[0] == channel for key in self.radio_holds):
            return
        active, = read_words(handle, channel + 0x11C, 1) or (0,)
        # The sound worker resolves the next SCHl descriptor from this link.
        address = active or channel + 0x104
        following, = read_words(handle, address, 1) or (0,)
        stream, = (read_words(handle, following + 0xC, 1) if following else None) or (0xFFFFFFFF,)
        if (channel, stream) in self.radio_holds:
            context.eip = base + RADIO_CHANNEL_NEXT

    def _next_radio_sample(self, handle, base: int):
        now = monotonic()
        while self.radio_queue:
            deadline, index, offset, clip, play_at = self.radio_queue.popleft()
            if now > deadline:
                continue
            bank = self._radio_bank(handle, base, index)
            if not bank:
                self._log_radio("unavailable", index, offset, clip)
                continue
            handle_id, path, start = bank
            if self._radio_clip(path, start, offset) != clip:
                self._log_radio("different_clip", index, offset, clip)
                continue
            state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
            speech, = (read_words(handle, state + 0x54, 1) if state else None) or (0,)
            if speech and read_words(handle, speech + 0x14, 1) not in (None, (0,)):
                planned = self._hold_radio_channel(handle, base, speech, play_at)
                return PLAY_SPEECH, speech, (handle_id, offset, 0), None, ("radio", index, offset, (clip, planned))

    def _log_radio(self, status, bank, offset, clip):
        with self.report.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"probe": "lan_police_radio", "status": status, "bank": bank,
                                   "sample_offset": offset, "sample_crc": clip}) + "\n")

    def _stock_grid_positions(self, handle, world: int,
                              indices: tuple[int, ...] = (STOCK_HOST_GRID, *STOCK_BOT_GRID)) -> dict:
        positions = {}
        for index in indices:
            point = read_words(handle, world + GRID_POSITION_OFFSET + index * 12, 3)
            if point is None:
                return {}
            xyz = unpack("<3f", pack("<3I", *point))
            if not all(map(isfinite, xyz)) or not any(xyz) or xyz in positions.values():
                return {}
            positions[index] = xyz
        return positions

    def _police_spawn_result(self, handle, base: int, manager: int, entry: int) -> dict:
        group, count, entries = read_words(handle, manager + 4, 3) or (0, 0, 0)
        if group != 1 or not entries or not entries <= entry < entries + count * 0x28:
            return {}
        index, remainder = divmod(entry - entries, 0x28)
        if remainder:
            return {}
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        if not state:
            return {"track_spawn_index": index}
        level, = read_words(handle, state + 0x18, 1) or (0,)
        result = {"track_spawn_index": index, "track_group": group, "available_points": count}
        if not level:
            return result
        records, = read_words(handle, level + 0x58, 1) or (0,)
        point = read_words(handle, records + index * 0x24, 3) if records else None
        if point is not None:
            xyz = unpack("<3f", pack("<3I", *point))
            if all(map(isfinite, xyz)):
                result["track_position_xyz"] = xyz
        return result

    def _local_lan_result(self, handle, base: int) -> dict:
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        if not state:
            return {}
        config, = read_words(handle, state + 0x48, 1) or (0,)
        race_manager, = read_words(handle, state + 0x5C, 1) or (0,)
        if not config or not race_manager or read_words(handle, config + 0x94, 2) != (5, 0):
            return {}
        if read_words(handle, config + 0xF8, 3) != (1, 0, 0):
            return {}
        race, = read_words(handle, race_manager + 4, 1) or (0,)
        if not race or read_words(handle, race, 1) != (base + LAN_RACE_VTABLE,):
            return {}
        result = read_words(handle, race + 0x248 + 0x370, 1)
        if result is None:
            return {}
        place, = result
        if place >= 0x80000000:
            place -= 0x100000000
        return {"finish_place": place, "classified_as_finished": place > 0,
                "busted_seen": self.busted}

    def _pending_lan_finish(self, handle, base: int, state: int, race: int) -> tuple[int, ...]:
        if not self.shared_racers or read_words(handle, race, 1) != (base + LAN_RACE_VTABLE,):
            return ()
        config, = read_words(handle, state + 0x48, 1) or (0,)
        expected_config, count = self.shared_racers
        if config != expected_config or read_words(handle, config + 0x94, 2) != (5, 0):
            return ()
        finished = False
        pending = []
        for slot in range(count):
            row = read_words(handle, config + 0xF8 + slot * 0x54, 3)
            if row is None:
                return ()
            if row[2] or not (row[0] or row[1]):
                continue
            record = race + 0x248 + slot * 0x3DC
            places = read_words(handle, record + 0x370, 2)
            flags = read_words(handle, record + 0x3AC, 1)
            if places is None or flags is None:
                return ()
            finish, finish_time = places
            if 0 < finish < 0x80000000:
                finished = True
            elif (flags[0] & 0xFFFFFF) == 0 and finish_time >= 0x80000000:
                pending.append(slot)
        return tuple(pending) if finished else ()

    def _active_lan_guest(self, handle, base: int) -> tuple:
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        if not state:
            return ()
        config, = read_words(handle, state + 0x48, 1) or (0,)
        network, server, client = read_words(handle, state + 0x68, 3) or (0, 0, 0)
        if (not all((config, network, server, client))
                or read_words(handle, config + 0x94, 2) != (5, 0)
                or read_words(handle, server + 0x2C, 1) != (0,)
                or read_words(handle, client + 0x44, 1) in (None, (0,))):
            return ()
        phase, = read_words(handle, network + 8, 1) or (0,)
        identity, status = read_words(handle, client + 0x178, 2) or (0, 0)
        slot = identity >> 16
        if (phase & 0xFFFF) != 5 or (status & 0xFFFF) != 9 or slot >= LAN_MAX_HUMANS:
            return ()
        row = read_words(handle, config + 0xF8 + slot * 0x54, 3)
        if row != (1, 0, 0):
            return ()
        manager, = read_words(handle, state + 0x5C, 1) or (0,)
        race, = (read_words(handle, manager + 4, 1) if manager else None) or (0,)
        if not race or read_words(handle, race, 1) != (base + LAN_RACE_VTABLE,):
            return ()
        return client, race + 0x248 + slot * 0x3DC, slot

    def _after_vehicle_step(self, handle, base: int) -> None:
        now = monotonic()
        step, = read_words(handle, base + SIMULATION_STEP, 1) or (0,)
        for body, (written, pose, at_step, velocity) in self.vehicle_render_poses.items():
            if now - written > 0.25:
                continue
            # The playback may miss a step when the game makes two for one picture: on at the car's speed.
            missed = min(max(step - at_step, 0), 6) / 60
            pose = (*(place + speed * missed for place, speed in zip(pose, velocity)), *pose[3:])
            rotation = pose[3:]
            inverse = (*rotation[0::3], *rotation[1::3], *rotation[2::3])
            try:
                _write_data(handle, body + 0x2A8, pack("<12f", *pose))
                _write_data(handle, body + 0x48, pack("<9f", *inverse))
            except OSError:
                return

    def _invoke_hazard(self, handle, base, address, tid, context, action):
        routine, native, args, pose, completion = action
        if pose is None:
            frame = context.esp - 4 * (1 + len(args))
            data = pack(f"<{1 + len(args)}I", address, *args)
        else:
            # Put the two argument arrays above the synthetic return frame.
            array_offset = 4 * (3 + len(args))
            frame = context.esp - array_offset - 48
            xyz = frame + array_offset
            data = pack(f"<{3 + len(args)}I12f", address, xyz, xyz + 12, *args, *pose)
        try:
            _write_data(handle, frame, data)
        except OSError:
            return context
        self._arm(handle, base, LAN_CLIENT_TICK)
        self.hazard_call = tid, context, completion
        placement = Wow64Context.from_buffer_copy(bytes(context))
        placement.esp = frame
        placement.ecx = native
        placement.eip = base + routine
        return placement

    def _play_projectile_effect(self, handle, base, address, tid, context):
        now = monotonic()
        while self.projectile_effects and self.projectile_effects[0][0] <= now:
            _, deadline, effect, kind, position = self.projectile_effects.popleft()
            if now > deadline:
                continue
            if effect == "tire":
                routine = TIRE_POP_SOUND
                data = pack("<13I", address, 0xA04, 0, 4, 0x19, 0x7F, 0x7F, *position)
                frame = context.esp - len(data)
            elif effect == "sound":
                routine = PROJECTILE_SOUND
                data = pack("<I3f2I", address, *position, kind, 100)
                frame = context.esp - len(data)
            else:
                routine = PROJECTILE_PARTICLES
                frame = context.esp - 56
                data = pack("<8I6f", address, frame + 32, frame + 44, kind, 0x3F800000,
                            base + 0x2653FC, 0, 0, *position, 0., 1., 0.)
            try:
                _write_data(handle, frame, data)
            except OSError:
                return context
            self._arm(handle, base, LAN_CLIENT_TICK)
            self.hazard_call = tid, context, None
            effect_context = Wow64Context.from_buffer_copy(bytes(context))
            effect_context.esp = frame
            effect_context.eip = base + routine
            return effect_context
        return context

    def _step_over(self, handle, base: int, address: int, context: Wow64Context) -> None:
        """Do the instruction under a breakpoint that is met in every frame here, and leave the breakpoint.

        Putting the instruction back and stopping again behind it doubled the stops of every frame.
        """
        offset = address - base
        if offset == LAN_CLIENT_TICK:
            wanted = bool(self.sync is not None or self.observer_ticks or self.quota_patrol_slots or self.quota_race
                          or self.hazard_call is not None or self.observer_call is not None)
        elif offset == SET_ACTOR_ENABLED:
            wanted = self.sync is not None
        else:
            wanted = bool(self.vehicle_render_poses)
        if not wanted and address in self.armed:
            original, _ = self.armed.pop(address)
            _write_byte(handle, address, original)
        if context.eip != address:                      # a call of the mod's own comes first; it returns here
            return
        if offset == LAN_CLIENT_TICK:                   # movsx eax, word [ebx+0x17C]
            state, = read_words(handle, context.ebx + 0x17C, 1) or (None,)
            if state is None:
                if wanted:
                    original, _ = self.armed.pop(address)
                    _write_byte(handle, address, original)
                return
            state &= 0xFFFF
            context.eax = state | 0xFFFF0000 if state & 0x8000 else state
            context.eip = base + LAN_CLIENT_TICK_NEXT
            self.frame_passed = True
        elif offset == SET_ACTOR_ENABLED:               # push ebp
            _write_data(handle, context.esp - 4, pack("<I", context.ebp))
            context.esp -= 4
            context.eip = address + 1
        else:                                           # test bl, bl
            value = context.ebx & 0xFF
            flags = context.eflags & ~0x8D5             # carry, parity, adjust, zero, sign, overflow
            flags |= (not value) << 6 | value & 0x80 | (not value.bit_count() & 1) << 2
            context.eflags = flags
            context.eip = base + VEHICLE_RENDER_CALLS[offset]

    def _lan_observer_context(self, handle, base: int, address: int, tid: int,
                              context: Wow64Context) -> Wow64Context:
        if address == base + LAN_CLIENT_TICK and self.hazard_call is not None:
            call_tid, original, completion = self.hazard_call
            if tid == call_tid:
                self.hazard_call = None
                if completion:
                    kind, slot, native, detail = completion
                    if kind == "spike":
                        entry, pose = detail
                        registered = dict(self._spike_pool(handle, base)).get(slot)
                        if registered and registered[0] == native and registered[2]:
                            self.remote_spikes[slot] = native, entry
                            action = self._prepare_spike(handle, slot, registered, entry,
                                                         pose, new=True)
                            if action is not None:
                                return self._invoke_hazard(handle, base, address, tid,
                                                           original, action)
                    elif kind == "skid_create":
                        key, points = detail
                        if context.eax:
                            return self._append_skid(handle, base, address, tid, original,
                                                     slot, context.eax, key, points)
                    elif kind == "skid_append":
                        key, remaining = detail
                        if context.eax & 0xFF and remaining:
                            return self._append_skid(handle, base, address, tid, original,
                                                     slot, native, key, remaining)
                        self._close_skid(handle, native)
                    elif kind == "wheel_smoke":
                        strength, position = detail
                        frame = original.esp - 56
                        data = pack("<4If3I6f", address, frame + 32, frame + 44, TIRE_SMOKE_EMITTER,
                                    max(0.15, strength / 160), base + 0x2653FC, 0, 0,
                                    *position, 0., 1., 0.)
                        return self._invoke_wheel_fx(handle, base, tid, original, PROJECTILE_PARTICLES,
                                                     frame, data, 0, None)
                    elif kind == "unspike":
                        self.remote_spikes.pop(slot, None)
                        self.placed_spikes.pop(slot, None)
                    elif kind == "seed_patrol":
                        entry, index, point, heading = detail
                        if context.eax & 0xFF and read_words(handle, entry + 0x1C, 1) == (native,):
                            self.patrol_seed_points[slot] = (point, heading)
                            actor, = read_words(handle, native + 0x170, 1) or (0,)
                            with self.report.open("a", encoding="utf-8") as file:
                                file.write(json.dumps({"probe": "lan_moving_patrol", "slot": slot,
                                                       "track_spawn_index": index, "position": point,
                                                       "heading": heading}) + "\n")
                            if actor:
                                speed = unpack("<I", pack("<f", PATROL_START_SPEED))[0]
                                action = (SET_CAR_FORWARD_SPEED, actor, (speed,), None, None)
                                return self._invoke_hazard(handle, base, address, tid, original, action)
                    elif kind == "patrol_place":
                        flags, = read_words(handle, detail + 0x2D8, 1) or (0,)
                        if not flags & 0xFF:
                            action = SET_ACTOR_ENABLED, native, (1,), None, ("patrol_on", slot, native, detail)
                            return self._invoke_hazard(handle, base, address, tid, original, action)
                        self.remote_patrols[slot] = native
                    elif kind == "patrol_on":
                        flags, = read_words(handle, detail + 0x2D8, 1) or (0,)
                        if flags & 0xFF:
                            self.remote_patrols[slot] = native
                    elif kind == "patrol_off":
                        self.remote_patrols.pop(slot, None)
                    elif kind == "roadblock":
                        flags, = read_words(handle, native + 0xD4, 1) or (1,)
                        if flags & 0xFF == 0:
                            action = SET_ACTOR_ENABLED, native, (1,), None, ("roadblock_on", slot, native, 0)
                            return self._invoke_hazard(handle, base, address, tid, original, action)
                        self.placed_roadblock_cars[slot] = native
                    elif kind == "projectile":
                        self.remote_projectiles[slot] = native
                    elif kind == "unprojectile":
                        self.remote_projectiles.pop(slot, None)
                    elif kind == "quota_bust":
                        self.quota_replaying = False
                        police, record, before = detail
                        after = self._cop_slot_state(handle, record)
                        self._quota_log({"probe": "lan_quota_bust_applied", "police_slot": police,
                                         "suspect_slot": slot, "suspect_before": before,
                                         "suspect_after": after})
                        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
                        if after == "racing" and (self.sync is None or self.sync.hosting
                                                  or slot == self._local_lan_slot(handle, state)):
                            # This PC owns the AI speeders: the LAN race's own busted routine takes the
                            # car out of the race (DNF, as in Lap Knockout) so it cannot reset and go on.
                            action = (LAN_PLAYER_BUSTED, native, (police & 0xFFFFFFFF, slot, 0), None,
                                      ("quota_arrest", slot, native, (police, record)))
                            return self._invoke_hazard(handle, base, address, tid, original, action)
                    elif kind == "quota_show":
                        shown, = read_words(handle, detail + 0x2D8, 1) or (0,)
                        self._quota_log({"probe": "lan_quota_speeder_shown", "slot": slot,
                                         "shown": shown & 0xFF})
                    elif kind == "quota_ai_pursuit":
                        # Why a request did or did not start a pursuit: the manager allows two at once
                        # (+0x58) and keeps two suspect entries (+0x2C suspect, +0x60 roadblock index).
                        manager = base + POLICE_MANAGER_OBJECT
                        active = (read_words(handle, manager + 0x58, 1) or (0,))[0] & 0xFFFF
                        entries = [read_words(handle, e + 0x2C, 1) + read_words(handle, e + 0x60, 1)
                                   if read_words(handle, e, 1) else None for e in self._suspect_entries(base)]
                        flag_buffer = C.create_string_buffer(2)
                        flags = (flag_buffer.raw if read_process(handle, base + 0x30319A, flag_buffer, 2, None)
                                 else None)
                        self._quota_log({"probe": "lan_quota_ai_pursuit", "police_slot": slot,
                                         "suspect_slot": detail[0], "distance": detail[1],
                                         "started": hex(context.eax), "active": active,
                                         "entries": [[hex(v) for v in e] if e else None for e in entries],
                                         "flags": list(flags) if flags else None,
                                         "police_pursuit": hex(self._pursuit_of(handle, native))})
                    elif kind == "quota_drop":
                        # Without a word on the radio: he did not get away, somebody else arrested him.
                        action = (PURSUIT_ESCAPED, base + POLICE_MANAGER_OBJECT, (native,), None,
                                  ("quota_dropped", slot, native, None))
                        return self._invoke_hazard(handle, base, address, tid, original, action)
                    elif kind == "quota_escape":
                        state_after, result = read_words(handle, native + SUSPECT_STATE, 2) or (None, None)
                        distance, voice = detail
                        self._quota_log({"probe": "lan_quota_pursuit_lost", "suspect_slot": slot,
                                         "entry": hex(native), "distance": distance, "voice": voice,
                                         "state": state_after, "result": result})
                        action = (PURSUIT_ESCAPED, base + POLICE_MANAGER_OBJECT, (native,), None,
                                  ("quota_escape_end", slot, native, detail))
                        return self._invoke_hazard(handle, base, address, tid, original, action)
                    elif kind == "quota_escape_end":
                        # Radio: the got-away call (VA 0x4A8A60), which Be the Cop races skip.
                        game, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
                        speech, = (read_words(handle, game + 0x54, 1) if game else None) or (0,)
                        # The chasing player's own voice (the unit number they were given); for an
                        # AI unit the police channel the game uses.
                        voice = detail[1]
                        channel, = ((voice,) if voice is not None else
                                    (read_words(handle, speech + SPEECH_POLICE_CHANNEL, 1) if speech else None)
                                    or (0xFFFFFFFF,))
                        if speech and channel != 0xFFFFFFFF:
                            words = (SPEECH_LOST_EVENT, channel, 0, 0, 0, 0, 0, 0, 2, 0, 0)
                            action = (SPEECH_EVENT, speech, words, None,
                                      ("quota_escape_radio", slot, native, channel))
                            return self._invoke_hazard(handle, base, address, tid, original, action)
                        self._quota_log({"probe": "lan_quota_escape_radio", "suspect_slot": slot,
                                         "channel": hex(channel), "played": False})
                    elif kind == "quota_escape_radio":
                        self._quota_log({"probe": "lan_quota_escape_radio", "suspect_slot": slot,
                                         "channel": hex(detail)})
                    elif kind == "quota_ai_call":
                        call, controller = detail
                        if context.eax & 0xFF:
                            action = self._quota_ai_called(handle, base, slot, native, call, controller)
                            if action:
                                return self._invoke_hazard(handle, base, address, tid, original, action)
                        elif call == "roadblock":
                            _write_data(handle, native + 0x10, pack("<I", 0xFFFFFFFF))   # no place ahead: again later
                    elif kind == "quota_roadblock_leave":
                        _write_data(handle, native + 0x60, pack("<i", -1))
                        _write_data(handle, native + 0x10, pack("<i", -1))    # or VA 0x4AC124 builds it again
                    elif kind == "quota_catch_up":
                        self._quota_catch_up_place(handle, native, detail[0], slot, detail[1])
                    elif kind == "quota_patrol_start":
                        self._quota_log({"probe": "lan_quota_patrol_start", "slot": slot, "position": detail})
                    elif kind == "quota_end":
                        self._quota_log({"probe": "lan_quota_race_end", "seconds": QUOTA_END_SECONDS})
                    elif kind == "quota_arrest":
                        police, record = detail
                        after = self._cop_slot_state(handle, record)
                        self._quota_log({"probe": "lan_quota_arrest_applied", "police_slot": police,
                                         "suspect_slot": slot, "suspect_after": after})
                        self._quota_busted_text(handle, base, slot, after)
                    elif kind == "manual_arrest":
                        self._complete_cop_arrest(handle, base, detail)
                    elif kind == "radio":
                        clip, planned = detail
                        if planned and context.eax != planned[0][1]:
                            self.radio_holds.pop(planned[0], None)
                        status = "replayed" if context.eax < 0x80000000 else "audio_error"
                        self._log_radio(status, slot, native, clip)
                    elif kind == "roadblock_on":
                        self.placed_roadblock_cars[slot] = native
                    elif kind in ("heli", "unheli"):
                        try:
                            reserved = 1 if kind == "heli" else 0
                            _write_data(handle, native + 0x15C, bytes((reserved,)))
                        except OSError:
                            return original
                        if reserved:
                            self.remote_helicopters[slot] = native
                        else:
                            self.remote_helicopters.pop(slot, None)
                        self._list_helicopters(handle, self.remote_helicopters.values())
                        self._quota_log({"probe": "lan_helicopter_copy", "shown": bool(reserved)})
                return original
        if self.observer_call is not None:
            call_tid, original, slot = self.observer_call
            if address == base + LAN_CLIENT_TICK and tid == call_tid:
                self.observer_call = None
                self.observer_ticks = 0
                with self.report.open("a", encoding="utf-8") as file:
                    file.write(json.dumps({"probe": "lan_observer_camera", "player_slot": slot,
                                           "camera_switched": context.eax == 1}) + "\n")
                return original
        if self.quota_patrol_slots and self.sync is not None and (not self.sync.hosting or self.paired_pursuit):
            self.quota_patrol_slots = set()  # the host owns the AI patrol; paired pursuit seeds its own
        if self.quota_race and self.sync is None:
            self._arm(handle, base, QUOTA_LAP_CALLBACK)
            # Solo: the same Be the Cop tick as on LAN (end rule, escapes, busted racers out, no resets).
            state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
            world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
            action = self._quota_tick(handle, base, state, world, monotonic()) if state else None
            if action is None and self.quota_patrol_slots:
                action = self._quota_patrol_action(handle, base)
            if action and self.hazard_call is None and not self.observer_ticks:
                return self._invoke_hazard(handle, base, address, tid, context, action)
        elif self.quota_patrol_slots:
            action = self._quota_patrol_action(handle, base)
            if action and self.hazard_call is None and not self.observer_ticks:
                return self._invoke_hazard(handle, base, address, tid, context, action)

        if self.sync is not None:
            action = self._sync_tick(handle, base, on_game_tick=True)
            if action and not self.observer_ticks and self.hazard_call is None:
                return self._invoke_hazard(handle, base, address, tid, context, action)
            if not self.observer_ticks and self.hazard_call is None:
                radio = self._next_radio_sample(handle, base) if self.radio_queue else None
                if radio:
                    return self._invoke_hazard(handle, base, address, tid, context, radio)
                if self.projectile_effects and self.projectile_effects[0][0] <= monotonic():
                    return self._play_projectile_effect(handle, base, address, tid, context)
                now = monotonic()
                if self.wheel_fx_world and self.sync.skid_tracks and now >= self.skid_render_at:
                    self.skid_render_at = now + 0.05
                    skid = self._next_skid_track(handle, base, address, tid, context)
                    if skid is not context:
                        return skid
                if self.wheel_fx_world and self.wheel_fx_playback:
                    return self._next_wheel_effect(handle, base, address, tid, context)

        guest = self._active_lan_guest(handle, base)
        if not guest or not self.observer_ticks or context.ebx != guest[0]:
            return context
        self.observer_ticks -= 1
        client, record, slot = guest
        finish, finish_time = read_words(handle, record + 0x370, 2) or (0, 0xFFFFFFFF)
        flags, = read_words(handle, record + 0x3AC, 1) or (0,)
        # The stock spectator routine recognizes these terminal states. Keep
        # the race result under the game's control and only change the camera.
        terminal = (flags & 0xFFFFFF) != 0 or finish_time < 0x80000000
        if (finish == 0 or finish >= 0x80000000) and terminal:
            try:
                _write_data(handle, context.esp - 4, pack("<I", address))
            except OSError:
                return context
            self._arm(handle, base, LAN_CLIENT_TICK)
            self.observer_call = (tid, context, slot)
            observer = Wow64Context.from_buffer_copy(bytes(context))
            observer.esp -= 4
            observer.ecx = client
            observer.eip = base + LAN_OBSERVER_CAMERA
            return observer
        if not self.observer_ticks:
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_observer_camera", "player_slot": slot,
                                       "status": "no native DNF state observed"}) + "\n")
        return context

    def _set_advanced_difficulty(self, handle, base: int) -> dict:
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, = (read_words(handle, state + 0x48, 1) if state else None) or (0,)
        if not config or read_words(handle, config + 0x94, 2) != (5, 0):
            return {}
        previous = read_words(handle, config + 0xC0, 1)
        if previous is None:
            return {}
        if previous != (ADVANCED_DIFFICULTY,):
            _write_data(handle, config + 0xC0, pack("<I", ADVANCED_DIFFICULTY))
        return {"difficulty": "Advanced", "previous_difficulty": previous[0]}

    def _set_player_police_skin(self, handle, config: int, rows: tuple) -> dict:
        if len(rows) != 2:
            return {"status": "needs two drivers in the native LAN roster"}
        host_car = rows[0][15]
        if host_car not in PLAYER_POLICE_CARS:
            return {"status": "host car has no supported police skin", "car": host_car}
        # Both native human constructors take the skin from roster field +0x40.
        # Keep the host's human flags, model, and network slot.
        _write_data(handle, config + 0xF8 + 0x40, pack("<I", PLAYER_POLICE_SKIN))
        self.cop_grid_config = config
        return {"status": "assigned", "slot": 0, "car": host_car, "skin": PLAYER_POLICE_SKIN}

    def _setup_lan_quota(self, handle, base: int, config: int) -> dict:
        """Build a LAN Be the Cop roster the way the single-player Quota screen does.

        Single-player Be the Cop (captured from the same build): the human row has +0x08 = 1
        (police), model 7 (Crown Victoria) and skin 15. AI police rows use model 7 with +0x08 = 1.
        AI speeders are rows with an AI profile at +0x34 and their own car at +0x3C.

        Roles follow the roster order, which is the join order: the first two humans drive police
        cars and the others race. A local police driver gets +0x08 = 1 and the native police
        constructor with its controller. The grid builder (VA 0x4C8DE2) would build a remote human
        with +0x08 as AI police, so a remote police driver keeps its network row and only gets the
        police car. Every PC derives the same rows from the shared roster.
        """
        race = read_words(handle, config + 0x94, 9)
        if race is None or race[:2] != (5, BE_THE_COP_RACE_KIND):
            return {"status": "skipped: expected LAN Be the Cop"}
        total, cops, humans, opponents = race[5:]
        if not 1 <= total <= LAN_MAX_HUMANS or cops or opponents:
            return {"status": "skipped: unexpected roster", "total": total, "cops": cops,
                    "opponents": opponents}
        rows = [read_words(handle, config + 0xF8 + slot * 0x54, 21) for slot in range(total)]
        if any(row is None or row[2] or not (row[0] or row[1]) for row in rows):
            return {"status": "skipped: expected only human drivers", "total": total}
        human_cops = len(quota_human_cops(rows))
        backups = human_cops + len(QUOTA_AI_POLICE)
        speeder_count = max(0, QUOTA_RACERS - (total - human_cops))
        room = NATIVE_LAN_VEHICLE_BUDGET - total - speeder_count - len(QUOTA_AI_POLICE) - backups
        reserves = QUOTA_RESERVES[:min(QUOTA_ROADBLOCK_CARS, max(0, room))]
        ai_police = len(QUOTA_AI_POLICE) + backups + len(reserves)
        added = ai_police + speeder_count
        for slot in range(total, total + added):
            row = read_words(handle, config + 0xF8 + slot * 0x54, 21)
            if row is None or row[:3] != (0, 0, 0):
                return {"status": "skipped: roster slot in use", "slot": slot}
        setting, = read_words(handle, config + QUOTA_CLASS_OPTION, 1) or (0,)
        police_cars, speeder_cars = _quota_cars(tuple(row[15] for row in rows), setting,
                                                human_cops + ai_police, speeder_count)
        drivers = []
        human_grids = set()
        cop_rows = quota_human_cops(rows)
        for slot, row in enumerate(rows):
            address = config + 0xF8 + slot * 0x54
            local = row[0] and not row[1]
            if slot in cop_rows:
                index = len([d for d in drivers if d["role"] == "police"])
                grid = QUOTA_HUMAN_POLICE_GRID[index]
                car = quota_police_version(row[15], police_cars[index], setting)
                if local:
                    _write_data(handle, address + 0x08, pack("<I", 1))
                _write_data(handle, address + 0x14, pack("<I", grid))
                _write_data(handle, address + 0x3C, pack("<2I", car, POLICE_LIVERY))
                drivers.append({"slot": slot, "role": "police", "local": bool(local), "car": row[15],
                                "police_car": car})
                human_grids.add(grid)
            else:
                if row[16] in (PLAYER_POLICE_SKIN, POLICE_LIVERY):
                    _write_data(handle, address + 0x40, pack("<I", 0))   # police places taken: race
                if row[15] == 7:
                    _write_data(handle, address + 0x3C, pack("<I", speeder_cars[0] if speeder_cars else 1))
                drivers.append({"slot": slot, "role": "speeder", "local": bool(local), "car": row[15]})
                human_grids.add(row[5])
        slot = total
        patrols = set()
        ai_cars = iter(police_cars[human_cops:])
        for grid_index in QUOTA_AI_POLICE:
            _write_data(handle, config + 0xF8 + slot * 0x54, _quota_row(grid_index, 0, next(ai_cars), police=True))
            patrols.add(slot)
            slot += 1
        police_slots = set(patrols)
        # The backup cars stand on grid places nobody uses until they are called.
        free_grids = [grid for grid in QUOTA_SPEEDER_GRIDS if grid not in human_grids]
        spare = [grid for grid in (*reversed(QUOTA_HUMAN_POLICE_GRID), *free_grids[speeder_count:],
                                   *QUOTA_RESERVES)
                 if grid not in human_grids and grid not in reserves]
        for grid_index in spare[:backups]:
            _write_data(handle, config + 0xF8 + slot * 0x54, _quota_row(grid_index, 0, next(ai_cars), police=True))
            police_slots.add(slot)
            slot += 1
        for grid_index in reserves:
            _write_data(handle, config + 0xF8 + slot * 0x54,
                        _quota_row(grid_index, 0, next(ai_cars), police=True, reserve=True))
            police_slots.add(slot)
            slot += 1
        speeders = []
        profiles = ((QUOTA_RACER_PROFILE,) * len(QUOTA_SPEEDER_PROFILES) if QUOTA_SPEEDERS_RACE
                    else QUOTA_SPEEDER_PROFILES)
        for grid_index, profile, car in zip(free_grids, profiles, speeder_cars):
            _write_data(handle, config + 0xF8 + slot * 0x54, _quota_row(grid_index, profile, car))
            speeders.append(config + 0xF8 + slot * 0x54)
            slot += 1
        # A LAN grid sends AI rows to the network branch at 0xC8E72, which builds nothing.
        # The native-bot probes redirect these rows to the native AI branch at 0xC8E57.
        self.bot_rows = tuple(speeders)
        # The LAN race registers the AI patrol but never starts it; the host starts it on the client tick.
        self.quota_patrol_slots = patrols
        self.quota_ai_police = frozenset(patrols)
        self.quota_racer_slots = (*range(total), *range(slot - len(speeders), slot))
        self.quota_race = True
        self.quota_police_slots = frozenset(d["slot"] for d in drivers if d["role"] == "police")
        self.quota_local_police = next((d["slot"] for d in drivers if d["role"] == "police" and d["local"]), None)
        self.quota_speeder_humans = frozenset(d["slot"] for d in drivers if d["role"] == "speeder")
        self.quota_all_police = frozenset((*self.quota_police_slots, *police_slots))
        self.quota_rest = {}
        self.quota_map_since, self.quota_map_at, self.quota_map_wrong, self.quota_map_loads = None, 0.0, None, 0
        self._racer_rules(handle, base, tuple(row[15] for row in rows))
        self.quota_local_racer = next((d["slot"] for d in drivers if d["role"] == "speeder" and d["local"]), None)
        self.copy_tyres = {}
        self.quota_damage = {}
        self.quota_contacts = set()
        self.quota_damage_at = None
        self.quota_damage_logged = 0
        self.quota_damage_done = set()
        self.quota_hurt = self.quota_hit = self.quota_safe_since = None
        self.quota_laps = {}
        # The host sends the AI patrol's pose and the others place their copy (physical patrols).
        self.police_rows = tuple(config + 0xF8 + s * 0x54 for s in sorted(police_slots))
        self.quota_speeder_slots = frozenset((*self.quota_speeder_humans,
                                              *((a - config - 0xF8) // 0x54 for a in speeders)))
        _write_data(handle, config + 0xA8, pack("<I", slot))
        _write_data(handle, config + 0xAC, pack("<I", len(police_slots)))
        _write_data(handle, config + 0xB4, pack("<I", len(speeders)))
        _write_data(handle, config + 0xE8, pack("<I", 1))
        support = self._set_quota_support(handle, base, config)
        suspects = self._relocate_suspects(handle, base)
        # Place of each cop's backup car in the patrol list: the two AI cops come first, then the cars.
        first, local_slot = len(QUOTA_AI_POLICE), next((d["slot"] for d in drivers if d["local"]), 0)
        patrol_cars = len(police_slots) - len(reserves)
        channel = cop_rows.index(local_slot) if local_slot in cop_rows else 0
        ai_backup = first + human_cops
        own = [first + channel if local_slot in cop_rows else 0xFF, ai_backup, ai_backup + 1]
        # Two PCs: whose game runs which police car (_start_sync), whatever lobby slot the host has.
        hosting = self._lan_hosting(handle, base)
        host_runs = [True, False] + [(slot == local_slot) == hosting for slot in cop_rows] + [True, False]
        host_runs += [True] * len(reserves)                     # until somebody calls: _share_roadblock
        self.quota_roadblock_slots = frozenset(sorted(police_slots)[len(police_slots) - len(reserves):])
        self.quota_host_units = frozenset(slot for slot, host in zip(sorted(police_slots), host_runs) if host)
        units = self._set_cop_units(handle, base, (patrol_cars, *own, max(1, len(cop_rows)), channel))
        self.quota_ai_calls = {}
        self.quota_ai_used = {}
        self.quota_backup_checks = []
        self.quota_helicopters = None
        self.quota_helicopter_held = {}
        self.quota_roadblock_held = {}
        self.quota_roadblock_yield = False
        self.ai_damage = {}
        self.ai_speed_shares = {}
        self.bust_rule_set = False
        self.flat_tyres = {}
        self.tyre_check_at = 0.0
        self.quota_config = config
        self.quota_grid_config = config
        self.quota_grid_pass = 0
        self.quota_grid_world = 0
        self._arm(handle, base, START_GRID_BUILD)
        if self.sync_settings and total > 1:
            # The host sends the speeders' poses; every PC holds the same rows in the same slots.
            # Alone in the lobby, the race runs without network sync.
            self.sync_config = config
            self.sync_cars = tuple(read_words(handle, config + 0xF8 + s * 0x54 + 0x3C, 1)[0]
                                   for s in range(total))
        return {"status": "police roster", "drivers": drivers, "support": support, "suspects": suspects,
                "spikes": self._set_spike_rule(handle, base, True), "cop_units": units, "backups": patrol_cars - first,
                "ai_police": len(QUOTA_AI_POLICE), "ai_reserves": len(reserves),
                "class": _quota_class(setting), "class_setting": setting,
                "ai_police_cars": police_cars[human_cops:], "speeder_cars": speeder_cars[:len(speeders)],
                "total": slot}

    def _quota_patrol_action(self, handle, base: int):
        """Start the Be the Cop AI patrol with the native patrol routine used for paired pursuits."""
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        world, config = (read_words(handle, state + 0x44, 2) if state else None) or (0, 0)
        network, = (read_words(handle, state + 0x68, 1) if state else None) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        if (not world or not config
                or read_words(handle, config + 0x94, 2) != (5, BE_THE_COP_RACE_KIND)):
            self.quota_patrol_slots = set()  # the race is over
            return None
        if phase & 0xFFFF != 5:
            return None  # wait until the race is running
        if self.quota_patrol_slots <= self.patrol_seed_points.keys():
            self.quota_patrol_slots = set()
            return None
        cars = read_words(handle, world + 0x14, 24) or (0,) * 24
        wrappers = self._police_wrappers(handle, base, cars)
        return self._plan_patrol_seed(handle, base, world, wrappers, monotonic(),
                                      patrol_slots=self.quota_patrol_slots,
                                      racer_slots=self.quota_racer_slots)

    @staticmethod
    def _local_lan_slot(handle, state: int) -> int | None:
        client, = read_words(handle, state + 0x70, 1) or (0,)
        identity, status = (read_words(handle, client + 0x178, 2) if client else None) or (0xFFFFFFFF, 0)
        slot = identity >> 16
        return slot if status & 0xFFFF == 9 and slot < LAN_MAX_HUMANS else None

    def _quota_busted_text(self, handle, base: int, slot: int, after: str) -> None:
        """A racer of this PC was arrested: the game's own "Busted!" (Hud_BustedOverlay) for a few seconds."""
        if after != "busted" or slot != self.quota_local_racer:
            return
        self.cop_hud_seen = False
        self.cop_notice_until = monotonic() + QUOTA_BUSTED_SECONDS
        self._arm(handle, base, COP_BUSTED_HUD)

    def _quota_log(self, payload: dict) -> None:
        with self.report.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload) + "\n")

    def _accept_quota_event(self, handle, base: int, state: int, event, now: float) -> None:
        """A bust or arrest announced by the host; the PC that caused it already holds the result."""
        _, kind, target = event[:3]
        self._display_sync_event(event, now)
        if (kind, target) in self.quota_applied:
            return
        self.quota_applied.add((kind, target))
        police, suspect = quota_slots(target)
        mine = suspect == self._local_lan_slot(handle, state)
        if kind == QUOTA_ARREST and mine:
            self.quota_arrest_pending = police, suspect
            return
        if suspect in self.quota_busted:                # known already, by the other kind of message
            return
        self.quota_busted.add(suspect)
        if kind == QUOTA_BUST:
            self.quota_bust_queue.append((police, suspect))
        if not mine:
            human = suspect in self.quota_speeder_humans
            self.quota_finish[suspect] = police, human, now + QUOTA_FINISH_SECONDS, False

    @staticmethod
    def _quota_lap_finishes(handle, base: int, lap: int) -> bool:
        """The LAN lap handler (VA 0x4FEBC0) finishes a car when its lap reaches config+0xE4,
        or at its first lap on a point-to-point track (track record +0x18 == 0)."""
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, = (read_words(handle, state + 0x48, 1) if state else None) or (0,)
        tracks, = (read_words(handle, state + 0x28, 1) if state else None) or (0,)
        index, = (read_words(handle, tracks + 8, 1) if tracks else None) or (0,)
        track, = (read_words(handle, tracks + 0xC + 4 * index, 1) if tracks and index < 64 else None) or (0,)
        circuit, = (read_words(handle, track + 0x18, 1) if track else None) or (1,)
        if not circuit & 0xFF:
            return True
        laps, = (read_words(handle, config + 0xE4, 1) if config else None) or (0,)
        return 0 < laps <= lap

    def _quota_still_racing(self, handle, base: int, state: int) -> tuple[int, ...]:
        """Speeders (AI or human) that have neither finished nor been busted."""
        racing = []
        for slot in sorted(self.quota_speeder_slots):
            if slot in self.quota_busted or slot in self.quota_finished:
                continue   # the Quota handler records the ticket, not a busted state
            _, record = self._race_record(handle, base, state, slot)
            if record and self._cop_slot_state(handle, record) == "racing":
                racing.append(slot)
        return tuple(racing)

    def _quota_show_action(self, handle, base: int):
        """Show every speeder at once: the Be the Cop race enables one car at a time.

        VA 0x4CC920 (controller, enabled) writes the body's display byte at +0x2D8. A speeder that
        is still hidden after the start is enabled, unless it has been busted.
        """
        now = monotonic()
        if now < self.quota_show_at or not self.quota_speeder_slots:
            return None
        self.quota_show_at = now + 0.25
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
        network, = (read_words(handle, state + 0x68, 1) if state else None) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        if not world or phase & 0xFFFF != 5:
            return None
        for slot in sorted(self.quota_speeder_slots - self.quota_busted):
            actor, body = self._human_actor(handle, world, slot)
            controller, = (read_words(handle, actor + ACTOR_CONTROLLER, 1) if actor else None) or (0,)
            linked = bool(controller) and read_words(handle, controller + 0x170, 1) == (actor,)
            shown, = (read_words(handle, body + 0x2D8, 1) if body else None) or (0,)
            status = (bool(actor), bool(body), linked, shown & 0xFF)
            if self.quota_shown.get(slot) != status:
                self.quota_shown[slot] = status
                self._quota_log({"probe": "lan_quota_speeder", "slot": slot, "actor": bool(actor),
                                 "body": bool(body), "controller_linked": linked, "shown": shown & 0xFF})
            if actor and body and linked and not shown & 0xFF and slot not in self.quota_enabled:
                self.quota_enabled.add(slot)
                return SET_ACTOR_ENABLED, controller, (1,), None, ("quota_show", slot, controller, body)
        return None

    def _spline_nodes(self, handle, base: int) -> list:
        spline, = read_words(handle, base + TRACK_SPLINE, 1) or (0,)
        data, = (read_words(handle, spline + 0x1C, 1) if spline else None) or (0,)
        words = read_words(handle, data + 0x14, 4) if data else None
        count, nodes = (words[0], words[3]) if words else (0, 0)
        if not nodes or not 2 <= count <= 20000:
            return []
        raw = C.create_string_buffer(12 * count)
        if not read_process(handle, nodes, raw, 12 * count, None):
            return []
        return [(x, y, -z) for x, y, z in struct_iter_unpack("<3f", raw.raw)]

    def _quota_police_starts(self, handle, base: int, world: int) -> dict:
        """Grid position and matrix of each human police driver, ahead of the leading racer.

        With no police driver the AI cops are planned as if one waited there: from the grid they would hold
        the racers before they have started.
        """
        self.quota_patrol_targets = {}
        self.quota_patrols_placed = set()
        self.quota_patrol_since = None
        self.quota_patrol_spawns = None
        self.quota_patrol_basis = self.quota_patrol_from = None
        nodes = self._spline_nodes(handle, base)
        rows = {}
        for slot in range(24):
            words = read_words(handle, self.quota_grid_config + 0xF8 + slot * 0x54, 6)
            if words:
                rows[slot] = words
        police = [rows[s][5] for s in sorted(self.quota_police_slots)
                  if s in rows and rows[s][0] and rows[s][5] < 24]   # every PC plans both drivers
        racers = [rows[s][5] for s in sorted(self.quota_speeder_slots) if s in rows and rows[s][5] < 24]
        if not nodes or not racers or not police and not self.quota_ai_police:
            return {}
        drivers = max(1, len(police))
        def grid_point(grid):
            words = read_words(handle, world + GRID_POSITION_OFFSET + grid * 12, 3)
            return unpack("<3f", pack("<3I", *words)) if words else None
        points = {grid: grid_point(grid) for grid in racers}
        if any(p is None for p in points.values()):
            return {}
        patrols = sorted(self.quota_ai_police)
        line = RacingLine(nodes)
        leads = [QUOTA_POLICE_LEAD + index * min(QUOTA_SECOND_DRIVER, line.length / 3) for index in range(drivers)]
        leads += [leads[index % drivers] + QUOTA_PATROL_LEAD + index // drivers * QUOTA_POLICE_GAP
                  for index in range(len(patrols))]
        plans = [plan_police_starts(line, points, 1, lead, 0) for lead in leads]
        if None in plans:
            return {}
        front, places = plans[0][0], [place for _, (place,) in plans]
        matrix = read_words(handle, world + GRID_MATRIX_OFFSET + front * 36, 9)
        if not matrix:
            return {}
        base_matrix = unpack("<9f", pack("<9I", *matrix))
        starts = {}
        _, metres = leading_racer(line, points)
        # Without ground data: start from above the road and drop onto it.
        lift = max(p[1] for p in points.values()) + QUOTA_POLICE_DROP
        for grid, lead, (position, turn) in zip(police, leads, places):
            x, _, z = position
            road = self._road_height_ahead(line, metres, points[front][1], lead)
            height = lift if road is None else road + QUOTA_CATCH_UP_CLEARANCE
            starts[grid] = (pack("<3f", x, height, z), pack("<9f", *turn_matrix(base_matrix, *turn)))
        self.quota_patrol_targets = {
            slot: (position[0], lift, position[2], *turn_matrix(base_matrix, *turn))
            for slot, (position, turn) in zip(patrols, places[drivers:])}
        if not police:
            (x, _, z), _ = places[0]
            road = self._road_height_ahead(line, metres, points[front][1], leads[0])
            self.quota_patrol_from = ((x, lift if road is None else road + QUOTA_CATCH_UP_CLEARANCE, z),
                                      road is not None)
        self.quota_patrol_basis = line, base_matrix, places[0][1][2]
        return starts

    def _road_height_ahead(self, line, metres: float, height: float, lead: float) -> float | None:
        """Height of the road `lead` metres beyond a car, followed from the car's own height.

        Where roads cross above each other the one nearest to the racing line's height is taken, or to the height
        just before where the line has none.
        """
        if not self.ground_parts:
            return None
        there = False
        steps = max(1, round(lead / QUOTA_ROAD_STEP))
        for step in range(1, steps + 1):
            place = metres + lead * step / steps
            (x, _, z), _ = line.at(place)
            known = line.height(place)
            height = height if known is None else known
            road = [y for _, data in self.ground_parts for y in ground_heights(data, x, z)]
            there = bool(road)
            if road:
                height = min(road, key=lambda y: abs(y - height))
        return height if there else None

    def _finish_metres(self, line) -> float | None:
        """Where the finish is on the line, from the track's own level.dat (level00 to level05)."""
        key = self.ground_folder, line.nodes
        if self.finish_seen[0] != key:
            found = None
            for path in sorted(self.ground_folder.glob("level0?/level.dat")) if self.ground_folder else ():
                try:
                    found = level_finish(path.read_bytes(), line.nodes)
                except OSError:
                    continue
                if found:
                    break
            metres, beside = line.position(found) if found else (None, 0.0)
            if beside > QUOTA_PATROL_BESIDE:          # Tropical Sunset backwards: 97 m after the line's end
                metres = None if line.closed else line.length
            self.finish_seen = key, metres
        return self.finish_seen[1]

    def _police_spawn_points(self, handle, base: int) -> list:
        """Single player's police spawn points on this track (the manager's pool, VA 0x703348+0x5C)."""
        header = read_words(handle, base + POLICE_MANAGER + 0x5C + 4, 3)
        if not header:
            return []
        _, count, entries = header
        points = []
        for index in range(count if 1 <= count <= 255 and entries else 0):
            record, = read_words(handle, entries + index * 0x28 + 0xC, 1) or (0,)
            words = read_words(handle, record, 7) if record else None
            if not words:
                continue
            x, y, z, qx, qy, qz, qw = unpack("<7f", pack("<7I", *words))
            if all(map(isfinite, (x, y, z, qx, qy, qz, qw))) and 0.9 <= qx*qx + qy*qy + qz*qz + qw*qw <= 1.1:
                points.append((x, y, z))
        return points

    def _pursuer_voice(self, handle, base: int, entry: int) -> int | None:
        """VA 0x5261F0: the radio channel of the entry's first pursuer, 0 or 1 for the players.

        Taken before the pursuit ends (its pursuers are cleared then). An AI cop has its own.
        """
        count, = read_words(handle, entry + 0x28, 1) or (0,)
        pursuer, = (read_words(handle, entry + 0x1C, 1) if count else None) or (0,)
        game, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        players, = (read_words(handle, game + 0x4C, 1) if game else None) or (0,)
        if not pursuer or not players:
            return None
        if read_words(handle, players + 0x148C4, 1) == (pursuer,):
            return self.cop_units.get("channel", 0)
        if read_words(handle, players + 0x148C8, 1) == (pursuer,):
            return 1
        return self._quota_ai_channel(handle, pursuer) if self.cop_units else None

    def _quota_patrol_spawns(self, handle, base: int, cop: tuple, count: int, others=()) -> list:
        """Poses at the first single-player spawn points ahead of the police driver on the racing line.

        others: places that are taken, of the other driver and his AI cop.
        """
        if not self.quota_patrol_basis or count <= 0:
            return []
        line, base_matrix, start_dir = self.quota_patrol_basis
        start, _ = line.position(cop)
        ahead = []
        for point in self._police_spawn_points(handle, base):
            if dist(point, cop) > QUOTA_PATROL_FAR:           # the game waits meanwhile: look at the near ones only
                continue
            metres, beside = line.position(point)
            if (beside <= QUOTA_PATROL_BESIDE and 0 < line.ahead(start, metres) <= line.length / 2
                    and dist(point, cop) >= QUOTA_PATROL_MIN_GAP):
                ahead.append((line.ahead(start, metres), point))
        chosen = []
        for _, point in sorted(ahead):
            if all(dist(point, other) >= QUOTA_PATROL_MIN_GAP for other in (*chosen, *others)):
                chosen.append(point)
            if len(chosen) == count:
                break
        poses = []
        for point in chosen:
            _, direction = line.at(line.position(point)[0])
            poses.append((point[0], point[1] + QUOTA_PATROL_CLEARANCE, point[2],
                          *turn_matrix(base_matrix, *line_turn(start_dir, direction))))
        return poses

    def _pursuit_of(self, handle, controller: int) -> int:
        """The pursuit a controller takes part in ([c + [[c+4]+0x10] + 0xC]), 0 when none."""
        bases, = (read_words(handle, controller + 4, 1) if controller else None) or (0,)
        offset, = (read_words(handle, bases + 0x10, 1) if bases else None) or (0,)
        if not offset or offset > 0x1000:
            return 0
        pursuit, = read_words(handle, controller + offset + 0xC, 1) or (0,)
        return pursuit

    def _controller_of(self, handle, world: int, slot: int):
        actor, body = self._human_actor(handle, world, slot)
        controller, = (read_words(handle, actor + ACTOR_CONTROLLER, 1) if actor else None) or (0,)
        if not controller or read_words(handle, controller + 0x170, 1) != (actor,):
            return 0, None
        return controller, self._body_point(handle, body)

    def _free_racers(self, handle, world: int):
        """(racers nobody chases as (slot, controller, point), number of racers chased)."""
        racers, chased = [], 0
        for slot in sorted(self.quota_speeder_slots - self.quota_busted - self.quota_finished):
            controller, point = self._controller_of(handle, world, slot)
            if not controller or point is None:
                continue
            if self._pursuit_of(handle, controller):
                chased += 1
            else:
                racers.append((slot, controller, point))
        return racers, chased

    def _quota_siren_action(self, handle, base: int, world: int):
        """Siren on without a pursuit: chase the nearest racer around the police driver."""
        if self.quota_local_police is None or not world:
            return None
        now = monotonic()
        if now < self.quota_siren_at:
            return None
        self.quota_siren_at = now + 0.5
        actor, _ = self._human_actor(handle, world, self.quota_local_police)
        siren = (read_words(handle, actor + COP_SIREN_FLAG, 1) or (0,))[0] & 0xFF if actor else 0
        controller, point = self._controller_of(handle, world, self.quota_local_police)
        if not siren or not controller or point is None or self._pursuit_of(handle, controller):
            return None
        table, = read_words(handle, controller, 1) or (0,)
        request, = (read_words(handle, table + 0xE4, 1) if table else None) or (0,)
        if request != base + DRIVER_REQUEST_PURSUIT:
            return None
        racers, _ = self._free_racers(handle, world)
        if not racers:
            return None
        distance, racer_slot, racer = min(
            (sum((a - b) ** 2 for a, b in zip(point, p)) ** 0.5, s, c) for s, c, p in racers)
        if distance > QUOTA_SIREN_REACH:
            return None
        _write_data(handle, base + PURSUIT_LOCKS, b"\x00\x00")   # the AI patrol's pursuit must not block
        return (DRIVER_REQUEST_PURSUIT, controller, (racer, 0), None,
                ("quota_ai_pursuit", self.quota_local_police, controller, (racer_slot, round(distance, 1))))

    def _quota_patrol_place_action(self, handle, base: int, world: int):
        """Put each AI patrol QUOTA_PATROL_LEAD ahead of the police drivers, once, as the race runs."""
        pending = [slot for slot in sorted(self.quota_patrol_targets)
                   if slot not in self.quota_patrols_placed and self._owns_unit(slot)]
        if not pending:
            return None
        now = monotonic()
        if self.quota_patrol_since is None:
            self.quota_patrol_since = now
        # Road height: the spline has none, so a patrol would drop from above the racers. A police
        # driver who has landed (vertical speed under 1 m/s) is 50 m away on the same road.
        cops, landed = [], []
        for police in sorted(self.quota_police_slots):
            _, body = self._human_actor(handle, world, police)
            motion = self._body_motion(handle, body)
            cops.append(motion[0] if motion else None)
            landed.append(motion is not None and abs(motion[1][1]) < 1.0)
        if not cops and self.quota_patrol_from:
            cops, landed = [self.quota_patrol_from[0]], [self.quota_patrol_from[1]]
        if not all(landed) and now - self.quota_patrol_since < QUOTA_PATROL_WAIT / 2:
            return None                                   # a police driver is still dropping
        patrols = sorted(self.quota_patrol_targets)
        if self.quota_patrol_spawns is None:
            self.quota_patrol_spawns, taken = {}, [cop for cop in cops if cop]
            for index, slot in enumerate(patrols):
                cop = cops[index % len(cops)] if cops else None      # each driver has one ahead of him
                poses = self._quota_patrol_spawns(handle, base, cop, 1, taken) if cop else []
                if poses:
                    self.quota_patrol_spawns[slot] = poses[0]
                    taken.append(poses[0][:3])
            self._quota_log({"probe": "lan_quota_patrol_spawns",
                             "points": {str(k): [round(v, 1) for v in pose[:3]]
                                        for k, pose in self.quota_patrol_spawns.items()}})
        for slot in pending:
            controller, point = self._controller_of(handle, world, slot)
            if not controller or point is None:
                continue
            if read_words(handle, controller, 1) != (base + POLICE_CAR_VTABLE,):
                continue
            self.quota_patrols_placed.add(slot)
            self.patrol_seed_points[slot] = None          # the moving-patrol seed leaves it there
            pose = self.quota_patrol_spawns.get(slot)
            if pose is None:
                pose = self.quota_patrol_targets[slot]
                cop = patrols.index(slot) % len(cops) if cops else None
                if cop is not None and landed[cop]:
                    pose = (pose[0], cops[cop][1] + QUOTA_PATROL_CLEARANCE, *pose[2:])
            return (PLACE_ROADBLOCK_CAR, controller, (1,), pose,
                    ("quota_patrol_start", slot, controller, tuple(round(v, 1) for v in pose[:3])))
        if now - self.quota_patrol_since >= QUOTA_PATROL_WAIT:
            self.quota_patrols_placed.update(pending)     # never there: let the hunt go on
        return None

    def _quota_hunt_action(self, handle, base: int, world: int):
        """An idle AI patrol asks for a pursuit on the nearest racer nobody chases."""
        if not self.quota_ai_police or not world:
            return None
        now = monotonic()
        if now < self.quota_hunt_at:
            return None
        self.quota_hunt_at = now + QUOTA_AI_HUNT_SECONDS
        if any(slot not in self.quota_patrols_placed and self._owns_unit(slot) for slot in self.quota_patrol_targets):
            return None
        racers, chased = self._free_racers(handle, world)
        moved = self.suspect_entries is not None and len(self.suspect_entries) >= QUOTA_MAX_PURSUITS
        if chased >= (QUOTA_MAX_PURSUITS if moved else QUOTA_STOCK_AI_PURSUITS) or not racers:
            return None
        for slot in sorted(self.quota_ai_police):
            if not self._owns_unit(slot) or now < self.quota_rest.get(slot, now):
                continue
            controller, point = self._controller_of(handle, world, slot)
            if not controller or point is None or self._pursuit_of(handle, controller):
                continue
            table, = read_words(handle, controller, 1) or (0,)
            request, = (read_words(handle, table + 0xE4, 1) if table else None) or (0,)
            if request != base + AI_REQUEST_PURSUIT:
                continue
            distance, racer_slot, racer = min(
                (sum((a - b) ** 2 for a, b in zip(point, p)) ** 0.5, s, c) for s, c, p in racers)
            if distance <= QUOTA_AI_SIGHT:
                if moved:
                    # StartPursuit (VA 0x4AAC10) refuses a second racer pursuit while these are set.
                    _write_data(handle, base + PURSUIT_LOCKS, b"\x00\x00")
                return (AI_REQUEST_PURSUIT, controller, (racer, 0), None,
                        ("quota_ai_pursuit", slot, controller, (racer_slot, round(distance, 1))))
        return None

    def _quota_support_used(self, handle, base: int):
        """Backup, helicopter and roadblock calls (SUPPORT_KINDS) the local police driver made.

        The race allows config+0x8DC+4*type of each (VA 0x5356A0) and counts each driver's calls
        on the race record, +0x37C+4*type (VA 0x503630 adds one, VA 0x503680 takes a failed one back).
        """
        if self.quota_local_police is None:
            return None
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        _, record = self._race_record(handle, base, state, self.quota_local_police) if state else (0, 0)
        words = read_words(handle, record + SUPPORT_USED, 10) if record else None
        return tuple(min(words[kind], 255) if words[kind] < 0x80000000 else 0 for kind in SUPPORT_TYPES) if words else None

    def _quota_share_support(self, handle, base: int, used) -> tuple:
        """What is left of the support that all cops share, drivers and AI cops of every PC.

        The game's own check and the icons take the driver's calls from what the race allows him, so he is
        allowed what is left for everybody and his own calls.
        """
        used = used or (0, 0, 0)
        ai = [sum(count for (_, called), count in self.quota_ai_used.items() if called == kind)
              for kind in SUPPORT_KINDS]
        others = self.sync.calls() if self.sync is not None else (0, 0, 0)
        if self.sync is not None:
            self.sync.own_calls = tuple(min(255, a + b) for a, b in zip(used, ai))
        left = tuple(max(0, QUOTA_SUPPORT[kind][1] - sum(calls))
                     for kind, *calls in zip(SUPPORT_KINDS, used, ai, others))
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, = (read_words(handle, state + 0x48, 1) if state else None) or (0,)
        if config and self.quota_local_police is not None:
            for kind, own, free in zip(SUPPORT_TYPES, used, left):
                address = config + RACE_SUPPORT_COUNTS + 4 * kind
                if read_words(handle, address, 1) not in (None, (own + free,)):
                    _write_data(handle, address, pack("<I", own + free))
        return left

    @staticmethod
    def _lan_hosting(handle, base: int) -> bool:
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        server, = (read_words(handle, state + 0x6C, 1) if state else None) or (0,)
        return bool(((read_words(handle, server + 0x2C, 1) if server else None) or (0,))[0])

    def _owns_unit(self, slot: int) -> bool:
        """Whether this PC runs an AI police car: all of them alone, every other one with two PCs."""
        if self.sync is None:
            return True
        return slot in self.local_patrol_slots if self.paired_pursuit else self.sync.hosting

    def _foreign_cop(self, slot: int) -> bool:
        """Whether another PC runs this police car, as its driver's or as an AI cop, backup or roadblock car."""
        if self.sync is None or slot not in self.quota_all_police or slot == self.quota_local_police:
            return False
        return slot in self.quota_police_slots or not self._owns_unit(slot)

    def _cop_elsewhere_near(self, handle, world: int, point) -> bool:
        """A police car of another PC within QUOTA_LOSE_DISTANCE: its pursuit is not seen in this game."""
        if self.sync is None or point is None:
            return False
        for cop in self.quota_police_slots | self.quota_ai_police:
            if cop == self.quota_local_police or cop not in self.quota_police_slots and self._owns_unit(cop):
                continue
            _, place = self._controller_of(handle, world, cop)
            if place and sum((a - b) ** 2 for a, b in zip(place, point)) <= QUOTA_LOSE_DISTANCE ** 2:
                return True
        return False

    def _quota_other_units(self, handle, base: int, world: int) -> None:
        """Tell the patched code which units and police drivers belong to other PCs; same radio numbers on both."""
        if self.sync is None or not world or not self.cop_units_page or not self.cop_units:
            return
        drivers = [self._controller_of(handle, world, slot)[0]
                   for slot in sorted(self.quota_police_slots - {self.quota_local_police})]
        units = sorted(self.foreign_patrols)[:OTHER_UNITS_MOST] if self.paired_pursuit else []
        wanted = tuple(units + [0] * (OTHER_UNITS_MOST - len(units)) + drivers[:2] + [0] * (2 - len(drivers[:2])))
        if wanted == self.other_units:
            return
        if self.other_units is None:
            numbers = read_words(handle, base + UNIT_NUMBERS, 4)
            if numbers and len(set(numbers)) == 4:
                numbers = sorted(numbers)
                _lan_lineup_random(tuple(self.sync_cars), b"unit numbers").shuffle(numbers)
                _write_data(handle, base + UNIT_NUMBERS, pack("<4I", *numbers))
        self.other_units = wanted
        _write_data(handle, self.cop_units_page + OTHER_UNITS, pack(f"<{len(wanted)}I", *wanted))
        self._quota_log({"probe": "lan_quota_other_units", "units": sum(map(bool, units)),
                         "drivers": sum(map(bool, drivers)), "channel": self.cop_units["channel"],
                         "own": sorted(slot for slot in self.quota_ai_police if self._owns_unit(slot))})

    def _quota_closed_cases(self, handle, world: int) -> None:
        """Tell the patched code who is out, so nobody starts a pursuit of him again."""
        if not world or not self.cop_units_page or not self.cop_units:
            return
        out = sorted(self.quota_speeder_slots & (self.quota_busted | self.quota_finished))
        cases = [case for case in (self._controller_of(handle, world, slot)[0] for slot in out) if case]
        wanted = tuple(cases[:CLOSED_CASES_MOST]) + (0,) * (CLOSED_CASES_MOST - len(cases))
        if wanted != self.closed_cases:
            self.closed_cases = wanted
            _write_data(handle, self.cop_units_page + CLOSED_CASES, pack(f"<{len(wanted)}I", *wanted))

    def _install_code(self, handle, base: int, original: dict, make) -> int:
        """Put make(cave, base, data) into the game; data is the start of the new page. 0 if it does not fit."""
        for rva, stock in original.items():
            code = C.create_string_buffer(len(stock))
            if not read_process(handle, base + rva, code, len(stock), None) or code.raw != stock:
                self._quota_log({"probe": "lan_quota_code", "status": "code differs", "rva": hex(rva)})
                return 0
        page = virtual_alloc(handle, None, 0x1000, 0x3000, 0x40)
        if not page:
            return 0
        code, jumps = make(page + 0x100, base, page)
        _write_data(handle, page + 0x100, code)
        flush_instruction_cache(handle, page + 0x100, len(code))
        for rva, patch in jumps.items():
            _write_data(handle, base + rva, patch)
            flush_instruction_cache(handle, base + rva, len(patch))
        return page

    def _quota_sirens(self, handle, base: int, world: int, now: float) -> None:
        """Send the sirens of this PC's police cars, set the others', and tell the map whose cars those are."""
        if not world or now - self.sirens_at < SIREN_SECONDS and self.radar_listed is not None:
            return
        self.sirens_at = now
        if self.radar_page == 0:
            self.radar_page = self._install_code(handle, base, RADAR_CODE, radar_code) or None
        if self.siren_page == 0 and not self.cop_controls:
            self.siren_page = self._install_code(handle, base, SIREN_CODE, siren_code) or None
        remote = self.sync.sirens(now) if self.sync is not None else 0
        own, foreign = 0, []
        for slot in sorted(self.quota_all_police):
            actor, _ = self._human_actor(handle, world, slot)
            flags = read_words(handle, actor + COP_SIREN_FLAG, 1) if actor else None
            if flags is None:
                continue
            on = bool(flags[0] & 0xFF)
            if not self._foreign_cop(slot):
                own |= on << slot
                continue
            foreign.append(actor)
            wanted = bool(remote >> slot & 1)
            if on != wanted:
                _write_data(handle, actor + COP_SIREN_FLAG, bytes((wanted,)))
        if self.sync is not None:
            self.sync.own_sirens = own
        if (own, remote) != self.sirens_logged:
            self.sirens_logged = own, remote
            self._quota_log({"probe": "lan_quota_sirens", "own": [s for s in range(24) if own >> s & 1],
                             "others": [s for s in range(24) if remote >> s & 1]})
        self._list_radar(handle, foreign)
        self._quota_copy_tyres(handle, base, world, now)

    def _quota_copy_tyres(self, handle, base: int, world: int, now: float) -> None:
        """Send the flat tyres of the racers this PC runs; the copies of the others get what their PC says."""
        if self.sync is None:
            return
        remote, own = self.sync.tyres(now), 0
        for slot in sorted(self.quota_speeder_slots):
            mine = slot == self.quota_local_racer if slot in self.quota_speeder_humans else self.sync.hosting
            if not mine and remote is None or slot >= 16:
                continue
            actor, body = self._human_actor(handle, world, slot)
            state = read_words(handle, actor + FLAT_TYRES, 2) if actor and body else None
            if state is None:
                continue
            flat = state[0] & 0x0F
            if mine:
                own |= flat << 4 * slot
                continue
            wanted = remote >> 4 * slot & 0x0F
            if wanted & ~flat:
                stamp = state[1] if flat else (read_words(handle, base + RACE_CLOCK, 1) or (0,))[0]
                _write_data(handle, actor + FLAT_TYRES, pack("<2I", state[0] | wanted, stamp))
                self._queue_tire_sound(handle, actor, body, now, wanted & ~flat)
                self._quota_log({"probe": "lan_quota_tyres", "slot": slot, "status": "flat on the other PC",
                                 "tyres": wanted})
            if wanted or not flat:
                self.copy_tyres.pop(slot, None)
            elif now - self.copy_tyres.setdefault(slot, now) >= COPY_TYRE_SECONDS:
                _write_data(handle, actor + FLAT_TYRES, pack("<2I", state[0] & ~0xFF, 0xFFFFFFFF))
                del self.copy_tyres[slot]
                self._quota_log({"probe": "lan_quota_tyres", "slot": slot, "status": "repaired on the other PC"})
        self.sync.own_tyres = own

    def _list_radar(self, handle, actors, on: bool = True) -> None:
        wanted = on, tuple(actors)[:RADAR_CARS]
        if self.radar_page and wanted != self.radar_listed:
            _write_data(handle, self.radar_page + 4, bytes(4))            # off while it changes
            _write_data(handle, self.radar_page + 8, pack(f"<{len(wanted[1])}I", *wanted[1]))
            _write_data(handle, self.radar_page + 4, pack("<I", len(wanted[1])))
            _write_data(handle, self.radar_page, pack("<I", on))
        self.radar_listed = wanted

    def _racer_rules(self, handle, base: int, cars) -> None:
        """The same paint of AI racers on every PC, spikes for them too, full roadblocks. cars: None: all off."""
        if cars is not None and self.racer_spikes_page == 0:
            self.racer_spikes_page = self._install_code(handle, base, RACER_SPIKES_CODE, racer_spikes_code) or None
            self.racer_paint_page = self._install_code(handle, base, RACER_PAINT_CODE, racer_paint_code) or None
            self.roadblock_call_page = self._install_code(
                handle, base, ROADBLOCK_CALL_CODE, roadblock_call_code) or None
        if self.racer_paint_page:
            if cars is not None:
                rng = _lan_lineup_random(cars, b"racer paint")
                _write_data(handle, self.racer_paint_page + 4, pack("<16I", *(rng.randrange(1 << 30) for _ in range(16))))
            _write_data(handle, self.racer_paint_page, pack("<I", cars is not None))
        for page in (self.racer_spikes_page, self.roadblock_call_page):
            if page:
                _write_data(handle, page, pack("<I", cars is not None))
        # Also without a sync: the scene hides every computer car, and its end crashed the game (VA 0x4FE521).
        # The 5 seconds of "busted" of a lone player hid him from quota_eliminate and then put him back in the race.
        for rule in (ARREST_SCENE, ALONE_BUSTED_ON, ALONE_BUSTED_OFF):
            self._patch(handle, base, rule, cars is not None)

    def _bust_with_a_cop(self, handle, address: int, args):
        """A pursuit that ends in an arrest after its last cop has left names police slot -1 (VA 0x4AC7B1), and
        the bust routine reads that car's roster row (VA 0x4FE521): crash. Name a police car of this PC."""
        if not self.quota_race or args is None or args[0] < 24:
            return args
        cop = min((slot for slot in self.quota_all_police if not self._foreign_cop(slot)),
                  default=min(self.quota_all_police, default=0))
        _write_data(handle, address, pack("<I", cop))
        self._quota_log({"probe": "lan_quota_bust_without_cop", "police_slot": cop, "suspect_slot": args[1]})
        return cop, *args[1:]

    def _quota_map_action(self, handle, state: int, world: int, now: float):
        """Keep the map around this PC's own car: the game draws one compartment and its two neighbours, and moves
        them only to a neighbour. A car put farther on, at the start or later, stays without a map (VA 0x43A1A5).

        At the start it must be the car's own compartment, later one of the three; both are looked at twice, as the
        game's own move takes a moment. A car that is out is left alone: the camera is on somebody else's then.
        """
        if not world or not self.ground_parts or now < self.quota_map_at:
            return None
        slot = self._local_lan_slot(handle, state)
        point = self._body_point(handle, self._human_actor(handle, world, slot)[1]) if slot is not None else None
        if point is None or slot in self.quota_busted | self.quota_finished:
            return None
        first, self.quota_map_at = self.quota_map_since is None, now + QUOTA_MAP_CHECK
        if first:
            self.quota_map_since = now
        road = [(abs(y - point[1]), index) for index, data in self.ground_parts
                for y in ground_heights(data, point[0], point[2])]
        count, = read_words(handle, self.ground_track + 4, 1) or (0,)
        loaded, = read_words(handle, self.ground_track + TRACK_SECTOR, 1) or (0,)
        if not road or not count:
            return None
        height, sector = min(road)
        here = {index for other, index in road if other < height + 1.0}      # at a seam both have the road
        away = min(min((index - loaded) % count, (loaded - index) % count) for index in here)
        starting = now - self.quota_map_since < QUOTA_MAP_START and not self.quota_map_loads
        wrong = away > (0 if starting else 1)
        if first:
            self._quota_log({"probe": "lan_quota_start_map", "loaded": loaded, "start": sector, "slot": slot,
                             "position": [round(x, 1) for x in point]})
        seen, self.quota_map_wrong = self.quota_map_wrong, sector if wrong else None
        if not wrong or not (first or seen == sector) or self.quota_map_loads >= QUOTA_MAP_LOADS:
            return None
        self.quota_map_loads += 1
        self.quota_map_wrong, self.quota_map_at = None, now + QUOTA_MAP_PAUSE
        self._quota_log({"probe": "lan_quota_map_load", "loaded": loaded, "car": sector,
                         "seconds": round(now - self.quota_map_since, 1)})
        _write_data(handle, self.ground_track + 8, b"\x00")   # 1 would skip the load (VA 0x43912B)
        return TRACK_MOVE_PLAYER, self.ground_track, (0, sector), None, None

    def _show_cuffo(self, handle, actor: int, stars: int, damage: int | None = None) -> None:
        """The arrest bar of this racer (0: none); damage in % shows that instead of the game's own meter."""
        shown = actor, stars, damage
        if not self.cuffo_page or shown == self.cuffo_shown:
            return
        _write_data(handle, self.cuffo_page, bytes(4))          # off while it changes
        if actor:
            _write_data(handle, self.cuffo_page + 0x10,
                        pack("<9I", stars, 0, 0, 0, CUFFO_FULL, damage or 0, 0, 0, 0))
            _write_data(handle, self.cuffo_page + 4, pack("<2I", stars, damage is not None))
            _write_data(handle, self.cuffo_page, pack("<I", actor))
        self.cuffo_shown = shown

    def _list_helicopters(self, handle, helicopters) -> None:
        """The helicopters flown by other PCs (HELICOPTER_CODE)."""
        wanted = tuple(sorted(helicopters))[:2]
        if self.helicopter_page and wanted != self.helicopters_listed:
            _write_data(handle, self.helicopter_page, pack("<2I", *(wanted + (0, 0))[:2]))
            self.helicopters_listed = wanted

    def _quota_own_chases(self, handle, base: int) -> dict:
        """Human racers chased by this PC's cops, the driver or an AI cop: {slot: stars}."""
        chased = {}
        foreign = set(self.other_units or ()) - {0}
        for entry in self._suspect_entries(base):
            words = read_words(handle, entry, SUSPECT_ENTRY // 4)
            if not words or words[SUSPECT_STATE // 4] not in (1, 2, 3) or not words[0x28 // 4]:
                continue
            leader, suspect = words[0x1C // 4], words[0x2C // 4]
            actor, = (read_words(handle, suspect + 0x170, 1) if suspect else None) or (0,)
            _, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
            if slot not in self.quota_speeder_humans or leader in foreign:
                continue
            calls = next((calls for calls in self.quota_ai_calls.values() if calls["chase"][0] == entry), None)
            if calls is None:
                stars = self.quota_stars if self.quota_cuffo_actor == actor else 0
            else:
                stars = sum(count for kind, count in zip(SUPPORT_KINDS, SUPPORT_STARS)
                            if kind in calls["done"])
            chased[slot] = max(stars, chased.get(slot, 0))
        return chased

    def _quota_bar(self, handle, base: int, state: int, world: int, chased: int, stars: int, now: float) -> None:
        """The arrest bar: for a police driver the racer he chases, for a chased human racer himself."""
        if self.cuffo_page == 0:
            self.cuffo_page = self._install_code(handle, base, CUFFO_CODE, cuffo_code) or None
        if self.cuffo_page is None:                     # not the code this mod knows
            return
        if not self.quota_speeder_humans:
            self._show_cuffo(handle, chased, stars)
            return
        local = self._local_lan_slot(handle, state)
        racer = local in self.quota_speeder_humans
        mine = min(100, int(sum(self.quota_damage.values()))) if racer else 0
        if now >= self.chases_at:
            self.chases_at = now + 0.1
            self.quota_chases = self._quota_own_chases(handle, base)
            if self.sync is not None:
                self.sync.own_chases = {slot: (count, 0) for slot, count in self.quota_chases.items()}
                if racer:
                    self.sync.own_chases[local] = self.quota_chases.get(local, NOT_CHASED), mine
        others = self.sync.chases(now) if self.sync is not None else {}
        if racer:
            known = [value for value in (self.quota_chases.get(local), others.get(local, (NOT_CHASED,))[0])
                     if value not in (None, NOT_CHASED)]
            racing = local not in self.quota_busted | self.quota_finished and mine < 100
            actor = self._human_actor(handle, world, local)[0] if known and racing else 0
            level = max(known) if actor else None
            if level != self.quota_own_stars:
                self.quota_own_stars = level
                self._quota_log({"probe": "lan_quota_chased", "slot": local, "stars": level, "damage": mine})
            self._show_cuffo(handle, actor, level or 0, mine)
            return
        human = next((slot for slot in sorted(self.quota_speeder_humans)
                      if chased and self._human_actor(handle, world, slot)[0] == chased), None)
        self._show_cuffo(handle, chased, stars, None if human is None else others.get(human, (0, 0))[1])

    def _set_cop_units(self, handle, base: int, data: tuple) -> str:
        """Give each cop its own backup car and radio number (cop_units_code)."""
        if not self.cop_units_page:
            for rva, original in COP_UNITS_CODE.items():
                code = C.create_string_buffer(len(original))
                if not read_process(handle, base + rva, code, len(original), None) or code.raw != original:
                    return "code differs"
            page = virtual_alloc(handle, None, 0x1000, 0x3000, 0x40)
            if not page:
                return "no memory"
            code, jumps = cop_units_code(page + 0x100, base, page)
            _write_data(handle, page + 0x100, code)
            flush_instruction_cache(handle, page + 0x100, len(code))
            for rva, patch in jumps.items():
                _write_data(handle, base + rva, patch)
                flush_instruction_cache(handle, base + rva, len(patch))
            self.cop_units_page = page
        _write_data(handle, self.cop_units_page, pack("<6I", *data).ljust(COP_UNITS_DATA, b"\0"))
        self.cop_units = {"patrol_cars": data[0], "backup": data[1:4], "drivers": data[4], "channel": data[5]}
        self.other_units = self.closed_cases = None
        return "set"

    def _quota_ai_channel(self, handle, controller: int) -> int:
        """The radio channel (unit number) of an AI cop, as the patched VA 0x5261F0 gives it."""
        index, = read_words(handle, controller + COP_PATROL_INDEX, 1) or (COP_CHANNELS,)
        return min(self.cop_units.get("drivers", 1) + index, COP_CHANNELS - 1)

    @staticmethod
    def _quota_helicopters(handle, base: int) -> list:
        pool = read_words(handle, base + HELICOPTER_POOL, 3) or (0, 0, 0)
        return [heli for heli in pool[:min(pool[2], 2)] if heli]

    def _quota_helicopter_action(self, handle, base: int):
        """Send a helicopter off after QUOTA_HELICOPTER_SECONDS, so another cop can call it."""
        helis = self._quota_helicopters(handle, base)
        if self.quota_helicopters != len(helis):
            self.quota_helicopters = len(helis)
            self._quota_log({"probe": "lan_quota_helicopters", "count": len(helis)})
        now, held = monotonic(), {}
        for entry in self._suspect_entries(base):
            words = read_words(handle, entry, SUSPECT_ENTRY // 4)
            if not words or words[SUSPECT_STATE // 4] not in (1, 2) or words[0x30 // 4] not in helis:
                continue
            key = entry, words[0x40 // 4], words[0x30 // 4]        # entry, pursuit number, helicopter
            held[key] = self.quota_helicopter_held.get(key, now)
            if key not in self.quota_helicopter_held:
                self._quota_log({"probe": "lan_quota_helicopter", "status": "taken",
                                 "voice": self._pursuer_voice(handle, base, entry)})
        for key, since in self.quota_helicopter_held.items():
            if key not in held:
                self._quota_log({"probe": "lan_quota_helicopter", "status": "left",
                                 "seconds": round(now - since, 1)})
        self.quota_helicopter_held = held
        for key, since in held.items():
            if now - since >= QUOTA_HELICOPTER_SECONDS:
                return PURSUIT_HELICOPTER_LEAVE, key[0], (), None, ("quota_helicopter_leave", 0, key[0], None)
        return None

    def _share_roadblock(self, handle, wrappers, now: float) -> None:
        """Two PCs: the roadblock cars belong to the PC whose roadblock is out, and to either while there is none.

        Both can call in the same moment, before one sees the other's cars: the host's roadblock stays and
        the other PC takes its own away.
        """
        cars = self.quota_roadblock_slots
        if not self.quota_race or not cars:
            return
        units = [wrappers[slot] for slot in cars if slot in wrappers]
        out = any(read_words(handle, unit + 0x23C, 1) not in (None, (0,)) for unit in units)
        buffer = self.sync.guest_pursuit_buffer if self.sync.hosting else self.sync.pose_buffer
        fresh = buffer.samples and buffer.last_arrival is not None and now - buffer.last_arrival <= 1.0
        other = any(slot in self.remote_patrols for slot in cars) or bool(fresh) and any(
            row[0] in cars and row[1] in (POLICE, ROADBLOCK_POLICE) for row in buffer.samples[-1][1])
        mine = not other or out and self.sync.hosting
        self.quota_roadblock_yield = out and not mine
        if mine != (cars <= self.local_patrol_slots):
            self.local_patrol_slots = self.local_patrol_slots - cars | (cars if mine else set())
            self._quota_log({"probe": "lan_quota_roadblock_cars", "owner": "here" if mine else "other PC",
                             "both_called": out and other})

    def _driver_calls_roadblock(self, handle, world: int) -> bool:
        """The driver of this PC has called a roadblock that the game builds in a moment."""
        if self.quota_local_police is None:
            return False
        controller, _ = self._controller_of(handle, world, self.quota_local_police)
        return bool(controller and (read_words(handle, controller + ROADBLOCK_PENDING, 1) or (0,))[0])

    def _racer_near_roadblock(self, handle, world: int) -> bool:
        points = [self._controller_of(handle, world, slot)[1] for slot in self.quota_roadblock_slots]
        points = [point for point in points if point]
        for slot in self.quota_speeder_slots - self.quota_busted - self.quota_finished:
            _, place = self._controller_of(handle, world, slot)
            if place and any(dist(place, point) <= QUOTA_ROADBLOCK_NEAR for point in points):
                return True
        return False

    def _quota_roadblock_action(self, handle, base: int, world: int):
        """Take a roadblock away after QUOTA_ROADBLOCK_SECONDS, so another cop can call one."""
        table, count = self._roadblock_table(handle, base)
        now, held = monotonic(), {}
        for entry in self._suspect_entries(base):
            words = read_words(handle, entry, SUSPECT_ENTRY // 4)
            if not words or words[SUSPECT_STATE // 4] not in (1, 2, 3) or words[0x60 // 4] >= count:
                continue
            key = entry, words[0x40 // 4], words[0x60 // 4]        # entry, pursuit number, roadblock
            held[key] = self.quota_roadblock_held.get(key, now)
            if key not in self.quota_roadblock_held:
                block = read_words(handle, table + key[2] * 0x40 + 0x20, 4) or (0,) * 4
                self._quota_log({"probe": "lan_quota_roadblock", "status": "taken", "cars": block[0],
                                 "strip": bool(block[3]), "voice": self._pursuer_voice(handle, base, entry)})
        for key, since in self.quota_roadblock_held.items():
            if key not in held:
                self._quota_log({"probe": "lan_quota_roadblock", "status": "left",
                                 "seconds": round(now - since, 1)})
        self.quota_roadblock_held = held
        for key, since in held.items():
            if (self.quota_roadblock_yield or now - since >= QUOTA_ROADBLOCK_MOST
                    or now - since >= QUOTA_ROADBLOCK_SECONDS and not self._racer_near_roadblock(handle, world)):
                return (ROADBLOCK_REMOVE, table + key[2] * 0x40, (), None,
                        ("quota_roadblock_leave", 0, key[0], None))
        if self.quota_roadblock_yield:
            self._free_roadblock_cars(handle, world)
        return None

    def _free_roadblock_cars(self, handle, world: int) -> None:
        """These cars stand in the other PC's roadblock now: idle here, and placed as its copies."""
        for slot in self.quota_roadblock_slots:
            unit, _ = self._controller_of(handle, world, slot)
            if unit and read_words(handle, unit + 0x23C, 1) not in (None, (0,)):
                _write_data(handle, unit + 0x23C, bytes(4))
                _write_data(handle, unit + 0x174, pack("<2i", -1, -1))      # no leaving (VA 0x4A9680)

    def _quota_ai_call_action(self, handle, base: int, world: int):
        """An AI cop that leads a pursuit calls its own backup, a roadblock and the helicopter.

        Its backup car is its own. The roadblock and the helicopter go to whoever calls first.
        """
        if not world or not self.cop_units:
            return None
        now = monotonic()
        manager = base + POLICE_MANAGER_OBJECT
        self._quota_backup_report(handle, base, world, now)
        free = any(not (read_words(handle, heli + 0x15C, 1) or (1,))[0] & 0xFF
                   for heli in self._quota_helicopters(handle, base))
        for index, slot in enumerate(sorted(self.quota_ai_police)):
            if not self._owns_unit(slot):
                continue
            controller, _ = self._controller_of(handle, world, slot)
            entry = self._pursuit_of(handle, controller) if controller else 0
            words = read_words(handle, entry, SUSPECT_ENTRY // 4) if entry else None
            if (not words or words[SUSPECT_STATE // 4] != 2 or not words[0x28 // 4]
                    or words[0x1C // 4] != controller):
                self.quota_ai_calls.pop(slot, None)
                continue
            chase = (entry, words[0x2C // 4], words[0x40 // 4])     # entry, suspect, pursuit number
            calls = self.quota_ai_calls.get(slot)
            if calls is None or calls["chase"] != chase:
                calls = self.quota_ai_calls[slot] = {"chase": chase, "since": now, "done": set(), "next": now}
            if now < calls["next"]:
                continue
            for kind, delay in QUOTA_AI_CALLS:
                if (kind in calls["done"] or now - calls["since"] < delay
                        or not self.quota_support_left[SUPPORT_KINDS.index(kind)]):
                    continue
                calls["next"] = now + QUOTA_AI_CALL_RETRY
                if kind == "backup":
                    if self.cop_units["backup"][1 + index] < self.cop_units["patrol_cars"] and words[0x28 // 4] < 3:
                        return (PURSUIT_ADD_BACKUP, entry, (), None, ("quota_ai_call", slot, entry, (kind, controller)))
                elif kind == "roadblock":
                    counts, = read_words(handle, manager + 0x50, 1) or (0,)
                    cars = read_words(handle, manager + 0x20, QUOTA_ROADBLOCK_CARS) \
                        if counts >> 16 == QUOTA_ROADBLOCK_CARS else ()
                    if (not cars or words[0x60 // 4] != 0xFFFFFFFF or self._driver_calls_roadblock(handle, world)
                            or any(car in self.foreign_patrols or read_words(handle, car + 0x23C, 1) != (0,)
                                   for car in cars)):
                        continue
                    _write_data(handle, entry + 0x10, pack("<I", 2))           # two cars and a strip
                    _write_data(handle, entry + 0x6C, b"\x01")
                    return (PURSUIT_ROADBLOCK, manager, (entry,), None,
                            ("quota_ai_call", slot, entry, (kind, controller)))
                else:
                    if not free or words[0x30 // 4]:
                        continue
                    # The manager's update sends the helicopter (VA 0x4ACB10) while this is set.
                    _write_data(handle, entry + 0x14, b"\x01")
                    return self._quota_ai_called(handle, base, slot, entry, kind, controller)
        return None

    def _quota_backup_report(self, handle, base: int, world: int, now: float) -> None:
        """Log where a called backup car is, a moment after the call (0 = the driver's, 1 and 2 = AI cops')."""
        due = [check for check in self.quota_backup_checks if check[0] <= now]
        if not due:
            return
        self.quota_backup_checks = [check for check in self.quota_backup_checks if check[0] > now]

        def point_of(controller: int):
            actor, = (read_words(handle, controller + 0x170, 1) if controller else None) or (0,)
            body, = (read_words(handle, actor + 0x6E8, 1) if actor else None) or (0,)
            return self._body_point(handle, body)

        def apart(a, b):
            return round(sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5, 1) if a and b else None
        driver = None
        if self.quota_local_police is not None:
            _, body = self._human_actor(handle, world, self.quota_local_police)
            driver = self._body_point(handle, body)
        for _, cop, leader in due:
            place = self.cop_units.get("backup", (0xFF,) * 3)[cop]
            car, = (read_words(handle, base + POLICE_MANAGER_OBJECT + 4 * place, 1)
                    if place < self.cop_units.get("patrol_cars", 0) else None) or (0,)
            point = point_of(car)
            self._quota_log({"probe": "lan_quota_backup_place", "cop": cop,
                             "position": [round(v, 1) for v in point] if point else None,
                             "from_cop": apart(point, point_of(leader)) if leader else apart(point, driver),
                             "from_driver": apart(point, driver),
                             "in_pursuit": hex(self._pursuit_of(handle, car)) if car else None})

    def _quota_ai_called(self, handle, base: int, slot: int, entry: int, kind: str, controller: int):
        """Book an AI cop's call and say it on the radio with that cop's own number."""
        self.quota_ai_used[slot, kind] = self.quota_ai_used.get((slot, kind), 0) + 1
        if slot in self.quota_ai_calls:
            self.quota_ai_calls[slot]["done"].add(kind)
        channel = self._quota_ai_channel(handle, controller)
        if kind == "backup":
            cop = 1 + sorted(self.quota_ai_police).index(slot) if slot in self.quota_ai_police else 0
            self.quota_backup_checks.append((monotonic() + QUOTA_BACKUP_CHECK, cop, controller))
        self._quota_log({"probe": "lan_quota_ai_call", "police_slot": slot, "call": kind, "channel": channel,
                         "calls": self.quota_ai_used[slot, kind]})
        game, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        speech, = (read_words(handle, game + 0x54, 1) if game else None) or (0,)
        if not speech:
            return None
        backup = kind == "backup"
        words = (QUOTA_CALL_SPEECH[kind], channel, 0, 0, 0, 0, 0, 0, 0 if backup else 2, 0, 0xFFFFFFFF if backup else 0)
        return (SPEECH_EVENT, speech, words, None, ("quota_ai_radio", slot, entry, channel))

    def _relocate_suspects(self, handle, base: int) -> dict:
        """Give the police manager four suspect entries instead of two (once per game)."""
        if self.suspect_entries is not None and len(self.suspect_entries) == SUSPECT_ENTRIES:
            return {"status": "already"}
        image = base - 0x400000
        for rva, old, _ in SUSPECT_REFS:
            if read_words(handle, base + rva, 1) != (old + image,):
                return {"status": "code differs", "rva": hex(rva)}
        for rva in SUSPECT_LIMITS:
            buffer = C.create_string_buffer(2)
            if not read_process(handle, base + rva, buffer, 2, None) or buffer.raw != b"\x02\x00":
                return {"status": "limit differs", "rva": hex(rva)}
        old_table = SUSPECT_TABLE + image
        size = 2 * SUSPECT_ENTRY
        current = C.create_string_buffer(size)
        if not read_process(handle, old_table, current, size, None):
            return {"status": "table unreadable"}
        entry = bytearray(current.raw[:SUSPECT_ENTRY])
        if unpack_from("<I", entry, 0x58)[0]:
            return {"status": "pursuit active"}
        table = virtual_alloc(handle, None, SUSPECT_ENTRIES * SUSPECT_ENTRY + 0x10, 0x3000, 0x04)
        if not table:
            return {"status": "no memory"}
        _write_data(handle, table, current.raw + bytes(entry) * (SUSPECT_ENTRIES - 2))
        extra = (SUSPECT_ENTRIES - 2) * SUSPECT_ENTRY
        for rva, old, end in SUSPECT_REFS:
            new = table + (old - SUSPECT_TABLE) + (extra if end else 0)
            _write_data(handle, base + rva, pack("<I", new))
            flush_instruction_cache(handle, base + rva, 4)
        for rva in SUSPECT_LIMITS:
            _write_data(handle, base + rva, pack("<H", SUSPECT_ENTRIES))
            flush_instruction_cache(handle, base + rva, 2)
        self.suspect_entries = tuple(table + i * SUSPECT_ENTRY for i in range(SUSPECT_ENTRIES))
        return {"status": "moved", "entries": SUSPECT_ENTRIES, "table": hex(table)}

    def _suspect_entries(self, base: int) -> tuple:
        return self.suspect_entries or tuple(base + offset for offset in PURSUIT_SUSPECTS)

    def _quota_chased_actor(self, handle, world: int) -> int:
        """The actor of the racer the local police driver's pursuit chases, or 0.

        Police controller c: pursuit = [c + [[c+4]+0x10] + 0xC], suspect controller = pursuit+0x2C
        (as the cop render pass VA 0x4CAAA0 reads it), its actor at +0x170.
        """
        if self.quota_local_police is None or not world:
            return 0
        actor, _ = self._human_actor(handle, world, self.quota_local_police)
        police, = (read_words(handle, actor + ACTOR_CONTROLLER, 1) if actor else None) or (0,)
        bases, = (read_words(handle, police + 4, 1) if police else None) or (0,)
        offset, = (read_words(handle, bases + 0x10, 1) if bases else None) or (0,)
        if not offset or offset > 0x1000:
            return 0
        pursuit, = read_words(handle, police + offset + 0xC, 1) or (0,)
        target, = (read_words(handle, pursuit + 0x2C, 1) if pursuit else None) or (0,)
        suspect, = (read_words(handle, target + 0x170, 1) if target else None) or (0,)
        if not suspect:
            return 0
        for slot in self.quota_speeder_slots - self.quota_busted - self.quota_finished:
            if self._human_actor(handle, world, slot)[0] == suspect:
                return suspect
        return 0

    def _quota_hold_resets(self, handle, base: int, world: int) -> None:
        """Keep AI racers from resetting onto the track, and log where everyone starts."""
        if not world or not self.quota_speeder_slots:
            return
        clock = read_words(handle, base + RACE_CLOCK, 1)
        if clock is None:
            return
        start = {}
        for slot in sorted(self.quota_speeder_slots | {self.quota_local_police} - {None}):
            actor, body = self._human_actor(handle, world, slot)
            if not self.quota_start_logged:
                point = self._body_point(handle, body)
                start[slot] = [round(x, 1) for x in point] if point else None
            if slot not in self.quota_speeder_slots or not actor:
                continue
            controller, = read_words(handle, actor + ACTOR_CONTROLLER, 1) or (0,)
            if controller and read_words(handle, controller + 0x170, 1) == (actor,):
                _write_data(handle, controller + AI_LAST_RESET, pack("<I", clock[0]))
        if not self.quota_start_logged and any(start.values()):
            self.quota_start_logged = True
            self._quota_log({"probe": "lan_quota_start_positions", "police_slot": self.quota_local_police,
                             "positions": {str(k): v for k, v in start.items()}})

    def _quota_escape_action(self, handle, base: int):
        """End a pursuit whose speeder has stayed far from every police car (driver or AI patrol)."""
        if self.quota_local_police is None:
            return None
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
        _, cop_body = self._human_actor(handle, world, self.quota_local_police) if world else (0, 0)
        cop = self._body_point(handle, cop_body)
        now = monotonic()
        if cop is None:
            return None
        for entry in self._suspect_entries(base):
            suspect, = read_words(handle, entry + 0x2C, 1) or (0,)
            state_now, = read_words(handle, entry + SUSPECT_STATE, 1) or (0,)
            actor, = (read_words(handle, suspect + 0x170, 1) if suspect else None) or (0,)
            body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
            point = self._body_point(handle, body)
            # States: 0 none, 1 starting, 2 chased, 3 being arrested (never "got away" as well).
            if not suspect or state_now not in (1, 2) or point is None:
                self.quota_far.pop(entry, None)
                continue
            # Only the cops of this pursuit count: another cop near this racer does not keep it going.
            count, = read_words(handle, entry + 0x28, 1) or (0,)
            police = []
            for unit in read_words(handle, entry + 0x1C, min(count, 3)) or () if count else ():
                unit_actor, = read_words(handle, unit + 0x170, 1) or (0,)
                unit_body, = (read_words(handle, unit_actor + 0x6E8, 1) if unit_actor else None) or (0,)
                unit_point = self._body_point(handle, unit_body)
                if unit_point is not None:
                    police.append(unit_point)
            distance = min(sum((a - b) ** 2 for a, b in zip(car, point)) ** 0.5 for car in police or [cop])
            if distance <= QUOTA_LOSE_DISTANCE:
                self.quota_far.pop(entry, None)
                continue
            since = self.quota_far.setdefault(entry, now)
            if now - since >= QUOTA_LOSE_SECONDS:
                self.quota_far.pop(entry, None)
                # As in single player when a racer gets away: result 2 (VA 0x4A8C20 -> 0x4A8970:
                # +0x5C = 2, state 0; result 1 is the arrest, state 3), then the pursuit ends
                # (VA 0x4AC6E0) and the radio says it (see "quota_escape_end").
                return (SUSPECT_RESULT, entry, (SUSPECT_GOT_AWAY,), None,
                        ("quota_escape", slot, entry, (round(distance, 1), self._pursuer_voice(handle, base, entry))))
        return None

    @staticmethod
    def _body_point(handle, body: int):
        position = read_words(handle, body + 0x2A8, 3) if body else None
        if position is None:
            return None
        point = unpack("<3f", pack("<3I", *position))
        return point if all(isfinite(x) and abs(x) <= 100_000 for x in point) else None

    def _quota_end_action(self, handle, base: int):
        """Host: end the race once every speeder has finished or been busted."""
        if self.quota_end_allowed or not self.quota_speeder_slots:
            return None
        if self.sync is not None and not self.sync.hosting:
            return None
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        network, = (read_words(handle, state + 0x68, 1) if state else None) or (0,)
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        race, _ = self._race_record(handle, base, state, 0) if state else (0, 0)
        if phase & 0xFFFF != 5 or not race or read_words(handle, race, 1) != (base + QUOTA_RACE_VTABLE,):
            return None
        if self._quota_still_racing(handle, base, state):
            return None
        self.quota_end_allowed = True
        return QUOTA_END_ROUTINE, race, (QUOTA_END_SECONDS,), None, ("quota_end", UNKNOWN_PLAYER, race, 0)

    def _quota_slow_tick(self, handle, base: int, state: int, world: int, now: float):
        self._quota_upkeep(handle, base, state, world, now)
        return self._quota_decide(handle, base, state, world, now)

    def _quota_paced_tick(self, handle, base: int, state: int, world: int, now: float):
        """_quota_slow_tick as often as this PC can afford: in halves and less often where it takes long."""
        self.quota_slow_at = now
        whole = self.quota_slow_cost < QUOTA_SLOW_WHOLE
        self.quota_slow_turn = not self.quota_slow_turn
        begun, action = monotonic(), None
        if whole or self.quota_slow_turn:
            self._quota_upkeep(handle, base, state, world, now)
        if whole or not self.quota_slow_turn:
            action = self._quota_decide(handle, base, state, world, now)
        cost = (monotonic() - begun) * (1 if whole else 2)
        self.quota_slow_cost += 0.1 * (cost - self.quota_slow_cost)
        self.quota_slow_gap = min(QUOTA_SLOW_MOST, max(QUOTA_SLOW_SECONDS, self.quota_slow_cost * QUOTA_SLOW_SHARE))
        if self.quota_slow_cost >= QUOTA_SLOW_WHOLE:
            self.quota_slow_gap /= 2
        return action

    def _quota_upkeep(self, handle, base: int, state: int, world: int, now: float) -> None:
        clock = monotonic()
        self._quota_hold_resets(handle, base, world)
        clock = self._part("rule:resets", clock)
        chased = self._quota_chased_actor(handle, world)
        used = self._quota_support_used(handle, base)
        left = self.quota_support_left = self._quota_share_support(handle, base, used)
        if (used, left) != self.quota_support_seen:
            before = (self.quota_support_seen or (None,))[0]
            if used and before and used[0] > before[0]:
                self.quota_backup_checks.append((monotonic() + QUOTA_BACKUP_CHECK, 0, 0))
            self.quota_support_seen = used, left
            self._quota_log({"probe": "lan_quota_support", "left": left, "driver": used, "chasing": bool(chased)})
        if chased != self.quota_cuffo_actor:
            self.quota_support_mark = used           # a new pursuit starts with no stars
        self.quota_cuffo_actor = chased
        stars = quota_stars(self.quota_support_mark, used) if chased else 0
        if stars != self.quota_stars:
            self._quota_log({"probe": "lan_quota_stars", "stars": stars, "support_used": used})
        self.quota_stars = stars
        clock = self._part("rule:support", clock)
        self._quota_bar(handle, base, state, world, chased, stars, now)
        clock = self._part("rule:bar", clock)
        self._quota_other_units(handle, base, world)
        self._quota_closed_cases(handle, world)
        clock = self._part("rule:units", clock)
        self._quota_sirens(handle, base, world, now)
        clock = self._part("rule:sirens", clock)
        self._quota_tyre_tick(handle, base, state, world, now)
        self._part("rule:tyres", clock)

    def _quota_decide(self, handle, base: int, state: int, world: int, now: float):
        """The first rule that needs a call into the game gets it."""
        clock = monotonic()
        for rule, look in (("map", lambda: self._quota_map_action(handle, state, world, now)),
                           ("end", lambda: self._quota_end_action(handle, base)),
                           ("finish", lambda: self._quota_finish_action(handle, base, now)),
                           ("escape", lambda: self._quota_escape_action(handle, base)),
                           ("show", lambda: self._quota_show_action(handle, base)),
                           ("siren", lambda: self._quota_siren_action(handle, base, world)),
                           ("patrols", lambda: self._quota_patrol_place_action(handle, base, world)),
                           ("hunt", lambda: self._quota_hunt_action(handle, base, world)),
                           ("helicopter", lambda: self._quota_helicopter_action(handle, base)),
                           ("roadblock", lambda: self._quota_roadblock_action(handle, base, world)),
                           ("ai calls", lambda: self._quota_ai_call_action(handle, base, world))):
            action = look()
            clock = self._part("rule:" + rule, clock)
            if action:
                return action
        return None

    def _quota_finish_action(self, handle, base: int, now: float):
        """A racer was arrested on another PC, or is out by damage: end the pursuits he still has, take him out here.

        Without this the driver went on chasing the parked car of a player who was already out, and arrested
        him a second time.
        """
        for suspect, row in tuple(self.quota_finish.items()):
            police, human, deadline, told = row
            found = None
            for entry in self._suspect_entries(base):
                controller, = read_words(handle, entry + 0x2C, 1) or (0,)
                actor, = (read_words(handle, controller + 0x170, 1) if controller else None) or (0,)
                _, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
                chase, = read_words(handle, entry + SUSPECT_STATE, 1) or (0,)
                if slot == suspect and chase in (1, 2, 3):
                    found = entry, chase
            if found is None or now >= deadline:
                del self.quota_finish[suspect]
                if human:
                    self.quota_eliminate.append((police, suspect))
                self._quota_log({"probe": "lan_quota_finished_elsewhere", "suspect_slot": suspect, "by": police,
                                 "pursuit_left": found is not None})
                continue
            entry, chase = found
            if chase == 3 or told:                       # the arrest scene is running
                continue
            if police == self.quota_local_police and human:
                if chase == 2:                           # his arrest: radio, bar and count as usual
                    self.quota_finish[suspect] = police, human, deadline, True
                    return SUSPECT_RESULT, entry, (1,), None, ("quota_damage_arrest", suspect, entry, None)
                continue
            self.quota_finish[suspect] = police, human, deadline, True
            return SUSPECT_RESULT, entry, (SUSPECT_GOT_AWAY,), None, ("quota_drop", suspect, entry, None)
        return None

    def _quota_tick(self, handle, base: int, state: int, world: int, now: float):
        """Apply busts from other PCs and run the held-F8 arrest of a human speeder."""
        race, _ = self._race_record(handle, base, state, 0)
        if not race or read_words(handle, race, 1) != (base + QUOTA_RACE_VTABLE,):
            return None
        if self.hazard_call is not None:
            return None
        self.quota_replaying = False
        self._arm(handle, base, QUOTA_LAP_CALLBACK)
        action = None
        if not 0 <= now - self.quota_slow_at < self.quota_slow_gap:      # not needed in every frame
            action = self._quota_paced_tick(handle, base, state, world, now)
        clock = monotonic()
        action = action or self._quota_ai_damage_action(handle, base, state, world, now)
        self._part("rule:ai damage", clock)
        if action:
            return action
        if self.quota_bust_queue:
            police, suspect = self.quota_bust_queue.popleft()
            _, record = self._race_record(handle, base, state, suspect)
            self.quota_replaying = True
            return (QUOTA_BUST_HANDLER, race, (police & 0xFFFFFFFF, suspect, 0), None,
                    ("quota_bust", suspect, race, (police, record, self._cop_slot_state(handle, record))))
        while self.quota_eliminate:
            # A racer busted on this PC, which owns the AI: take it out of the race (DNF).
            police, suspect = self.quota_eliminate.popleft()
            _, record = self._race_record(handle, base, state, suspect)
            if self._cop_slot_state(handle, record) == "racing":
                return (LAN_PLAYER_BUSTED, race, (police & 0xFFFFFFFF, suspect, 0), None,
                        ("quota_arrest", suspect, race, (police, record)))
        if self.quota_arrest_pending:
            police, suspect = self.quota_arrest_pending
            self.quota_arrest_pending = None
            _, record = self._race_record(handle, base, state, suspect)
            if self._cop_slot_state(handle, record) == "racing":
                return (LAN_PLAYER_BUSTED, race, (police & 0xFFFFFFFF, suspect, 0), None,
                        ("quota_arrest", suspect, race, (police, record)))
        local = self._local_lan_slot(handle, state)
        if local in self.quota_speeder_humans:
            clock = monotonic()
            self._quota_damage_tick(handle, base, state, world, local, now)
            self._part("rule:damage", clock)
        if local in self.quota_police_slots:
            jump = self._quota_catch_up(handle, base, state, world, local, now)
            if jump:
                return jump
        if local not in self.quota_police_slots:
            self.quota_hold = None
            return None
        foreground_pid = W.DWORD()
        window = get_foreground_window()
        if window:
            get_window_pid(window, C.byref(foreground_pid))
        held = foreground_pid.value == self.game_pid and bool(get_key_state(COP_ARREST_KEY) & 0x8000)
        step, = read_words(handle, base + SIMULATION_STEP, 1) or (0,)
        _, cop_body = self._human_actor(handle, world, local)
        suspect = None
        if held and step:
            for slot in sorted(self.quota_speeder_humans):
                if (QUOTA_ARREST, quota_target(local, slot)) in self.quota_applied:
                    continue
                _, record = self._race_record(handle, base, state, slot)
                if self._cop_slot_state(handle, record) != "racing":
                    continue
                _, body = self._human_actor(handle, world, slot)
                if self._cop_arrest_range(handle, cop_body, body):
                    suspect = slot
                    break
        if suspect is None:
            self.quota_hold = None
            return None
        start, last, held_suspect = self.quota_hold or (step, step, suspect)
        if held_suspect != suspect or not 0 <= step - last <= COP_ARREST_MAX_GAP:
            start = step
        self.quota_hold = start, step, suspect
        if step - start < COP_ARREST_STEPS:
            return None
        self.quota_hold = None
        target = quota_target(local, suspect)
        self.quota_applied.add((QUOTA_ARREST, target))
        event = self.sync.report_cop_event(QUOTA_ARREST, target, now)
        if event is not None:
            self._display_sync_event(event, now)
        self._quota_log({"probe": "lan_quota_arrest", "police_slot": local, "suspect_slot": suspect,
                         "host": self.sync.hosting})
        return None

    @staticmethod
    def _body_motion(handle, body: int):
        position = read_words(handle, body + 0x2A8, 3) if body else None
        velocity = read_words(handle, body + BODY_VELOCITY, 3) if body else None
        if position is None or velocity is None:
            return None
        point = unpack("<3f", pack("<3I", *position))
        speed = unpack("<3f", pack("<3I", *velocity))
        if not all(isfinite(x) and abs(x) <= 100_000 for x in (*point, *speed)):
            return None
        return point, speed

    def _quota_catch_up(self, handle, base: int, state: int, world: int, local: int, now: float):
        """F6: the police driver jumps ahead of the leading racer, or of the racer he is chasing."""
        foreground_pid = W.DWORD()
        window = get_foreground_window()
        if window:
            get_window_pid(window, C.byref(foreground_pid))
        held = foreground_pid.value == self.game_pid and bool(get_key_state(QUOTA_CATCH_UP_KEY) & 0x8000)
        pressed, self.quota_catch_up_held = held and not self.quota_catch_up_held, held
        if not pressed:
            return
        if now - self.quota_catch_up_at < QUOTA_CATCH_UP_SECONDS:
            self._quota_log({"probe": "lan_quota_catch_up", "status": "wait",
                             "seconds": round(QUOTA_CATCH_UP_SECONDS - (now - self.quota_catch_up_at), 1)})
            return
        chased = self._quota_chased_actor(handle, world)
        line = RacingLine(self._spline_nodes(handle, base))
        if not line.parts:
            return
        finish = self._finish_metres(line)
        racers = {}
        for slot in sorted(self.quota_speeder_slots):
            if slot in self.quota_finished or slot in self.quota_busted:
                continue
            _, record = self._race_record(handle, base, state, slot)
            if self._cop_slot_state(handle, record) != "racing":
                continue
            actor, body = self._human_actor(handle, world, slot)
            motion = self._body_motion(handle, body)
            if motion is None or chased and actor != chased:
                continue
            point, velocity = motion
            metres, _ = line.position(point, (velocity[0], velocity[2]) if hypot(velocity[0], velocity[2]) > 5.0
                                      else None)
            progress = metres
            if line.closed:                          # a lap ends at the finish line, not at the line's first node
                progress = (self.quota_laps.get(slot, 0 if finish is None else -1) * line.length
                            + (metres if finish is None else line.ahead(finish, metres)))
            racers[slot] = progress, metres, point, body
        if not racers:
            self._quota_log({"probe": "lan_quota_catch_up", "status": "no racer"})
            return
        leader = max(racers, key=lambda slot: racers[slot][0])
        _, metres, point, leader_body = racers[leader]
        rotation = read_words(handle, leader_body + 0x2B4, 9)
        _, cop_body = self._human_actor(handle, world, local)
        if rotation is None or not cop_body:
            return
        place = None
        leads = QUOTA_CATCH_UP_CHASE_LEADS if chased else QUOTA_CATCH_UP_LEADS
        if local != min(self.quota_police_slots, default=local):
            leads = leads[3:] + leads[:3]                 # the second driver never lands on the first
        if not line.closed:
            room = (line.length if finish is None else finish) - QUOTA_CATCH_UP_FINISH - metres
            if room < QUOTA_CATCH_UP_LEAST:
                self._quota_log({"probe": "lan_quota_catch_up", "status": "near the finish", "leader": leader})
                return
            leads = tuple(min(lead, room) for lead in leads)
        _, start_dir = line.at(metres)
        for lead in leads if self.ground_parts else leads[:1]:
            target, direction = line.at(metres + lead)
            turn = line_turn(start_dir, direction)
            if not self.ground_parts:
                place = target, turn, point[1] + QUOTA_CATCH_UP_LIFT, None
                break
            height = self._road_height_ahead(line, metres, point[1], lead)
            if height is not None:
                index = min((abs(y - height), index) for index, data in self.ground_parts
                            for y in ground_heights(data, target[0], target[2]))[1]
                place = target, turn, height + QUOTA_CATCH_UP_CLEARANCE, index
                break
        if place is None:
            self._quota_log({"probe": "lan_quota_catch_up", "status": "no road"})
            return
        target, turn, height, compartment = place
        matrix = turn_matrix(unpack("<9f", pack("<9I", *rotation)), *turn)
        pose = (target[0], height, target[2], *matrix)
        self.quota_catch_up_at = now
        if compartment is None:
            self._quota_catch_up_place(handle, cop_body, pose, leader, None)
            return
        # As the game's car reset: load the map around the new place first, then put the car there.
        _write_data(handle, self.ground_track + 8, b"\x00")   # 1 would skip the load (VA 0x43912B)
        return (TRACK_MOVE_PLAYER, self.ground_track, (0, compartment), None,
                ("quota_catch_up", leader, cop_body, (pose, compartment)))

    def _quota_catch_up_place(self, handle, body: int, pose: tuple, leader: int, compartment) -> None:
        matrix = pose[3:]
        inverse = (*matrix[0::3], *matrix[1::3], *matrix[2::3])
        _write_data(handle, body + 0x2A8, pack("<12f", *pose))
        _write_data(handle, body + 0x48, pack("<9f", *inverse))
        _write_data(handle, body + BODY_VELOCITY, bytes(24))   # linear and angular, as the car reset
        self._quota_log({"probe": "lan_quota_catch_up", "status": "moved", "leader": leader,
                         "compartment": compartment, "position": [round(v, 1) for v in pose[:3]]})

    def _set_ai_speed_shares(self, handle, base: int, shares: dict) -> str:
        """Controllers that drive slower than the game wants: {controller: share of the speed}."""
        if not self.ai_drive_page:
            code = C.create_string_buffer(len(AI_DRIVE_CODE))
            if (not read_process(handle, base + AI_DRIVE, code, len(AI_DRIVE_CODE), None)
                    or code.raw != AI_DRIVE_CODE):
                return "code differs"
            page = virtual_alloc(handle, None, 0x1000, 0x3000, 0x40)
            if not page:
                return "no memory"
            cave = page + 0x800
            code = ai_drive_code(cave, base, page)
            _write_data(handle, cave, code)
            flush_instruction_cache(handle, cave, len(code))
            _write_data(handle, base + AI_DRIVE,
                        b"\xe9" + pack("<i", cave - (base + AI_DRIVE + 5)) + b"\x90")
            flush_instruction_cache(handle, base + AI_DRIVE, len(AI_DRIVE_CODE))
            self.ai_drive_page = page
        _write_data(handle, self.ai_drive_page, bytes(4))
        for index, (controller, share) in enumerate(sorted(shares.items())):
            _write_data(handle, self.ai_drive_page + 0x10 + 8 * index, pack("<If", controller, share))
        _write_data(handle, self.ai_drive_page, pack("<I", len(shares)))
        return "set"

    def _police_beside(self, handle, base: int, world: int, point) -> tuple | None:
        """(slot, is a roadblock car, distance) of the nearest police car in use within QUOTA_CONTACT_END."""
        reserves = set()
        counts, = read_words(handle, base + POLICE_MANAGER_OBJECT + 0x50, 1) or (0,)
        for index in range(min(counts >> 16, 4)):
            reserves.update(read_words(handle, base + POLICE_MANAGER_OBJECT + 0x20 + 4 * index, 1) or ())
        found = []
        for slot in self.quota_all_police:
            _, body = self._human_actor(handle, world, slot)
            place = self._body_point(handle, body)
            if place is None:
                continue
            distance = sum((a - b) ** 2 for a, b in zip(place, point)) ** 0.5
            if distance > QUOTA_CONTACT_END:
                continue
            blocking = False
            if slot not in self.quota_police_slots and slot not in self.quota_ai_police:
                # An uncalled backup or reserve car stands hidden on the grid: not a contact.
                controller, _ = self._controller_of(handle, world, slot)
                if not controller or not (self._pursuit_of(handle, controller)
                                          or (read_words(handle, controller + 0x23C, 1) or (0,))[0]):
                    continue
                blocking = controller in reserves
            found.append((distance, slot, blocking))
        if not found:
            return None
        distance, slot, blocking = min(found)
        return slot, blocking, distance

    def _quota_ai_damage_action(self, handle, base: int, state: int, world: int, now: float):
        """Hits and roadblock cars damage an AI racer: it gets slower, and at 100 % it is arrested."""
        if not world:
            return None
        if not self.bust_rule_set:
            tuning, = read_words(handle, state + AI_TUNING, 1) or (0,)
            if tuning and read_words(handle, tuning + BUST_SPEED, 2) is not None:
                _write_data(handle, tuning + BUST_SPEED, pack("<2f", QUOTA_BUST_SPEED, QUOTA_BUST_TIME))
                self.bust_rule_set = True
        if self.sync is not None and not self.sync.hosting:
            return None                              # the host drives the AI racers and keeps their damage
        pursuits = {}
        for entry in self._suspect_entries(base):
            words = read_words(handle, entry, SUSPECT_ENTRY // 4)
            if words and words[0x2C // 4] and words[SUSPECT_STATE // 4] in (1, 2, 3):
                pursuits[words[0x2C // 4]] = entry, words[SUSPECT_STATE // 4]
        shares, arrest = {}, None
        for slot in sorted(self.quota_speeder_slots - self.quota_speeder_humans):
            if slot in self.quota_busted or slot in self.quota_finished:
                self.ai_damage.pop(slot, None)
                continue
            actor, body = self._human_actor(handle, world, slot)
            motion = self._body_motion(handle, body)
            controller, = (read_words(handle, actor + ACTOR_CONTROLLER, 1) if actor else None) or (0,)
            if motion is None or not controller:
                continue
            point, velocity = motion
            car = self.ai_damage.setdefault(slot, {"by": {}, "velocity": velocity, "point": point, "at": now,
                                                   "hit": None, "arrest": 0.0})
            dt = max(now - car["at"], 1 / 60)
            jolt = sqrt((velocity[0] - car["velocity"][0]) ** 2 + (velocity[2] - car["velocity"][2]) ** 2)
            moved = sum((a - b) ** 2 for a, b in zip(point, car["point"])) ** 0.5
            car.update(velocity=velocity, point=point, at=now)
            entry, chase_state = pursuits.get(controller, (0, 0))
            excess = (jolt - AI_HIT_GRIP * dt) * 3.6
            if excess > 0 and moved < 30.0 + 100.0 * dt:      # not a reset or a jump across the map
                beside = self._police_beside(handle, base, world, point)
                if beside:
                    hit = car["hit"] or {"jolt": 0.0, "by": beside[0], "blocking": False}
                    hit.update(jolt=hit["jolt"] + excess, at=now, blocking=hit["blocking"] or beside[1])
                    car["hit"] = hit
            hit = car["hit"]
            if hit and now - hit["at"] >= AI_HIT_WINDOW:
                car["hit"] = None
                amount = min(AI_HIT_MOST, max(0.0, hit["jolt"] - AI_HIT_FLOOR) * AI_HIT_RATE)
                if amount and hit["blocking"] and hit["jolt"] >= AI_ROADBLOCK_JOLT:
                    amount = AI_ROADBLOCK_DAMAGE
                elif hit["by"] not in self.quota_police_slots:
                    amount *= AI_HIT_BY_AI
                if amount:
                    self._ai_damage(slot, car, hit["by"], amount, "roadblock" if hit["blocking"] else "hit",
                                    round(hit["jolt"], 1))
            total = sum(car["by"].values())
            if total and not entry and not car["hit"] and not self._cop_elsewhere_near(handle, world, point):
                keep = max(0.0, total - AI_REPAIR_RATE * min(dt, 1.0)) / total
                car["by"] = {cop: part * keep for cop, part in car["by"].items()} if keep else {}
                total *= keep
            share = ai_speed_share(total)
            if share < 1.0:
                shares[controller] = share
            if total >= 100.0 and arrest is None and now >= car["arrest"]:
                top = max(car["by"], key=car["by"].get)
                if entry and chase_state == 2:
                    car["arrest"] = now + 5.0
                    self._quota_log({"probe": "lan_quota_ai_damage_bust", "suspect_slot": slot, "most_by": top,
                                     "damage": {str(k): round(v, 1) for k, v in car["by"].items()}})
                    arrest = SUSPECT_RESULT, entry, (1,), None, ("quota_damage_arrest", slot, entry, None)
                elif not entry and self.sync is not None and top != self.quota_local_police \
                        and (top in self.quota_police_slots or not self._owns_unit(top)):
                    # The other driver's pursuit runs in his own game: bust the racer here and tell him.
                    car["arrest"] = now + 5.0
                    self.quota_busted.add(slot)
                    self.quota_eliminate.append((top, slot))
                    target = quota_target(top, slot)
                    self.quota_applied.add((QUOTA_BUST, target))
                    event = self.sync.report_cop_event(QUOTA_BUST, target, now)
                    if event is not None:
                        self._display_sync_event(event, now)
        if shares != self.ai_speed_shares:
            status = self._set_ai_speed_shares(handle, base, shares)
            self.ai_speed_shares = shares
            self._quota_log({"probe": "lan_quota_ai_speed", "status": status, "shares": sorted(shares.values())})
        return arrest

    @staticmethod
    def _set_spike_rule(handle, base: int, everyone: bool) -> str:
        wanted, other = ((SPIKE_ALL_CODE, SPIKE_IMMUNE_CODE) if everyone else (SPIKE_IMMUNE_CODE, SPIKE_ALL_CODE))
        code = C.create_string_buffer(2)
        if not read_process(handle, base + SPIKE_IMMUNE, code, 2, None) or code.raw not in (wanted, other):
            return "code differs"
        if code.raw == other:
            _write_data(handle, base + SPIKE_IMMUNE, wanted)
            flush_instruction_cache(handle, base + SPIKE_IMMUNE, 2)
        return "everyone" if everyone else "chased"

    def _quota_tyre_tick(self, handle, base: int, state: int, world: int, now: float) -> None:
        """Give a racer its tyres back after TYRE_REPAIR_SECONDS without a pursuit.

        Each PC looks after the racers it drives: its own human racer and, as the owner, the AI racers.
        """
        if not world or now < self.tyre_check_at:
            return
        self.tyre_check_at = now + TYRE_CHECK_SECONDS
        slots = set()
        if self.sync is None or self.sync.hosting:
            slots |= self.quota_speeder_slots - self.quota_speeder_humans
        local = self._local_lan_slot(handle, state) if self.quota_speeder_humans else None
        if local in self.quota_speeder_humans:
            slots.add(local)
        chased = None
        for slot in sorted(slots):
            actor, _ = self._human_actor(handle, world, slot)
            tyres, = (read_words(handle, actor + FLAT_TYRES, 1) if actor else None) or (0,)
            if not tyres & 0x0F:
                self.flat_tyres.pop(slot, None)
                continue
            if chased is None:
                chased = {suspect for entry in self._suspect_entries(base)
                          for suspect, active in [(read_words(handle, entry + 0x2C, 1) or (0,))
                                                  + (read_words(handle, entry + SUSPECT_STATE, 1) or (0,))]
                          if active in (1, 2, 3)}
            controller, point = self._controller_of(handle, world, slot)
            pursued = controller in chased or self._cop_elsewhere_near(handle, world, point)
            if slot == local and self.sync is not None and not pursued and point is not None:
                # The pursuit of a human racer runs on the police driver's PC: a cop near him counts.
                pursued = any(place is not None
                              and sum((a - b) ** 2 for a, b in zip(place, point)) <= QUOTA_LOSE_DISTANCE ** 2
                              for place in (self._controller_of(handle, world, cop)[1]
                                            for cop in (*self.quota_police_slots, *self.quota_ai_police)))
            if slot not in self.flat_tyres:
                self._quota_log({"probe": "lan_quota_tyres", "slot": slot, "status": "flat",
                                 "tyres": tyres & 0x0F, "chased": pursued})
            if slot == local:
                burst, = read_words(handle, actor + FLAT_TYRES + 4, 1) or (0,)
                clock, = read_words(handle, base + RACE_CLOCK, 1) or (0,)
                if burst < clock - TYRE_FLAT_TICKS:
                    _write_data(handle, actor + FLAT_TYRES + 4, pack("<I", clock - TYRE_FLAT_TICKS))
            since = now if pursued else self.flat_tyres.get(slot, now)
            self.flat_tyres[slot] = since
            if now - since >= TYRE_REPAIR_SECONDS:
                _write_data(handle, actor + FLAT_TYRES, b"\x00")
                _write_data(handle, actor + FLAT_TYRES + 4, b"\xff" * 4)
                if controller:
                    _write_data(handle, controller + SPIKE_HIT, b"\x00")
                del self.flat_tyres[slot]
                self._quota_log({"probe": "lan_quota_tyres", "slot": slot, "status": "repaired"})

    def _ai_damage(self, slot: int, car: dict, by: int, amount: float, kind: str, jolt) -> None:
        car["by"][by] = car["by"].get(by, 0.0) + amount
        self._quota_log({"probe": "lan_quota_ai_damage", "suspect_slot": slot, "by": by, "kind": kind, "jolt": jolt,
                         "amount": round(amount, 1), "damage": round(sum(car["by"].values()), 1)})

    def _quota_hurt_by(self, by: int, amount: float, kind: str, hit) -> None:
        if not amount:
            return
        self.quota_damage[by] = self.quota_damage.get(by, 0.0) + amount
        self._quota_log({"probe": "lan_quota_hit", "by": by, "kind": kind, "amount": round(amount, 1),
                         "jolt": round(hit["jolt"], 1) if hit else None,
                         "closing": round(hit["closing"], 1) if hit else None,
                         "damage": round(sum(self.quota_damage.values()), 1)})

    def _quota_damage_tick(self, handle, base: int, state: int, world: int, local: int, now: float) -> None:
        """Damage from police contact on this PC's human racer; a bust at 100 %."""
        previous, self.quota_damage_at = self.quota_damage_at, now
        dt = min(0.25, max(0.0, now - previous)) if previous is not None else 0.0
        if (QUOTA_ARREST, local) in self.quota_damage_done:
            return
        _, record = self._race_record(handle, base, state, local)
        if self._cop_slot_state(handle, record) != "racing":
            return
        _, body = self._human_actor(handle, world, local)
        mine = self._body_motion(handle, body)
        if mine is None:
            return
        point, velocity = mine
        own_speed = sqrt(sum(v * v for v in velocity))
        before, self.quota_hurt = self.quota_hurt, (velocity, point)
        touching, closing = [], 0.0
        for slot in sorted(self.quota_all_police):
            _, police_body = self._human_actor(handle, world, slot)
            motion = self._body_motion(handle, police_body)
            if motion is None or slot not in self.quota_police_slots and not (
                    read_words(handle, police_body + BODY_SHOWN, 1) or (0,))[0] & 0xFF:
                self.quota_contacts.discard(slot)         # not there, or a hidden car waiting to be called
                continue
            place, police_velocity = motion
            distance = dist(place, point)
            if slot in self.quota_contacts:
                if distance > QUOTA_CONTACT_END:
                    self.quota_contacts.discard(slot)
                    continue
            elif distance < QUOTA_CONTACT:
                self.quota_contacts.add(slot)
                # How fast the two come together: driving past each other, or through the gap of a
                # roadblock, is not a hit.
                dx, dz = place[0] - point[0], place[2] - point[2]
                vx, vz = velocity[0] - police_velocity[0], velocity[2] - police_velocity[2]
                speed = hypot(vx, vz)
                if speed and abs(dx * vz - dz * vx) / speed <= QUOTA_TOUCH_REACH:
                    closing = max(closing, (dx * vx + dz * vz) / max(distance, 0.1) * 3.6)
            else:
                continue
            standing = sum(v * v for v in police_velocity) < 4.0
            touching.append((distance, slot, standing and slot in self.quota_roadblock_slots))
        hit = self.quota_hit
        if touching:
            _, by, blocking = min(touching)
            jolt = 0.0
            if before is not None and dt and dist(before[1], point) < 30.0 + 100.0 * dt:   # not a reset
                jolt = max(0.0, (hypot(velocity[0] - before[0][0], velocity[2] - before[0][2])
                                 - AI_HIT_GRIP * max(dt, 1 / 60)) * 3.6)
            if jolt or closing > QUOTA_HIT_FLOOR:
                hit = hit or {"jolt": 0.0, "closing": 0.0, "by": by, "blocking": False}
                hit.update(jolt=hit["jolt"] + jolt, closing=max(hit["closing"], closing), at=now,
                           blocking=hit["blocking"] or blocking)
        self.quota_hit = hit
        if hit and now - hit["at"] >= AI_HIT_WINDOW:
            self.quota_hit = None
            amount = max(min(QUOTA_HIT_MOST, (hit["jolt"] - AI_HIT_FLOOR) * QUOTA_HIT_RATE),
                         min(QUOTA_TOUCH_MOST, (hit["closing"] - QUOTA_HIT_FLOOR) * QUOTA_TOUCH_RATE), 0.0)
            if hit["blocking"] and max(hit["jolt"], hit["closing"]) >= AI_ROADBLOCK_JOLT:
                amount = QUOTA_ROADBLOCK_DAMAGE
            elif hit["by"] not in self.quota_police_slots:
                amount *= AI_HIT_BY_AI
            self._quota_hurt_by(hit["by"], amount, "roadblock" if hit["blocking"] else "hit", hit)
        if self.quota_own_stars is not None or touching or self.quota_hit:
            self.quota_safe_since = None
        elif self.quota_safe_since is None:
            self.quota_safe_since = now
        holding = [row for row in touching if not row[2]]       # a parked roadblock car holds nobody
        if holding and own_speed < QUOTA_PIN_SPEED and dt:
            _, nearest, _ = min(holding)
            self.quota_damage[nearest] = self.quota_damage.get(nearest, 0.0) + QUOTA_PIN_RATE * dt
        elif self.quota_damage and self.quota_safe_since is not None and now - self.quota_safe_since >= QUOTA_REPAIR_WAIT:
            total = sum(self.quota_damage.values())
            keep = max(0.0, total - QUOTA_REPAIR_RATE * dt) / total
            self.quota_damage = {cop: part * keep for cop, part in self.quota_damage.items()} if keep else {}
        total = sum(self.quota_damage.values())
        if int(total // 10) != self.quota_damage_logged // 10 and total < 100:
            self.quota_damage_logged = int(total)
            self._quota_log({"probe": "lan_quota_damage", "damage": round(total, 1),
                             "by": {str(k): round(v, 1) for k, v in self.quota_damage.items()}})
        if total < 100:
            return
        police = max(self.quota_damage, key=self.quota_damage.get)
        target = quota_target(police if police < 14 else -1, local)
        self.quota_damage_done.add((QUOTA_ARREST, local))
        self.quota_applied.add((QUOTA_ARREST, target))
        self.quota_arrest_pending = (police if police < 14 else -1), local
        self.quota_busted.add(local)
        self.quota_finish[local] = police, True, now + QUOTA_FINISH_SECONDS, False      # nobody goes on chasing him
        if self.sync is not None:
            event = self.sync.report_cop_event(QUOTA_ARREST, target, now)
            if event is not None:
                self._display_sync_event(event, now)
        self._quota_log({"probe": "lan_quota_damage_bust", "police_slot": police, "suspect_slot": local,
                         "damage": {str(k): round(v, 1) for k, v in self.quota_damage.items()}})

    def _set_quota_support(self, handle, base: int, config: int) -> dict:
        before = {}
        for name, (kind, count) in QUOTA_SUPPORT.items():
            # The HUD and the race read the race config copy (getter VA 0x5356A0), not the global table.
            for address in (base + POLICE_SUPPORT_COUNTS + 4 * kind, config + RACE_SUPPORT_COUNTS + 4 * kind):
                before.setdefault(name, []).append((read_words(handle, address, 1) or (None,))[0])
                _write_data(handle, address, pack("<I", count))
        icons = C.create_string_buffer(2)
        if read_process(handle, base + SUPPORT_ICONS_LAN_CHECK, icons, 2, None) and icons.raw == SUPPORT_ICONS_ORIGINAL:
            _write_data(handle, base + SUPPORT_ICONS_LAN_CHECK, b"\x90\x90")
        return {"before": before, "set": {name: count for name, (_, count) in QUOTA_SUPPORT.items()}}

    def _player_police_grid(self, handle, state: int) -> dict:
        world, config = (read_words(handle, state + 0x44, 2) if state else None) or (0, 0)
        ready = bool(world and config == self.cop_grid_config)
        actor, _ = self._human_actor(handle, world, COP_SLOT) if ready else (0, 0)
        skin, = (read_words(handle, config + 0xF8 + 0x40, 1) if ready else None) or (None,)
        return {"slot": COP_SLOT, "roster_skin": skin, "actor_ready": bool(actor),
                "confirmed": bool(actor) and skin == PLAYER_POLICE_SKIN}

    def _add_lan_police(self, handle, base: int, config: int, shared_rows: tuple = ()) -> dict:
        race = read_words(handle, config + 0x94, 9)
        if race is None or race[:2] != (5, 0):
            return {"status": "skipped: expected a LAN Single Race"}
        total, cops, humans, opponents = race[5:]
        if shared_rows:
            first_slot = len(shared_rows) + len(self.bot_rows)
            valid_budget = (total, cops) == (first_slot, 0)
            host = shared_rows[0]
            car_ids = tuple(row[15] for row in shared_rows)
        else:
            first_slot = 1
            valid_budget = (humans == 1 and opponents == 0 and cops in (0, LAN_POLICE_COUNT)
                            and 1 + cops <= total <= 1 + cops + LAN_BOT_COUNT)
            host = read_words(handle, config + 0xF8, 21)
            if host is None or host[:3] != (1, 0, 0):
                return {"status": "skipped: expected the local host in slot 0"}
            car_ids = (host[15],)
        if not valid_budget:
            return {"status": "skipped: unexpected roster budget", "total": total,
                    "cops": cops, "humans": humans, "opponents": opponents}
        police_count = PAIRED_POLICE_COUNT if len(shared_rows) == 2 else LAN_POLICE_COUNT
        patrol_count = PAIRED_PATROL_COUNT if len(shared_rows) == 2 else LAN_PATROL_COUNT
        if first_slot + police_count > NATIVE_LAN_VEHICLE_BUDGET:
            return {"status": "skipped: police roster exceeds native slots"}
        host_class = CAR_CLASSES.get(host[15])
        if host_class is None:
            return {"status": "skipped: unknown host car class"}
        police_class = max(2, host_class)
        addresses = tuple(config + 0xF8 + (first_slot + index) * 0x54 for index in range(police_count))
        existing = tuple(read_words(handle, address, 21) for address in addresses)
        if any(row is None for row in existing):
            return {"status": "skipped: unreadable police slots"}
        if cops == police_count and all(
                row[:4] == (0, 0, 1, int(index >= patrol_count)) and row[15] < 64
                for index, row in enumerate(existing)):
            self.police_rows = addresses
            return {"status": "retained the game's police rows", "cop_count": cops,
                    "car_selections": [row[15] for row in existing]}
        if (total, cops) != (first_slot, 0) or any(
                row[:3] != (0, 0, 0) and self.previous_police.get(address) != row
                for address, row in zip(addresses, existing)):
            return {"status": "skipped: a police slot belongs to the game"}
        table = base + AI_PROTOTYPES
        count, = read_words(handle, table + 0xB4, 1) or (0,)
        prototypes = read_words(handle, table, count) if 0 < count <= 45 else ()
        if not any(read_words(handle, pointer, 1) == (base + COP_PROTOTYPE_VTABLE,)
                   for pointer in prototypes or () if pointer):
            return {"status": "skipped: native cop prototype unavailable"}
        setting = read_words(handle, config + 0xE8, 1)
        if setting is None:
            return {"status": "skipped: unreadable native police setting"}
        candidates = POLICE_BY_CLASS[police_class]
        rng = _lan_lineup_random(car_ids, b"police")
        cars = rng.sample(candidates, min(police_count, len(candidates)))
        cars.extend(rng.choice(candidates) for _ in range(police_count - len(cars)))
        roster = b"".join(_native_police_row(car, index, patrol_count) for index, car in enumerate(cars))
        _write_data(handle, addresses[0], roster)
        try:
            _write_data(handle, config + 0xE8, pack("<I", 1))
            _write_data(handle, config + 0xA8, pack("<2I", first_slot + police_count, police_count))
        except OSError:
            _write_data(handle, addresses[0], b"".join(pack("<21I", *row) for row in existing))
            _write_data(handle, config + 0xE8, pack("<I", setting[0]))
            raise
        self.police_rows = addresses
        return {"status": "inserted native AI police", "cop_count": police_count,
                "patrol_count": patrol_count, "reserve_count": police_count - patrol_count,
                "car_selections": cars, "host_class": host_class, "police_class": police_class,
                "previous_kCops": setting[0]}

    def _set_lan_traffic(self, handle, config: int, native_slots: int) -> dict:
        # 0xC8C9A consumes this count before allocating the vehicle list.
        race = read_words(handle, config + 0x94, 10)
        if race is None or race[:2] != (5, 0):
            return {"status": "skipped: expected a LAN Single Race"}
        expected_slots = native_slots + len(self.bot_rows)
        if race[5] != expected_slots:
            return {"status": "skipped: the roster includes another driver"}
        count = min(LAN_TRAFFIC_COUNT, max(0, NATIVE_LAN_VEHICLE_BUDGET - expected_slots))
        _write_data(handle, config + 0xB8, pack("<I", count))
        return {"status": "enabled native traffic", "count": count}

    def _add_lan_bots(self, handle, config: int, native_slots: int, stock_grid: bool = False) -> dict:
        race = read_words(handle, config + 0x94, 8)
        if race is None or race[:2] != (5, 0) or race[7] != 1:
            return {"status": "skipped: expected a one-player LAN Single Race"}
        count = race[5]
        if not native_slots <= count <= native_slots + LAN_BOT_COUNT:
            return {"status": "skipped: unexpected roster size", "slots": count}
        host = read_words(handle, config + 0xF8, 21)
        if host is None or host[:3] != (1, 0, 0):
            return {"status": "skipped: expected the local host in slot 0"}
        host_car = host[15]
        car_class = CAR_CLASSES.get(host_car)
        if car_class is None:
            return {"status": "skipped: unknown host car class"}
        _, cars = _lan_racer_cars((host_car,), LAN_BOT_COUNT)
        grid_indices = STOCK_BOT_GRID if stock_grid else (0,) * LAN_BOT_COUNT
        host_grid = STOCK_HOST_GRID if stock_grid else None
        return self._write_lan_bots(handle, config, native_slots, count, car_class, cars,
                                    grid_indices, host_grid=host_grid, previous_host_grid=host[5]) | {
                                        "player_car_selections": [host_car],
                                    }

    def _write_lan_bots(self, handle, config: int, native_slots: int, count: int, car_class: int,
                        cars: list[int], grid_indices: tuple[int, ...], *,
                        host_grid: int | None = None, previous_host_grid: int = 0) -> dict:
        addresses = tuple(config + 0xF8 + slot * 0x54
                          for slot in range(native_slots, native_slots + len(cars)))
        previous_rows = []
        for slot, address in enumerate(addresses, start=native_slots):
            row = read_words(handle, address, 21)
            if row is None or row[:3] != (0, 0, 0):
                return {"status": "skipped: bot slot belongs to the game", "slot": slot}
            if slot < count and self.previous_bots.get(address) != row:
                return {"status": "skipped: bot slot already in use", "slot": slot}
            previous_rows.append(row)

        roster = b"".join(_native_bot_row(car, number, grid_index)
                          for number, (car, grid_index) in enumerate(zip(cars, grid_indices), 1))
        _write_data(handle, addresses[0], roster)
        try:
            if host_grid is not None:
                _write_data(handle, config + 0xF8 + 0x14, pack("<I", host_grid))
            _write_data(handle, config + 0xA8, pack("<I", native_slots + len(cars)))
        except OSError:
            _write_data(handle, addresses[0], b"".join(pack("<21I", *row) for row in previous_rows))
            if host_grid is not None:
                _write_data(handle, config + 0xF8 + 0x14, pack("<I", previous_host_grid))
            raise
        self.bot_rows = addresses
        return {"status": "inserted native AI racers", "host_class": car_class,
                "car_selections": cars, "grid_indices": grid_indices}

    def _add_shared_lan_bots(self, handle, config: int, world: int, rows: tuple, level: int, *,
                             first_slot: int | None = None) -> dict:
        # A network row can be local on one peer and remote on another.
        # Preserve its native slot, and derive the car lineup from the shared order.
        count = len(rows)
        allowance = _lan_bot_allowance(count)
        if not allowance:
            return {"status": "all racer places are occupied by players", "human_count": count,
                    "bot_count": 0}
        car_ids = tuple(row[15] for row in rows)
        if any(car not in CAR_CLASSES for car in car_ids):
            return {"status": "skipped: unknown car in native roster"}
        used_grid = tuple(sorted({row[5] for row in rows}))
        if not world or used_grid[-1] >= 24:
            return {"status": "skipped: native player grid unavailable"}
        taken = self._stock_grid_positions(handle, world, used_grid)
        if len(taken) != len(used_grid):
            return {"status": "skipped: unreadable native player grid"}
        # The world builder only populates configured racing slots. Group 0 of
        # the loaded level still contains every stock starting position.
        grid_count, = (read_words(handle, level + 0x3C, 1) if level else None) or (0,)
        records, = (read_words(handle, level + 0x54, 1) if level else None) or (0,)
        if not records or not 1 <= grid_count <= 24:
            return {"status": "skipped: track has no stock starting grid"}
        occupied = list(taken.values())
        raw_points = []
        for index in range(grid_count):
            words = read_words(handle, records + index * 0x24, 3)
            if words is None:
                continue
            point = unpack("<3f", pack("<3I", *words))
            if all(map(isfinite, point)) and any(point):
                raw_points.append(point)
        grid = tuple(index for index in range(7, -1, -1) if index not in taken)[:allowance]
        points = []
        for point in reversed(raw_points):
            if all(dist(point, other) >= MIN_START_SEPARATION for other in occupied):
                occupied.append(point)
                points.append(point)
                if len(points) == allowance:
                    break
        if len(grid) != allowance or len(points) != allowance:
            return {"status": "skipped: insufficient distinct starting positions",
                    "human_count": count, "bot_count": 0}
        car_class, cars = _lan_racer_cars(car_ids, allowance)
        if first_slot is None:
            first_slot = count
        addresses = [world + GRID_POSITION_OFFSET + index * 12 for index in grid]
        originals = [read_words(handle, address, 3) for address in addresses]
        if any(words is None for words in originals):
            return {"status": "skipped: unreadable bot grid slots"}
        added = 0
        result = {}
        try:
            for address, point in zip(addresses, points):
                _write_data(handle, address, pack("<3f", *point))
                added += 1
            result = self._write_lan_bots(handle, config, first_slot, first_slot, car_class, cars, grid)
        finally:
            if not self.bot_rows:
                for address, original in zip(addresses[:added], originals[:added]):
                    _write_data(handle, address, pack("<3I", *original))
        return result | {"human_count": count, "bot_count": len(self.bot_rows),
                         "player_car_selections": car_ids,
                         "starting_positions": points if self.bot_rows else []}

    @staticmethod
    def _patch(handle, base: int, patch, on: bool) -> None:
        offset, stock, changed = patch
        size = len(stock)
        actual = C.create_string_buffer(size)
        require(read_process(handle, base + offset, actual, size, None))
        if actual.raw not in (stock, changed):
            return
        _write_data(handle, base + offset, changed if on else stock)
        require(flush_instruction_cache(handle, base + offset, size))

    def _race_type_menu(self, handle, base: int, name: str, context) -> None:
        """Replay the stock Lap Knockout item block once with Be the Cop's text and race kind."""
        if name == "race_type_items_added":
            if not self.race_type_injecting:             # a new dialog
                if self.race_type_page == 0:
                    self.race_type_page = self._install_code(
                        handle, base, RACE_TYPE_SPRINT_CODE, race_type_code) or None
                if self.race_type_page:
                    _write_data(handle, self.race_type_page, pack("<i", -1))
            if self.race_type_injecting:
                # Second pass: the third item exists. Continue to the stock selection code.
                self.race_type_injecting = False
                self._arm(handle, base, RACE_TYPE_ITEMS_NEXT)
            else:
                # The replayed block returns here, so trap this address again for the second pass.
                self.race_type_injecting = True
                self._arm(handle, base, RACE_TYPE_ITEM_TEXT)
                self._arm(handle, base, RACE_TYPE_ITEM_VALUE)
                self._arm(handle, base, RACE_TYPE_ITEMS_ADDED)
                context.eip = base + RACE_TYPE_ITEM_BLOCK
        elif name == "race_type_items_rearm":
            self._arm(handle, base, RACE_TYPE_ITEMS_ADDED)
        elif name == "race_type_item_text" and self.race_type_injecting:
            _write_data(handle, context.esp, pack("<I", BE_THE_COP_TEXT))
        elif name == "race_type_item_value" and self.race_type_injecting:
            _write_data(handle, context.esp + 4, pack("<I", BE_THE_COP_RACE_KIND))

    def _role_native_call(self, handle, base, address, tid, context, routine, this, args, stage):
        """Call a game routine from a probe; it returns to the re-armed probe with the result in eax."""
        frame = context.esp - 4 * (1 + len(args))
        try:
            _write_data(handle, frame, pack(f"<{1 + len(args)}I", address, *args))
        except OSError:
            return context
        self._arm(handle, base, address - base)
        self.role_call = tid, Wow64Context.from_buffer_copy(bytes(context)), stage
        call = Wow64Context.from_buffer_copy(bytes(context))
        call.esp = frame
        call.ecx = this
        call.eip = base + routine
        return call

    def _role_scratch(self, handle) -> int:
        if not self.role_name:
            memory = virtual_alloc(handle, None, 0x1000, 0x3000, 0x04)
            if not memory:
                return 0
            _write_data(handle, memory, ROLE_CONTROL_NAME)
            self.role_name = memory
        return self.role_name

    def _role_items(self, handle) -> dict:
        """Diagnostics: the toggle's item list (+0x138; count +0x148) and each item's value and flags."""
        control = self.role_control
        words = read_words(handle, control + 0x138, 8) if control else None
        if not words:
            return {}
        report = {"list": [hex(w) for w in words]}
        for array in words[1:4]:
            items = read_words(handle, array, 2) if 0x10000 < array < 0x7FFF0000 else None
            if items and all(0x10000 < item < 0x7FFF0000 for item in items):
                report["items"] = [read_words(handle, item + 0x18, 2) for item in items]
                break
        return report

    def _load_whole_ground(self, handle, base: int, track: int) -> dict:
        """Put every compartment's ground mesh of the loading track in the game (see TRACK_LOADED)."""
        self.ground_track, self.ground_parts = 0, []
        if self.ground_page:
            _write_data(handle, self.ground_page, pack("<I", 0))      # never the last track's ground
        game, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        paths, level = (read_words(handle, game + 4, 1), read_words(handle, game + 0x28, 1)) if game else (None, None)
        total, = read_words(handle, track + 4, 1) or (0,)
        if not paths or not level or not 0 < total <= GROUND_MESHES or self.game_dir is None:
            return {"status": "no track", "compartments": total}
        parts = []
        for address in (paths[0] + 0x20C, level[0] + 0x8C):
            text = C.create_string_buffer(261)
            if not read_process(handle, address, text, 260, None):
                return {"status": "no track path"}
            parts.append(text.value.decode("latin-1"))
        folder = self.game_dir / "".join(parts).replace("\\", "/")
        meshes, missing, parts = [], [], []
        for index in range(total):
            number, = read_words(handle, track + 0xA8 + 0x150 * index, 1) or (0xFFFFFFFF,)
            path = folder / f"comp{number:02d}.viv"
            data = viv_file(path.read_bytes(), "mesh.sim") if number < 100 and path.is_file() else None
            if data:
                meshes.append(data)
                parts.append((index, data))
            else:
                missing.append(number)
        if not meshes:
            return {"status": "no meshes", "folder": str(folder)}
        size = sum(len(data) + 15 & ~15 for data in meshes)
        if size > self.ground_size:
            memory = virtual_alloc(handle, None, size, 0x3000, 0x04)
            if not memory:
                return {"status": "no memory", "bytes": size}
            self.ground_data, self.ground_size = memory, size
        blob, table = bytearray(), bytearray()
        for data in meshes:
            fixed, entry = ground_mesh(data, self.ground_data + len(blob))
            blob += fixed + bytes(-len(fixed) % 16)
            table += entry
        _write_data(handle, self.ground_data, bytes(blob))
        if not self.ground_page:
            code = C.create_string_buffer(len(GROUND_MISS_CODE))
            if (not read_process(handle, base + GROUND_MISS, code, len(GROUND_MISS_CODE), None)
                    or code.raw != GROUND_MISS_CODE):
                return {"status": "code differs"}
            page = virtual_alloc(handle, None, 0x1000, 0x3000, 0x40)
            if not page:
                return {"status": "no memory"}
            cave = page + 0x800                       # count at +0, table at +0x10, code at +0x800
            _write_data(handle, cave, ground_cave(cave, base, page, page + 0x10))
            flush_instruction_cache(handle, cave, 0x100)
            jump = b"\xe9" + pack("<i", cave - (base + GROUND_MISS + 5)) + b"\x90\x90"
            _write_data(handle, base + GROUND_MISS, jump)
            flush_instruction_cache(handle, base + GROUND_MISS, len(jump))
            self.ground_page = page
        _write_data(handle, self.ground_page + 0x10, bytes(table))
        _write_data(handle, self.ground_page, pack("<I", len(meshes)))
        self.ground_track, self.ground_parts, self.ground_folder = track, parts, folder
        return {"status": "loaded", "track": folder.name, "compartments": len(meshes), "missing": missing, "bytes": size}

    def _hud_message_setup(self, handle, base: int, context):
        """Hide the HUD message line during a LAN Be the Cop Setup Phase (see HUD_MESSAGE_EVENT)."""
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, network = (read_words(handle, state + 0x48, 1)[0], read_words(handle, state + 0x68, 1)[0]) \
            if state and read_words(handle, state + 0x48, 1) and read_words(handle, state + 0x68, 1) else (0, 0)
        race = read_words(handle, config + 0x94, 2) if config else None
        phase, = (read_words(handle, network + 8, 1) if network else None) or (0,)
        control, event = read_words(handle, context.esp + 4, 2) or (0, 0)
        if race != (5, BE_THE_COP_RACE_KIND):
            return context                  # not Be the Cop: stop until the next lobby
        style, = (read_words(handle, control + GUI_STYLE, 1) if control else None) or (0,)
        if phase & 0xFFFF == 5:
            # The race runs: give the line back to the game and stop watching until the next lobby.
            if control and style & GS_HIDE and self.hud_message_hidden:
                _write_data(handle, control + GUI_STYLE, pack("<I", style & ~GS_HIDE))
            self.hud_message_hidden = False
            return context
        if event != 0x15 or not control:
            # Let the handler run; re-arm its entry from the next instruction (arming the entry
            # here would trap the same instruction again at once).
            self._arm(handle, base, HUD_MESSAGE_NEXT)
            return context
        if not style & GS_HIDE:
            _write_data(handle, control + GUI_STYLE, pack("<I", style | GS_HIDE))
        self.hud_message_hidden = True
        returned, = read_words(handle, context.esp, 1) or (0,)
        if not returned:
            self._arm(handle, base, HUD_MESSAGE_NEXT)
            return context
        self._arm(handle, base, HUD_MESSAGE_EVENT)      # the handler is skipped: eip leaves the entry
        if returned:
            context.eax = 0
            context.esp += 4
            context.eip = returned          # cdecl: the caller pops the arguments
        return context

    def _role_chain_step(self, handle, base, tid, context, first=False):
        """Run the next native call of the list switch, or go back to the dialog's notify."""
        if self.role_chain is None:
            return context
        result = None
        if not first:
            if self.role_call is None or self.role_call[0] != tid:
                return context
            result = context.eax
            self.role_call = None
        try:
            routine, this, args = self.role_chain.send(None if first else result)
        except StopIteration:
            self.role_chain = None
            return self.role_chain_context
        except Exception as error:      # never leave the dialog half-switched without a trace
            self.role_chain = None
            self._quota_log({"probe": "role_switch_error", "error": repr(error)})
            return self.role_chain_context
        saved = self.role_chain_context
        frame = saved.esp - 64 - 4 * (1 + len(args))     # below the notify's own arguments
        _write_data(handle, frame, pack(f"<{1 + len(args)}I", base + ROLE_CHAIN_RETURN, *args))
        self._arm(handle, base, ROLE_CHAIN_RETURN)
        self.role_call = tid, saved, "chain"
        call = Wow64Context.from_buffer_copy(bytes(saved))
        call.esp, call.ecx, call.eip = frame, this, routine
        return call

    def _role_car_names(self, handle, base: int) -> dict:
        names, address = {}, base + CAR_NAMES
        for _ in range(64):
            pair = read_words(handle, address, 2)
            if not pair or pair[1] == 0xFFFFFFFF:
                break
            names.setdefault(pair[1], pair[0])
            address += 8
        return names

    def _role_switch(self, handle, base: int, dialog: int):
        """Generator of native calls: refill the car list for the toggle's role."""
        value = yield base + TOGGLE_VALUE, self.role_control, ()
        role = ROLE_POLICE if value == ROLE_POLICE else ROLE_RACER
        car_list, = read_words(handle, dialog + DIALOG_CAR_LIST, 1) or (0,)
        if not car_list or role == self.role_shown:
            self._quota_log({"probe": "role_switch", "role": role, "skipped": True, "car_list": hex(car_list)})
            return
        items = car_list + CAR_LIST_ITEMS
        vtable, = read_words(handle, items, 1) or (0,)
        clear, add, get, select = read_words(handle, vtable + 4, 1)[0], *read_words(handle, vtable + 0x20, 3)
        if self.role_racer_ids is None:
            count, = read_words(handle, items + 0x10, 1) or (0,)
            ids = []
            for index in range(min(count, 32)):
                item = yield get, items, (index, 0)
                car, = (read_words(handle, item + 0x18, 1) if item else None) or (None,)
                if car is not None:
                    ids.append(car)
            self.role_racer_ids = ids
        names = self._role_car_names(handle, base)
        scratch = self._role_scratch(handle)
        item_buffer = scratch + 0x100
        if role == ROLE_POLICE:
            cars = role_police_cars(self.role_racer_ids)
            entries = []
            for index, car in enumerate(cars):
                text = C.create_string_buffer(64)
                read_process(handle, names.get(car, 0), text, 63, None)
                label = b"Police " + text.value[:48] + b"\0"
                _write_data(handle, scratch + 0x200 + index * 0x40, label)
                entries.append((scratch + 0x200 + index * 0x40, car))
        else:
            entries = [(names.get(car, 0), car) for car in self.role_racer_ids]
        yield clear, items, ()
        for name, car in entries:
            yield base + CAR_ITEM_NEW, item_buffer, (name, car)
            yield add, items, (item_buffer,)
        if entries:
            yield select, items, (0, 1)
            yield base + GUI_NOTIFY, car_list, (0x44, 0, 0)
        self.role_shown = role
        self._quota_log({"probe": "role_switch", "role": "police" if role == ROLE_POLICE else "racer",
                         "cars": [car for _, car in entries], "list_vtable": hex(vtable)})

    def _role_dialog(self, handle, base: int, name: str, tid: int, context):
        """Racer / Police toggle in the LAN Choose Car dialog (see ROLE_GUI_SECTION)."""
        returned = None
        if name == "role_chain_return":
            return self._role_chain_step(handle, base, tid, context)
        if name == "role_notify":
            self._arm(handle, base, CHOOSECAR_NOTIFY_NEXT)
            words = read_words(handle, context.esp + 4, 2) or (0, 0)
            car_list = read_words(handle, context.ecx + DIALOG_CAR_LIST, 1)
            # The last dialog's toggle is gone: this one's car list may have its address now.
            if (self.role_control and words == (self.role_control, 0x44) and car_list != (self.role_control,)
                    and self.role_chain is None):
                self.role_chain = self._role_switch(handle, base, context.ecx)
                self.role_chain_context = Wow64Context.from_buffer_copy(bytes(context))
                return self._role_chain_step(handle, base, tid, context, first=True)
            return context
        if name == "role_notify_rearm":
            self._arm(handle, base, CHOOSECAR_NOTIFY)
            return context
        if self.role_call is not None and self.role_call[0] == tid and name in ("role_dialog_end", "role_select"):
            _, saved, stage = self.role_call
            self.role_call = None
            returned, result = stage, context.eax
            context = saved
        if name == "role_dialog_end":
            dialog = context.edi
            if returned == "find":
                self.role_control = result
                self._quota_log({"probe": "role_toggle", "control": hex(result)})
                if not result:
                    self._arm(handle, base, CHOOSECAR_END_NEXT)
                    return context
                # A new dialog: the game has just listed the cars of the host's class. Filling the toggle selects its
                # first item, and the last dialog's role and cars must not come back into this list with it.
                self.role_racer_ids, self.role_shown = None, ROLE_RACER
                self.role_transmission, = read_words(handle, dialog + DIALOG_TRANSMISSION, 1) or (0,)
                _write_data(handle, dialog + DIALOG_TRANSMISSION, pack("<I", result))
                for offset in (ROLE_TEXT_FIRST, ROLE_VALUE_FIRST, ROLE_TEXT_SECOND, ROLE_VALUE_SECOND,
                               CHOOSECAR_END):
                    self._arm(handle, base, offset)
                self.role_filling = True
                context.esi = 0
                context.eip = base + CHOOSECAR_BLOCK            # replay the item block on the toggle
                return context
            if self.role_filling:
                # Second pass done: give the transmission toggle back and show the role toggle.
                self.role_filling = False
                _write_data(handle, dialog + DIALOG_TRANSMISSION, pack("<I", self.role_transmission))
                style, = read_words(handle, self.role_control + GUI_STYLE, 1) or (0,)
                _write_data(handle, self.role_control + GUI_STYLE, pack("<I", style & ~GS_HIDE))
                self._quota_log({"probe": "role_filled", **self._role_items(handle)})
                self._arm(handle, base, CHOOSECAR_NOTIFY)
                self._arm(handle, base, CHOOSECAR_END_NEXT)
                return context
            name_address = self._role_scratch(handle)
            if not name_address:
                self._arm(handle, base, CHOOSECAR_END_NEXT)
                return context
            return self._role_native_call(handle, base, base + CHOOSECAR_END, tid, context,
                                          GUI_FIND_CONTROL, dialog, (name_address,), "find")
        if name == "role_dialog_rearm":
            self._arm(handle, base, CHOOSECAR_END)
        elif name == "role_text_first" and self.role_filling:
            _write_data(handle, context.esp, pack("<I", ROLE_TEXTS[ROLE_RACER]))
        elif name == "role_value_first" and self.role_filling:
            _write_data(handle, context.esp, pack("<I", ROLE_RACER))
        elif name == "role_text_second" and self.role_filling:
            _write_data(handle, context.esp, pack("<I", ROLE_TEXTS[ROLE_POLICE]))
        elif name == "role_value_second" and self.role_filling:
            _write_data(handle, context.esp, pack("<I", ROLE_POLICE))
        elif name == "role_select":
            if returned == "value":
                car, = read_words(handle, context.ebp - 0x54, 1) or (None,)
                sent = car
                if result == ROLE_POLICE:
                    if car is not None and self.role_racer_ids:
                        sent = quota_sent_car(car, self.role_racer_ids)
                        _write_data(handle, context.ebp - 0x54, pack("<I", sent))
                    _write_data(handle, context.ebp - 0x50, pack("<I", PLAYER_POLICE_SKIN))
                self._quota_log({"probe": "role_choice", "role": "police" if result == ROLE_POLICE else "racer",
                                 "value": result, "car": car, "sent": sent, "class": self._car_class_option(handle, base),
                                 **self._role_items(handle)})
                self._arm(handle, base, CHOOSECAR_SELECT_NEXT)
                return context
            if not self.role_control:
                self._arm(handle, base, CHOOSECAR_SELECT_NEXT)
                return context
            return self._role_native_call(handle, base, base + CHOOSECAR_SELECT, tid, context,
                                          TOGGLE_VALUE, self.role_control, (), "value")
        elif name == "role_select_rearm":
            self._arm(handle, base, CHOOSECAR_SELECT)
        elif name == "role_refused":
            self._quota_log({"probe": "role_refused", **self._refused_car(handle, base, context)})
            self._arm(handle, base, CAR_REFUSED_NEXT)
        elif name == "role_refused_rearm":
            self._arm(handle, base, CAR_REFUSED)
        return context

    def _car_class_option(self, handle, base: int):
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, = (read_words(handle, state + 0x48, 1) if state else None) or (0,)
        value, = (read_words(handle, config + RACE_OPTION_VALUES + 4 * CAR_CLASS_OPTION, 1) if config else None) or (0,)
        option, = (read_words(handle, value, 1) if value else None) or (None,)
        return option

    def _refused_car(self, handle, base: int, context) -> dict:
        """Everything the host's rule (VA 0x4F4AB1-0x4F4B2B) looks at, for the log."""
        car, skin = read_words(handle, context.esi + 0x40, 2) or (None, None)
        lock, = read_words(handle, context.ebp + 0xC, 1) or (None,)
        player, = read_words(handle, context.ebp - 0x50, 1) or (None,)
        server, = read_words(handle, context.ebp - 0x10, 1) or (0,)
        phase, = (read_words(handle, server + 0xC, 1) if server else None) or (None,)
        return {"car": car, "skin": skin, "car_class": CAR_CLASSES.get(car),
                "class": self._car_class_option(handle, base), "player_found": bool(player),
                "lock_taken": bool(lock), "phase": None if phase is None else phase & 0xFFFF}

    def _arm(self, handle, base: int, offset: int) -> None:
        if offset == GRID_COMPLETE:
            probe = (b"\x8a", "grid_complete")
        elif offset in VEHICLE_PROBES:
            probe = VEHICLE_PROBES[offset]
        elif offset in NETSTATS_PROBES:
            probe = NETSTATS_PROBES[offset]
        elif offset in LAN_OBSERVER_PROBES:
            probe = LAN_OBSERVER_PROBES[offset]
        else:
            probe = PROBES[offset]
        address = base + offset
        if address in self.armed:
            return
        if address not in self.checked_probes:
            actual = C.create_string_buffer(1)
            require(read_process(handle, address, actual, 1, None))
            if actual.raw != probe[0]:
                raise ValueError(f"runtime opcode mismatch at RVA 0x{offset:X}")
            self.checked_probes.add(address)
        self.armed[address] = probe
        _write_byte(handle, address, b"\xcc")

    def _netstats_bot_names(self, handle, base: int, screen: int) -> tuple[bytes, ...]:
        if read_words(handle, screen, 1) != (base + NETSTATS_VTABLE,):
            return ()
        list_view, = read_words(handle, screen + 0x150, 1) or (0,)
        state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
        config, = (read_words(handle, state + 0x48, 1) if state else None) or (0,)
        if not list_view or not config or read_words(handle, config + 0x94, 2) != (5, 0):
            return ()
        count, = read_words(handle, config + 0xA8, 1) or (0,)
        if not 1 <= count <= 24:
            return ()

        names = []
        for address, (name, car) in self.netstats_bots.items():
            slot, remainder = divmod(address - (config + 0xF8), 0x54)
            if remainder or not 1 <= slot < count:
                continue
            row = read_words(handle, address, 21)
            if row and row[:3] == (0, 0, 0) and row[15] == car:
                names.append(name)
        now = monotonic()
        names.append(self._sync_status(now).encode("ascii"))
        names.extend(label for label, expires in self.sync_notices if now < expires)
        return tuple(names)

    def _netstats_context(self, handle, base: int, address: int, tid: int,
                          context: Wow64Context) -> Wow64Context:
        offset = address - base
        if offset not in NETSTATS_LIST_ENDS:
            self._arm(handle, base, offset - NETSTATS_NEXT_INSTRUCTION)
            return context

        suspended = self.netstats_call
        if suspended is not None:
            suspended_tid, suspended_address, original, remaining, drawn = suspended
            if (tid, address) != (suspended_tid, suspended_address):
                self._arm(handle, base, offset + NETSTATS_NEXT_INSTRUCTION)
                return context
            self.netstats_call = None
        else:
            original = context
            remaining = iter(self._netstats_bot_names(handle, base, original.esi))
            drawn = 0

        name = next(remaining, None)
        if name is not None:
            frame, data = _netstats_row_frame(original.esp, address, original.esi, name)
            try:
                _write_data(handle, frame, data)
            except OSError:
                # If scratch stack space is unavailable, resume the stock list.
                pass
            else:
                self._arm(handle, base, offset)
                self.netstats_call = (tid, address, original, remaining,
                                      drawn + int(name.startswith(b"LAN AI ")))
                call = Wow64Context.from_buffer_copy(bytes(original))
                call.eip = base + NETSTATS_RENDER_ROW
                call.esp = frame
                call.ecx = 0
                return call

        # Rearm after the restored MOV has actually executed.
        self._arm(handle, base, offset + NETSTATS_NEXT_INSTRUCTION)
        if not self.netstats_logged:
            self.netstats_logged = True
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "netstats_list_end", "bot_rows_rendered": drawn}) + "\n")
        return original

    def restore(self, handle) -> None:
        self._close_sync()
        while self.armed:
            address, (original, _) = self.armed.popitem()
            _write_byte(handle, address, original)

    def observe(self, event, handle, base: int) -> None:
        """Handle one stop of the game, and keep count of what the stops cost (see _log_frame_cost)."""
        armed = (self.armed.get(event.data.exception.record.address)
                 if self.quota_race and event.code == EXCEPTION else None)
        started = monotonic()
        memory.start()
        try:
            self._observe(event, handle, base)
        finally:
            memory.stop()
            if armed is not None:
                ended = monotonic()
                cost = self.frame_costs.setdefault(armed[1], [0, 0.0])
                cost[0] += 1
                cost[1] += ended - started
                self.this_frame[armed[1]] = self.this_frame.get(armed[1], 0.0) + ended - started
                if self.frame_passed:
                    self._log_frame_cost(ended)
            self.frame_passed = False

    def _part(self, name: str, started: float) -> float:
        """Book the time since started under a part of the tick; the time now."""
        now = monotonic()
        self.tick_parts[name] = self.tick_parts.get(name, 0.0) + now - started
        return now

    def _log_frame_cost(self, now: float) -> None:
        """Every ten seconds of a race: pictures a second, the longest waits and the mod's share of the time."""
        gap = now - self.last_frame if self.last_frame is not None else None
        self.last_frame = now
        inside, self.this_frame = self.this_frame, {}
        if self.frame_costs_at is None or gap is None or gap > 5:          # a new race
            self.frame_costs_at, self.frame_costs, self.frame_gaps, self.tick_parts = now, {}, [], {}
            self.longest_frame = 0.0, {}
            self._count_from_here()
            return
        self.frame_gaps.append(gap)
        if gap > self.longest_frame[0]:
            self.longest_frame = gap, inside
        seconds = now - self.frame_costs_at
        if seconds < FRAME_COST_SECONDS:
            return
        gaps = sorted(self.frame_gaps)
        top = sorted(self.frame_costs.items(), key=lambda row: -row[1][1])[:6]
        self._quota_log({
            "probe": "lan_frame_cost", "frames_per_second": round(len(gaps) / seconds, 1),
            "middle_ms": round(gaps[len(gaps) // 2] * 1000, 1), "longest_ms": round(gaps[-1] * 1000, 1),
            "mod_in_longest": {name: round(cost * 1000, 1) for name, cost in self.longest_frame[1].items()
                               if cost >= 0.0005},
            "worst_1_percent_ms": round(gaps[-1 - len(gaps) // 100] * 1000, 1),
            "over_50_ms": sum(gap > 0.05 for gap in gaps),
            "mod_percent": round(sum(cost for _, cost in self.frame_costs.values()) / seconds * 100, 1),
            "stops_per_second": round(sum(count for count, _ in self.frame_costs.values()) / seconds),
            "top": {name: [round(count / seconds), round(cost / seconds * 1000, 1)] for name, (count, cost) in top},
            "tick_parts": {name: round(cost / seconds * 1000, 1) for name, cost in self.tick_parts.items()
                           if not name.startswith("rule:")},
            "rules": {name[5:]: round(cost / seconds * 1000, 1) for name, cost in sorted(
                self.tick_parts.items(), key=lambda row: -row[1]) if name.startswith("rule:")},
            "rules_every_ms": round(self.quota_slow_gap * 1000),
            # Microseconds for one call into the game's memory, and the share of the time this program really computed.
            "read_us": round(memory.read_seconds / max(1, memory.reads) * 1e6, 1),
            "write_us": round(memory.write_seconds / max(1, memory.writes) * 1e6, 1),
            "writes_per_frame": round(memory.writes / len(gaps), 1),
            "cpu_percent": round((process_time() - self.frame_cpu) / seconds * 100, 1),
            "pages_per_frame": round(memory.reads / len(gaps), 1)})
        self._count_from_here()
        self.frame_costs_at, self.frame_costs, self.frame_gaps, self.tick_parts = now, {}, [], {}
        self.longest_frame = 0.0, {}

    def _count_from_here(self) -> None:
        memory.reads = memory.writes = 0
        memory.read_seconds = memory.write_seconds = 0.0
        self.frame_cpu = process_time()

    def _observe(self, event, handle, base: int) -> None:
        if event.code == EXIT_PROCESS:
            self._close_sync()
            return
        if event.code == CREATE_PROCESS:
            self.game_pid = event.pid
            if self.game_dir is not None and self.sync_settings:
                speech = [path for path in (self.game_dir / "audio" / "speech").glob("*/*")
                          if path.name.casefold() in POLICE_ARCHIVES]
                Thread(target=read_through, args=(speech,), name="speech", daemon=True).start()
            for offset in PROBES:
                self._arm(handle, base, offset)
            if self.lan_setup_10s:
                self._arm(handle, base, LAN_SETUP_TIMER)
                self._arm(handle, base, LAN_SERVER_DEFAULTS)
            if (self.native_lan_traffic or self.native_lan_bot or self.native_lan_police or self.lan_be_the_cop
                    or self.lan_be_the_cop_menu):
                self._arm(handle, base, VEHICLE_BUDGET)
            if self.native_lan_bot:
                self._arm(handle, base, WORLD_GRID_BUILD)
                self._arm(handle, base, LAN_NETWORK_ROSTER)
                self._arm(handle, base, LAN_OBSERVER_EMPTY_GRID)
                self._arm(handle, base, LAN_OBSERVER_DUMMY_ROW)
            if self.native_lan_bot or self.native_lan_police:
                self._arm(handle, base, LAN_AI_TUNE)
            if self.lan_be_the_cop_menu:
                self._arm(handle, base, RACE_TYPE_ITEMS_ADDED)
                self._arm(handle, base, CHOOSECAR_END)
                self._arm(handle, base, CHOOSECAR_SELECT)
                self._arm(handle, base, CAR_REFUSED)
                self._arm(handle, base, HUD_MESSAGE_EVENT)
                self._arm(handle, base, TRACK_LOADED)
            return

        if event.code != EXCEPTION:
            return
        record = event.data.exception.record
        address = record.address
        if record.code not in BREAKPOINTS or address not in self.armed:
            return
        original, name = self.armed[address]
        thread = require(open_thread(0x18, False, event.tid))
        context = Wow64Context()
        netstats_probe = address - base in NETSTATS_PROBES
        observer_probe = address - base in LAN_OBSERVER_PROBES
        pending_finish = ()
        context.flags = X86_REGISTERS_WITH_FPU if netstats_probe or observer_probe else X86_REGISTERS
        try:
            require(get_context(thread, C.byref(context)))
            every_frame = address - base in (LAN_CLIENT_TICK, SET_ACTOR_ENABLED, *VEHICLE_RENDER_CALLS)
            if not every_frame:                         # those stay: see _step_over
                _write_byte(handle, address, original)
                del self.armed[address]
            context.eip = address
            if name == "cop_busted_hud" and monotonic() < self.cop_notice_until:
                # Supply the widget's display condition for this callback only.
                context.eax |= 1
                context.eip = base + COP_BUSTED_HUD_TEST
                self._arm(handle, base, COP_BUSTED_HUD)
                if not self.cop_hud_seen:
                    self.cop_hud_seen = True
                    with self.report.open("a", encoding="utf-8") as file:
                        file.write(json.dumps({"probe": "lan_quota_busted_text"} if self.quota_race else
                                              {"probe": "lan_manual_arrest_hud",
                                               "suspect_slot": SUSPECT_SLOT}) + "\n")
            elif name == "cop_remote_audio" and self.cop_audio_actor:
                channel, = read_words(handle, context.edi + 0xC, 1) or (None,)
                if channel is not None:
                    # Preserve the type-3 comparison for other audio candidates.
                    siren = context.edx == self.cop_audio_actor or context.eflags & 0x40
                    context.ebx = channel
                    context.eip = base + (COP_REMOTE_SIREN_PATH if siren else COP_REMOTE_HORN_PATH)
                    self._arm(handle, base, COP_REMOTE_AUDIO)
            if (name == "spawn_native_ai" and self.quota_race and QUOTA_SPEEDERS_RACE
                    and context.esi in self.bot_rows):
                # Build a stock racer instead of a Quota perp (see QUOTA_SPEEDERS_RACE).
                _write_data(handle, context.esp + 0xC, b"\0")
            native_ai_branch = name == "ai_grid_entry" and context.esi in self.bot_rows
            if native_ai_branch:
                context.eip = base + 0x0C8E57
            if name == "replica_vehicle_render" and self.vehicle_render_poses:
                self._after_vehicle_step(handle, base)
            if name == "native_patrol_seed_point":
                self._use_patrol_seed(handle, base, event.tid, context)
            if name == "police_replica_pool":
                end, _, mode = POLICE_POOL_SELECTORS[address - base]
                self._arm(handle, base, end)
                if self.paired_pursuit and self.foreign_patrols and context.ecx == base + POLICE_MANAGER:
                    selection = self._local_police_selection(handle, base, mode)
                    if selection is not None:
                        context.eax = selection
                        context.eip = base + end
            elif name == "police_replica_pool_return":
                if self.paired_pursuit:
                    self._arm(handle, base, POLICE_SELECTOR_REARMS[address - base])
            if name in ("police_replica_place", "police_replica_enable"):
                placing = name == "police_replica_place"
                end = PLACE_POLICE_RETURN if placing else SET_ACTOR_ENABLED_RETURN
                if placing:
                    self._arm(handle, base, end)
                arguments = read_words(handle, context.esp, 2)
                foreign = context.ecx in self.foreign_patrols
                replica = (context.ecx in self.remote_patrols.values()
                           or context.ecx in self.remote_helicopters.values())
                # The mod's own calls come from the tick, or from inside the helicopter's routine.
                own = (base + LAN_CLIENT_TICK, base + HELICOPTER_ENABLE_INNER)[:1 + (self.hazard_call is not None)]
                if (arguments and arguments[0] not in own
                        and (foreign or (replica and (placing or not arguments[1] & 0xFF)))):
                    context.eip = base + end
            elif name == "police_replica_place_return":
                self._arm(handle, base, PLACE_ROADBLOCK_CAR)
            if name == "lan_race_end_check" and self.quota_race:
                pending_finish = () if self.quota_end_allowed else (
                    self._quota_still_racing(handle, base, context.ecx) or (UNKNOWN_PLAYER,))
                if pending_finish:
                    self._arm(handle, base, LAN_RACE_END_RETURN)
                    context.eip = base + LAN_RACE_END_RETURN
            elif name == "lan_race_end_check":
                pending_finish = self._pending_lan_finish(handle, base, context.ecx, context.edi)
                if pending_finish:
                    self._arm(handle, base, LAN_RACE_END_RETURN)
                    context.eip = base + LAN_RACE_END_RETURN
            if name == "flat_tire_effect":
                self._capture_flat_tire_effect(handle, base, context)
            if name == "spike_tire_contact" and self.sync is not None:
                self._capture_spike_contact(handle, base, context)
            if name == "police_radio_channel":
                self._service_radio_channel(handle, base, context)
            if name == "police_radio_sample" and self.sync is not None:
                self._radio_sample_context(handle, base, event.tid, context)
            if name == "native_projectile_local_launch" and self.sync is not None:
                self._arm(handle, base, PROJECTILE_LOCAL_RETURN)
                received = self.sync.last_received
                if received is not None and monotonic() - received < SESSION_TIMEOUT:
                    context.eip = base + PROJECTILE_LOCAL_RETURN
            if name.startswith("race_type_"):
                self._race_type_menu(handle, base, name, context)
            if name.startswith("role_"):
                context = self._role_dialog(handle, base, name, event.tid, context)
            if name == "ground_track_loaded":
                self._arm(handle, base, TRACK_LOADED_NEXT)
                try:
                    ground = self._load_whole_ground(handle, base, context.esi)
                except (OSError, ValueError, IndexError, StructError) as error:
                    ground = {"status": "failed", "error": repr(error)}
                self._quota_log({"probe": "whole_map_ground", **ground})
            elif name == "ground_track_rearm":
                self._arm(handle, base, TRACK_LOADED)
            if name == "hud_message_setup":
                context = self._hud_message_setup(handle, base, context)
            elif name == "hud_message_rearm":
                self._arm(handle, base, HUD_MESSAGE_EVENT)
            quota_lap = None
            if name == "quota_start_grid" and self.quota_race and self.quota_grid_config and self.quota_grid_pass == 0:
                # A normal race start for the racers: hide the human police flags from the builder.
                self.quota_grid_world = context.ecx
                self.quota_grid_pass = 1
                for slot in sorted(self.quota_police_slots):
                    row = self.quota_grid_config + 0xF8 + slot * 0x54
                    human, _, police = read_words(handle, row, 3) or (0, 0, 0)
                    if human and police:
                        _write_data(handle, row + 8, pack("<I", 0))
                        self.quota_grid_flags.append((row + 8, police))
                for offset in START_GRID_RETURNS:
                    self._arm(handle, base, offset)
            elif name == "quota_start_grid_done":
                for address_8, police in self.quota_grid_flags:
                    _write_data(handle, address_8, pack("<I", police))
                self.quota_grid_flags = []
                if self.quota_grid_pass == 1 and self.quota_grid_world:
                    # The police drivers wait QUOTA_POLICE_LEAD ahead of the leading racer.
                    starts = self._quota_police_starts(handle, base, self.quota_grid_world)
                    for grid, (position, matrix) in starts.items():
                        _write_data(handle, self.quota_grid_world + GRID_POSITION_OFFSET + grid * 12, position)
                        _write_data(handle, self.quota_grid_world + GRID_MATRIX_OFFSET + grid * 36, matrix)
                    self._quota_log({"probe": "lan_quota_police_starts", "positions": {
                        str(grid): [round(v, 1) for v in unpack("<3f", position)]
                        for grid, (position, _) in starts.items()},
                        "patrols": {str(slot): [round(v, 1) for v in pose[:3]]
                                    for slot, pose in self.quota_patrol_targets.items()}})
                self.quota_grid_pass = 2
            if name == "quota_lap" and self.quota_race:
                quota_lap = read_words(handle, context.esp + 4, 2)
                if quota_lap:
                    self.quota_laps[quota_lap[0]] = quota_lap[1]
                if quota_lap and quota_lap[0] in self.quota_speeder_slots:
                    context.eip = base + LAN_LAP_CALLBACK   # count the speeder's lap and finish
                    if self._quota_lap_finishes(handle, base, quota_lap[1]):
                        self.quota_finished.add(quota_lap[0])
            quota_bust_args = None
            if name == "quota_bust":
                quota_bust_args = self._bust_with_a_cop(handle, context.esp + 4,
                                                        read_words(handle, context.esp + 4, 3))
                if (quota_bust_args is not None and not self.quota_replaying
                        and self._foreign_cop(quota_bust_args[0])):
                    # The copy of another PC's police car: that PC says whom its car arrests.
                    context.eip, = read_words(handle, context.esp, 1)
                    context.esp += 16                   # ret 0xC
                    self._arm(handle, base, QUOTA_BUST_HANDLER)
                    self._quota_log({"probe": "lan_quota_copy_bust", "police_slot": quota_bust_args[0],
                                     "suspect_slot": quota_bust_args[1]})
                    quota_bust_args = None
                else:
                    self._arm(handle, base, QUOTA_BUST_NEXT)
            elif name == "quota_bust_rearm":
                self._arm(handle, base, QUOTA_BUST_HANDLER)
            if netstats_probe:
                context = self._netstats_context(handle, base, address, event.tid, context)
            elif observer_probe:
                context = self._lan_observer_context(handle, base, address, event.tid, context)
            if every_frame:
                self._step_over(handle, base, address, context)
            require(set_context(thread, C.byref(context)))
        finally:
            close(thread)

        if (netstats_probe or observer_probe or name == "native_patrol_seed_point"
                or name in ("race_type_item_text", "race_type_item_value", "race_type_items_rearm",
                            "quota_start_grid", "quota_start_grid_done")
                or name.startswith(("police_replica_", "replica_vehicle_render", "cop_", "role_", "hud_", "ground_"))):
            return
        if name == "race_type_items_added":
            if self.race_type_injecting:
                return
            with self.report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "lan_race_type_menu", "rva": f"0x{address - base:X}",
                                       "added": {"text": f"0x{BE_THE_COP_TEXT:X}",
                                                 "race_kind": BE_THE_COP_RACE_KIND}}) + "\n")
            return

        payload = {"probe": name, "rva": f"0x{address - base:X}"}
        if name == "quota_bust_rearm":
            return
        if name == "quota_lap":
            if quota_lap and quota_lap[0] in self.quota_speeder_slots:
                payload.update(slot=quota_lap[0], lap=quota_lap[1])
                with self.report.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(payload) + "\n")
            return
        if name == "quota_bust":
            if quota_bust_args is not None and not self.quota_replaying:
                police, suspect, _ = (unpack("<i", pack("<I", word))[0] for word in quota_bust_args)
                if suspect in self.quota_busted:          # everybody knows
                    return
                if 0 <= suspect < 24:
                    self.quota_busted.add(suspect)
                    if suspect in self.quota_speeder_slots and (self.sync is None or self.sync.hosting):
                        self.quota_eliminate.append((police, suspect))
                target = quota_target(police, suspect)
                payload.update(police_slot=police, suspect_slot=suspect, synced=False)
                self.quota_rest[police] = monotonic() + QUOTA_AI_REST_SECONDS
                if self.sync is not None and target is not None:
                    self.quota_applied.add((QUOTA_BUST, target))
                    event = self.sync.report_cop_event(QUOTA_BUST, target, monotonic())
                    if event is not None:
                        self._display_sync_event(event, monotonic())
                    payload["synced"] = True
                with self.report.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(payload) + "\n")
            return
        if name == "lan_race_end_rearm":
            self._arm(handle, base, LAN_RACE_END_CHECK)
            return
        if name == "lan_race_end_check":
            if pending_finish and pending_finish == self.last_pending_finish:
                return
            self.last_pending_finish = pending_finish
            payload.update(deferred=bool(pending_finish), still_racing=list(pending_finish))
        elif name == "lan_setup_timer":
            # The active host reads both deadlines from this same server object. 0: no limit on the
            # whole setup phase, which would start the race while a player still picks a car.
            _write_data(handle, context.esi + 0xA0, pack("<2I", 0, self.lan_setup_ms))
            if self.lan_setup_logged == self.lan_setup_ms:
                self._arm(handle, base, LAN_SERVER_DEFAULTS)
                self._arm(handle, base, LAN_CONNECTED_COUNT)
                return
            self.lan_setup_logged = self.lan_setup_ms
            payload.update(max_setup_ms=0, countdown_ms=self.lan_setup_ms)
            self._arm(handle, base, LAN_CONNECTED_COUNT)
            self._arm(handle, base, LAN_SERVER_DEFAULTS)
            if self.native_lan_bot:
                self._arm(handle, base, WORLD_GRID_BUILD)
                self._arm(handle, base, LAN_CONNECTED_COUNT)
                self._arm(handle, base, LAN_NETWORK_ROSTER)
        elif name == "lan_server_defaults":
            if self.lan_be_the_cop_menu:
                self._arm(handle, base, HUD_MESSAGE_EVENT)     # the next Setup Phase
            self.lan_setup_ms, self.lan_setup_logged = LAN_SETUP_MILLISECONDS, None
            self.lan_setup_players = None
            self._arm(handle, base, LAN_SETUP_TIMER)
        elif name == "lan_ai_tune":
            payload.update(self._set_advanced_difficulty(handle, base))
        elif name == "lan_connected_count":
            ready, = read_words(handle, context.ebp - 0x38, 1) or (0,)
            connected = context.eax
            if 1 <= connected <= LAN_MAX_HUMANS and 0 <= ready <= connected:
                payload.update(connected_players=connected, ready_players=ready,
                               bot_slots_available=_lan_bot_allowance(connected))
                if connected > 1 and ready < connected:
                    self.lan_setup_ms = LAN_SHARED_SETUP_MILLISECONDS
                    _write_data(handle, context.esi + 0xA0, pack("<2I", 0, LAN_SHARED_SETUP_MILLISECONDS))
                    payload["selection_window_ms"] = LAN_SHARED_SETUP_MILLISECONDS
                # Looked at again every server step: a player may join while the countdown runs.
                self._arm(handle, base, LAN_SETUP_TIMER)
                if self.lan_setup_players == (connected, ready):
                    return
                self.lan_setup_players = connected, ready
        elif name == "lan_network_roster":
            race = read_words(handle, context.eax + 0x94, 8)
            if race is not None and race[:2] == (5, 0):
                payload.update(native_roster_slots=race[5], native_human_slots=race[7])
        elif name == "lan_observer_dummy_row":
            slot, = read_words(handle, context.edi + 4, 1) or (0xFFFFFFFF,)
            payload.update(slot=slot)
        elif name == "race_factory":
            words = read_words(handle, context.esp, 5)
            if words is not None:
                caller, race_type, subtype, _, flags = words
                payload.update(caller_rva=f"0x{caller - base:X}", race_type=race_type,
                               subtype=subtype, flags=f"0x{flags:X}")
                if self.native_lan_bot and (race_type, subtype) == (0, 5):
                    self._arm(handle, base, WORLD_GRID_BUILD)
                if (self.native_lan_bot or self.native_lan_police) and (race_type, subtype) == (0, 5):
                    self._arm(handle, base, LAN_AI_TUNE)
        elif name == "world_grid_build":
            state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
            world, config = (read_words(handle, state + 0x44, 2) if state else None) or (0, 0)
            if (world and world == context.ecx and config and not self.prepared_grid
                    and read_words(handle, config + 0x94, 2) == (5, 0)
                    and read_words(handle, config + 0xA8, 4) == (1, 0, 1, 0)):
                level, = read_words(handle, state + 0x18, 1) or (0,)
                grid_count, = (read_words(handle, level + 0x3C, 1) if level else None) or (0,)
                if grid_count >= 8:
                    old_index, = read_words(handle, config + 0xF8 + 0x14, 1) or (0,)
                    police = self._add_lan_police(handle, base, config) if self.native_lan_police else {}
                    slots = 1 + police.get("cop_count", 0)
                    if not self.native_lan_police or slots == 1 + LAN_POLICE_COUNT:
                        bots = self._add_lan_bots(handle, config, slots, stock_grid=True)
                        if bots.get("car_selections"):
                            self.prepared_grid = (config, world, old_index, police, bots)
                        payload.update(stock_grid_count=grid_count, native_lan_bot=bots)
                    if police:
                        payload["native_lan_police"] = police
        elif name == "grid_roster":
            count, = read_words(handle, context.ebx + 0xA8, 1) or (0,)
            payload["declared_slots"] = count
            if context.edi == 0 and 0 < count <= 24:
                payload["rows"] = [_grid_row(handle, context.eax + slot * 0x54)
                                   for slot in range(count)]
            if (self.native_lan_traffic or self.native_lan_bot or self.native_lan_police or self.lan_be_the_cop
                    or self.lan_be_the_cop_menu):
                self._arm(handle, base, GRID_COMPLETE)
            if self.native_lan_bot or (self.lan_be_the_cop_menu and self.bot_rows):
                for offset in GRID_PROBES:
                    self._arm(handle, base, offset)
        elif name == "grid_complete":
            if self.quota_config:
                payload["native_be_the_cop_support"] = self._set_quota_support(handle, base, self.quota_config)
                self.quota_config = 0
                self._arm(handle, base, QUOTA_BUST_HANDLER)
                self._arm(handle, base, LAN_RACE_END_CHECK)
                self._arm(handle, base, LAN_CLIENT_TICK)
                if self.quota_patrol_slots:
                    self.patrol_seed_points = {}
                    self.patrol_seed_at = 0.0
                    self._arm(handle, base, LAN_CLIENT_TICK)
                    payload["native_be_the_cop_patrols"] = sorted(self.quota_patrol_slots)
            self.previous_bots = {address: row for address in self.bot_rows
                                  if (row := read_words(handle, address, 21)) is not None}
            self.netstats_bots = {
                address: (f"LAN AI {number}".encode("ascii"), self.previous_bots[address][15])
                for number, address in enumerate(self.bot_rows, 1)
                if address in self.previous_bots
            }
            if self.netstats_bots:
                for offset in NETSTATS_LIST_ENDS:
                    self._arm(handle, base, offset)
                payload["netstats_bot_names"] = [name.decode("ascii") for name, _ in self.netstats_bots.values()]
            self.bot_rows = ()
            self.prepared_grid = None
            self.previous_police = {address: row for address in self.police_rows
                                    if (row := read_words(handle, address, 21)) is not None}
            state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
            if self.cop_grid_config:
                cop_grid = self._player_police_grid(handle, state)
                payload["lan_be_the_cop"] = cop_grid
                self.cop_controls = cop_grid["confirmed"]
                self.cop_grid_config = 0
            sync = self._start_sync(handle, base, state)
            if sync:
                payload["lan_sync"] = sync
            self.sync_failed = bool(self.sync_settings and self.sync is None)
            if self.sync_settings:
                for offset in NETSTATS_LIST_ENDS:
                    self._arm(handle, base, offset)
            self.police_rows = ()
            self.police_calls_remaining = 0
            self._arm(handle, base, 0x0C8DAA)
            self._arm(handle, base, 0x101240)
            if (self.native_lan_traffic or self.native_lan_bot or self.native_lan_police or self.lan_be_the_cop
                    or self.lan_be_the_cop_menu):
                self._arm(handle, base, VEHICLE_BUDGET)
            if self.native_lan_bot:
                self._arm(handle, base, WORLD_GRID_BUILD)
                self._arm(handle, base, LAN_CONNECTED_COUNT)
                self._arm(handle, base, LAN_NETWORK_ROSTER)
                self._arm(handle, base, LAN_OBSERVER_EMPTY_GRID)
                self._arm(handle, base, LAN_OBSERVER_DUMMY_ROW)
            if self.native_lan_bot or self.native_lan_police:
                self._arm(handle, base, LAN_AI_TUNE)
        elif name == "vehicle_budget":
            self.cop_grid_config = 0
            self.quota_race = False
            if self.cop_units_page:
                _write_data(handle, self.cop_units_page, bytes(COP_UNITS_DATA))   # other races: the game's own rules
            self._set_spike_rule(handle, base, False)
            if self.ai_drive_page:
                _write_data(handle, self.ai_drive_page, bytes(4))
            self.ai_damage, self.ai_speed_shares = {}, {}
            self.quota_police_slots = self.quota_speeder_humans = frozenset()
            self.quota_bust_queue.clear()
            self.quota_applied.clear()
            self.quota_replaying = False
            self.quota_arrest_pending = None
            self.quota_hold = None
            self.quota_speeder_slots = frozenset()
            self.quota_end_allowed = False
            self.quota_busted.clear()
            self.quota_shown = {}
            self.quota_show_at = 0.0
            self.quota_far = {}
            self.quota_local_police = None
            self.quota_enabled = set()
            self.quota_start_logged = False
            self.quota_eliminate.clear()
            self.quota_finished = set()
            self.quota_cuffo_actor = 0
            self.quota_chases, self.quota_own_stars = {}, None
            self.quota_finish = {}
            self.quota_slow_at = float("-inf")
            self._show_cuffo(handle, 0, 0)
            self._list_helicopters(handle, ())
            self._list_radar(handle, (), False)
            self._racer_rules(handle, base, None)
            self.radar_listed = self.sirens_logged = None
            self._close_sync()
            self._patch(handle, base, ARREST_SCENE, False)
            self.netstats_bots.clear()
            self.netstats_logged = False
            for offset in NETSTATS_PROBES:
                if (probe := self.armed.pop(base + offset, None)) is not None:
                    _write_byte(handle, base + offset, probe[0])
            prepared = self.prepared_grid
            if prepared is not None:
                cops = prepared[3].get("cop_count", 0)
                expected = (1 + cops + len(self.bot_rows), cops, 1, 0)
                if prepared[0] != context.ebx or read_words(handle, context.ebx + 0xA8, 4) != expected:
                    prepared = None
            if prepared is None:
                self.bot_rows = ()
                self.prepared_grid = None
            self.traffic_config = None
            self.traffic_remaining = 0
            self.traffic_cars = ()
            self.busted = False
            self.observer_ticks = 0
            self.shared_racers = ()
            self.last_pending_finish = ()
            self.police_calls_remaining = 0
            config = context.ebx
            race = read_words(handle, config + 0x94, 8)
            state = 0
            if self.lan_be_the_cop_menu and race and race[0] == 5 and race[1] != BE_THE_COP_RACE_KIND:
                # The Police role only means something in Be the Cop: race in the chosen car's colours.
                for slot in range(race[5] if 0 < race[5] <= LAN_MAX_HUMANS else 0):
                    row = config + 0xF8 + slot * 0x54
                    if read_words(handle, row + 0x40, 1) in ((PLAYER_POLICE_SKIN,), (POLICE_LIVERY,)):
                        _write_data(handle, row + 0x40, pack("<I", 0))
            if self.lan_be_the_cop_menu:
                # Compare single-player and LAN Be the Cop: race options +0x94..+0xF4 and the roster.
                options = read_words(handle, config + 0x94, (0xF8 - 0x94) // 4)
                if options:
                    payload["race_options"] = {f"0x{0x94 + 4 * i:X}": word for i, word in enumerate(options)}
                count = race[5] if race and 0 < race[5] <= 24 else 0
                payload["roster"] = [read_words(handle, config + 0xF8 + slot * 0x54, 21) for slot in range(count)]
            if race and race[:2] == (5, 0):
                payload["native_grid_slots"] = race[5]
                state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
                client, = (read_words(handle, state + 0x70, 1) if state else None) or (0,)
                identity_status = read_words(handle, client + 0x178, 2) if client else None
                if identity_status:
                    identity, status = identity_status
                    payload.update(lan_client_state=status & 0xFFFF,
                                   lan_client_slot=unpack("<h", pack("<H", identity >> 16))[0])
            shared = ()
            observing = payload.get("lan_client_state") == 8 and payload.get("lan_client_slot") == -1
            if (prepared is None and race and race[:2] == (5, 0)
                    and 1 <= race[5] <= LAN_MAX_HUMANS and race[6] == 0
                    and (race[5] >= 2 or observing)):
                shared = _lan_human_rows(handle, config, race[5])
            if self.lan_be_the_cop and race and race[:2] == (5, 0):
                payload["lan_be_the_cop"] = self._set_player_police_skin(handle, config, shared)
            if self.lan_be_the_cop_menu and race and race[:2] == (5, BE_THE_COP_RACE_KIND):
                quota = self._setup_lan_quota(handle, base, config)
                payload["native_be_the_cop"] = quota
                if quota.get("ai_police"):
                    # Diagnostics: follow each AI police car from construction to pursuit.
                    self.police_calls_remaining = quota["ai_police"] + quota["ai_reserves"]
                    for probe in (POLICE_ROSTER_SPAWN, POLICE_PURSUIT_STARTED,
                                  POLICE_SPAWN_ON_APPROACH, POLICE_SPAWN_AHEAD):
                        self._arm(handle, base, probe)
            solo_observer = observing and len(shared) == 1
            if self.sync_settings and race and race[:2] == (5, 0):
                host = read_words(handle, config + 0xF8, 21)
                car_ids = (tuple(row[15] for row in shared) if shared
                           else (host[15],) if host and host[:3] == (1, 0, 0) else ())
                if car_ids and all(car in CAR_CLASSES for car in car_ids):
                    self.sync_config = config
                    self.sync_cars = car_ids
            if len(shared) >= 2:
                self.shared_racers = (config, len(shared))
                self._arm(handle, base, LAN_RACE_END_CHECK)
            if shared and self.native_lan_bot:
                world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
                level, = (read_words(handle, state + 0x18, 1) if state else None) or (0,)
                if not solo_observer:
                    payload["native_lan_bot"] = self._add_shared_lan_bots(handle, config, world, shared, level)
            native_slots = len(shared) or 1
            if self.native_lan_police:
                police = prepared[3] if prepared else self._add_lan_police(handle, base, config, shared)
                payload["native_lan_police"] = police
                probes = (POLICE_ROSTER_SPAWN,
                          POLICE_PURSUIT_STARTED, BUSTED_OVERLAY,
                          RACE_END_SCHEDULED, RACE_RESULTS_WINDOW,
                          POLICE_SPAWN_ON_APPROACH, POLICE_SPAWN_AHEAD)
                if police.get("cop_count"):
                    self.police_calls_remaining = police["cop_count"]
                    native_slots += self.police_calls_remaining
                    for probe in probes:
                        self._arm(handle, base, probe)
                else:
                    for probe in (*probes, POLICE_PATROL_REGISTERED, POLICE_RESERVE_REGISTERED):
                        probe_address = base + probe
                        if probe_address in self.armed:
                            original, _ = self.armed.pop(probe_address)
                            _write_byte(handle, probe_address, original)
            if self.native_lan_bot and solo_observer:
                # The single-driver host appends police first. Keep its slot
                # order even though the same driver appears remote here.
                payload["native_lan_bot"] = self._add_shared_lan_bots(
                    handle, config, world, shared, level, first_slot=native_slots)
            elif self.native_lan_bot and not shared:
                if race and race[:2] == (5, 0) and race[7] > 1:
                    payload["native_lan_bot"] = {"status": "skipped: finalized human roster unavailable"}
                elif prepared:
                    _, world, old_index, _, bots = prepared
                    positions = self._stock_grid_positions(handle, world)
                    payload["native_lan_bot"] = bots
                    if positions:
                        payload["stock_grid_positions"] = positions
                    else:
                        # The runtime may have rebuilt the track after the first grid pass.
                        _write_data(handle, context.ebx + 0xF8 + 0x14, pack("<I", old_index))
                        for row in self.bot_rows:
                            _write_data(handle, row + 0x14, pack("<I", 0))
                        payload["stock_grid_status"] = "native positions unavailable at vehicle allocation"
                else:
                    state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
                    world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
                    positions = self._stock_grid_positions(handle, world) if world else {}
                    payload["native_lan_bot"] = self._add_lan_bots(
                        handle, context.ebx, native_slots, stock_grid=bool(positions))
                    if positions and self.bot_rows:
                        payload["stock_grid_positions"] = positions
            if self.native_lan_traffic:
                traffic = self._set_lan_traffic(handle, context.ebx, native_slots)
                payload["native_lan_traffic"] = traffic
                if traffic.get("count"):
                    self.traffic_config = context.ebx
                    self.traffic_remaining = traffic["count"]
                    host_car, = read_words(handle, config + 0xF8 + 0x3C, 1) or (0xFFFFFFFF,)
                    car_ids = tuple(row[15] for row in shared) or (host_car,)
                    if all(car in CAR_CLASSES for car in car_ids):
                        rng = _lan_lineup_random(car_ids, b"traffic")
                        self.traffic_cars = tuple(rng.sample(CIVILIAN_CARS, self.traffic_remaining))
                        payload["native_lan_traffic"]["car_selections"] = self.traffic_cars
                    self._arm(handle, base, TRAFFIC_SPAWN)
        elif name == "native_traffic_spawn":
            if self.traffic_config is not None and self.traffic_remaining > 0:
                # The LAN constructor reads the car from the next free world's
                # roster slot. The traffic picker keeps its choice on the AI object.
                occupied = read_words(handle, context.ecx + 0x14, 24)
                car, = read_words(handle, context.esi + 0x164, 1) or (0xFFFFFFFF,)
                if occupied is not None and 0 in occupied and car in CIVILIAN_CARS:
                    picked = (self.traffic_cars[-self.traffic_remaining] if self.traffic_cars else car)
                    slot = occupied.index(0)
                    row = self.traffic_config + 0xF8 + slot * 0x54
                    if read_words(handle, row, 3) == (0, 0, 0):
                        previous, = read_words(handle, row + 0x3C, 1) or (0xFFFFFFFF,)
                        _write_data(handle, row + 0x3C, pack("<I", picked))
                        if self.sync is not None:
                            self.sync_actors[slot] = TRAFFIC, picked
                        payload.update(slot=slot, native_traffic_car=picked, original_selection=car,
                                       previous_car=previous)
                self.traffic_remaining -= 1
                self._arm(handle, base, TRAFFIC_CREATED)
        elif name == "native_traffic_created":
            payload["traffic_entity_ready"] = bool(context.eax)
            if self.traffic_remaining > 0:
                self._arm(handle, base, TRAFFIC_SPAWN)
        elif name in {"native_police_patrol_registered", "native_police_reserve_registered"}:
            payload["pool_index"] = context.edx
            if self.police_calls_remaining > 0:
                self._arm(handle, base, POLICE_ROSTER_SPAWN)
        elif name == "native_police_spawn_on_approach":
            payload.update(self._police_spawn_result(handle, base, context.eax, context.esi))
        elif name == "native_police_spawn_ahead":
            payload.update(self._police_spawn_result(handle, base, context.ecx, context.edx))
        elif name == "native_police_pursuit_started":
            if self.sync is not None:
                unit = context.esi
                if unit and read_words(handle, unit, 1) == (base + POLICE_CAR_VTABLE,):
                    actor, = read_words(handle, unit + 0x170, 1) or (0,)
                    if actor:
                        slot, = read_words(handle, actor + 0x6EC, 1) or (0xFFFFFFFF,)
                        if 0 <= slot < 24:
                            payload.update(police_slot=slot,
                                           owner=(slot in self.local_patrol_slots) if self.paired_pursuit else None)
                self._sync_event(handle, base, PURSUIT)
                self._arm(handle, base, POLICE_PURSUIT_REARM)
        elif name == "native_police_pursuit_rearm":
            if self.sync is not None:
                self._arm(handle, base, POLICE_PURSUIT_STARTED)
            return
        elif name == "projectile_camera_matrix":
            now = monotonic()
            self._prune_projectile_shakes(now)
            if self.sync is not None and self.projectile_shakes:
                self._apply_projectile_shake(handle, base, context.ebp, now)
                self._arm(handle, base, CAMERA_MATRIX_NEXT)
            return
        elif name == "projectile_camera_rearm":
            self._prune_projectile_shakes(monotonic())
            if self.sync is not None and self.projectile_shakes:
                self._arm(handle, base, CAMERA_MATRIX_READY)
            return
        elif name == "flat_wheel_visual_entry":
            self._begin_flat_wheel_visual(handle, base, event.tid, context)
            return
        elif name == "flat_wheel_visual_ready":
            self._finish_flat_wheel_visual(handle, base, event.tid, context)
            if any(self.visual_tire_masks) or self.flat_visual_restore:
                self._arm(handle, base, WHEEL_VISUAL_ENTRY)
            return
        elif name == "flat_tire_effect":
            return
        elif name == "flat_tire_effect_next":
            if self.wheel_fx_world:
                self._arm(handle, base, FLAT_TIRE_SPARK_CALL)
            return
        elif name == "spike_tire_contact":
            return
        elif name == "spike_tire_contact_next":
            if self.sync is not None:
                self._arm(handle, base, SPIKE_CONTACT)
            return
        elif name == "police_radio_channel":
            return
        elif name == "police_radio_channel_next":
            if self.radio_holds:
                self._arm(handle, base, RADIO_CHANNEL_SERVICE)
            return
        elif name == "police_radio_sample":
            return
        elif name == "police_radio_started":
            self._radio_started(handle, base, event.tid, context)
            return
        elif name == "police_radio_rearm":
            if self.sync is not None:
                self._arm(handle, base, SPEECH_SAMPLE)
            return
        elif name == "native_projectile_local_launch":
            return
        elif name == "native_projectile_local_return":
            if self.sync is not None and not self.sync.hosting:
                self._arm(handle, base, PROJECTILE_LOCAL_LAUNCH)
            return
        elif name == "native_projectile_rearm":
            if self.sync is not None and self.sync.hosting:
                self._arm(handle, base, PROJECTILE_REARM[address - base])
            return
        elif name == "native_projectile_effect":
            if self.sync is not None and self.sync.hosting:
                kind, after = PROJECTILE_AUDIO_PROBES[address - base]
                self._arm(handle, base, after)
                args = read_words(handle, context.esp, 5)
                profile = 0x32 if kind == PROJECTILE_LAUNCH else 0x31
                if args is not None and args[3:] == (profile, 100):
                    point = unpack("<3f", pack("<3I", *args[:3]))
                    if address - base == PROJECTILE_COLLISION_AUDIO:
                        self.projectile_collision_audio[event.tid, context.ebp] = point
                    else:
                        values = (*point, 0., 0., 0., 1) if kind == PROJECTILE_IMPACT else point
                        self._publish_projectile(handle, base, kind, UNKNOWN_PLAYER, values)
            return
        elif name == "native_projectile_collision":
            if self.sync is not None and self.sync.hosting:
                self._arm(handle, base, PROJECTILE_COLLISION_RETURN)
                key = event.tid, context.ebp
                point = self.projectile_collision_audio.pop(key, None)
                effects = point is not None
                if point is None:
                    projectile = context.esi
                    body, = (read_words(handle, projectile + 0xE0, 1) if projectile else None) or (0,)
                    raw = read_words(handle, body + 0x2A8, 3) if body else None
                    if raw is not None:
                        point = unpack("<3f", pack("<3I", *raw))
                self.projectile_collision[key] = point, effects, UNKNOWN_PLAYER, (0., 0., 0.)
            return
        elif name == "native_projectile_collision_return":
            if self.sync is not None and self.sync.hosting:
                self._arm(handle, base, PROJECTILE_COLLISION)
                pending = self.projectile_collision.pop((event.tid, context.ebp), None)
                if pending is not None:
                    point, effects, slot, delta = pending
                    if point is not None and (effects or slot != UNKNOWN_PLAYER):
                        self._publish_projectile(handle, base, PROJECTILE_IMPACT, slot,
                                                 (*point, *delta, int(effects)))
            return
        elif name == "native_projectile_impulse_start":
            if self.sync is not None and self.sync.hosting:
                self._arm(handle, base, PROJECTILE_IMPULSE_END)
                before = self._projectile_velocity(handle, context.esi)
                self.projectile_impulse = (event.tid, context.ebp, context.edi, context.esi, before)
            return
        elif name == "native_projectile_impulse_end":
            if self.sync is not None and self.sync.hosting:
                self._arm(handle, base, PROJECTILE_IMPULSE_START)
                pending = self.projectile_impulse
                self.projectile_impulse = None
                if pending and pending[:3] == (event.tid, context.ebp, context.edi):
                    _, _, wrapper, body, before = pending
                    actor, = read_words(handle, wrapper + 0x170, 1) or (0,)
                    actual_body, slot = (read_words(handle, actor + 0x6E8, 2) if actor else None) or (0, -1)
                    state, = read_words(handle, base + GAME_STATE_POINTER, 1) or (0,)
                    world, = (read_words(handle, state + 0x44, 1) if state else None) or (0,)
                    if (world and body == actual_body and 0 <= slot < 24
                            and read_words(handle, world + 0x14 + slot * 4, 1) == (actor,)):
                        after = self._projectile_velocity(handle, body)
                        if before and after:
                            delta = tuple(after[i] - before[i] for i in (0, 2, 4))
                            key = event.tid, context.ebp
                            collision = self.projectile_collision.get(key)
                            if collision and all(isfinite(v) and abs(v) <= 2 for v in delta):
                                point, effects, _, _ = collision
                                if point is None:
                                    raw = read_words(handle, body + 0x2A8, 3)
                                    if raw is not None:
                                        point = unpack("<3f", pack("<3I", *raw))
                                self.projectile_collision[key] = point, effects, slot, delta
            return
        elif name == "native_police_sync_event":
            if self.sync is not None:
                kind, _, after, _ = POLICE_SYNC_EVENTS[address - base]
                # At the successful roadblock radio branch ESI is the selected native entry.
                if kind == ROADBLOCK:
                    words = read_words(handle, context.esi + 0x10, 3) if context.esi else None
                    if words is not None:
                        point = unpack("<3f", pack("<3I", *words))
                        if all(isfinite(x) and abs(x) <= 100_000 for x in point):
                            with self.report.open("a", encoding="utf-8") as file:
                                file.write(json.dumps({"probe": "lan_native_roadblock",
                                                       "host": self.sync.hosting,
                                                       "position": point}) + "\n")
                # The stock loop places one strip at a time for the same deployment.
                if self.sync.hosting and (kind != SPIKES or context.edi == context.ebx + 0x24):
                    self._sync_event(handle, base, kind)
                self._arm(handle, base, after)
            return
        elif name == "native_police_sync_rearm":
            if self.sync is not None:
                self._arm(handle, base, POLICE_SYNC_REARM[address - base])
            return
        elif name in {"native_busted_overlay", "race_end_scheduled", "race_results_window"}:
            if name == "native_busted_overlay":
                self.busted = True
                if self._active_lan_guest(handle, base):
                    self.observer_ticks = LAN_OBSERVER_MAX_TICKS
                    self._arm(handle, base, LAN_CLIENT_TICK)
                    payload["observer_camera_queued"] = True
            payload.update(self._local_lan_result(handle, base))
        elif name in {"ai_grid_entry", "spawn_native_ai", "network_grid_entry", "native_police_spawn_call"}:
            payload["slot"] = context.edi
            payload["row"] = _grid_row(handle, context.esi)
            if native_ai_branch:
                payload["native_lan_bot"] = "entered native AI branch"
                self._arm(handle, base, 0x0C8E6B)
            if name == "spawn_native_ai" and context.esi in self.bot_rows[:-1]:
                self._arm(handle, base, 0x0C8E3C)
            if name in {"spawn_native_ai", "native_police_spawn_call"}:
                args = read_words(handle, context.esp, 5)
                if args is not None:
                    payload["spawn_args"] = args
                if name == "native_police_spawn_call" and self.police_calls_remaining > 0:
                    self.police_calls_remaining -= 1
                    reserve = payload["row"].get("police_reserve") == 1
                    self._arm(handle, base, POLICE_RESERVE_REGISTERED if reserve else POLICE_PATROL_REGISTERED)
        with self.report.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, help="HP2RampTest.exe from an isolated game copy")
    parser.add_argument("report", type=Path, nargs="?", help="new JSONL trace file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--quick-race", action="store_true", help="start an offline AI control")
    mode.add_argument("--native-lan-bot", action="store_true",
                      help="fill up to five racing places with native bots in LAN Single Race")
    parser.add_argument("--native-lan-traffic", action="store_true",
                        help="enable five civilian cars in LAN Single Race")
    parser.add_argument("--native-lan-police", action="store_true",
                        help="enable two police patrols and two reserves in LAN Single Race")
    parser.add_argument("--lan-be-the-cop", action="store_true",
                        help="enable the host's police skin, F7 siren and F8 arrest in a two-driver LAN Single Race")
    parser.add_argument("--lan-be-the-cop-menu", action="store_true",
                        help="add the native Be the Cop race type to the LAN host's Race Type list")
    parser.add_argument("--lan-sync-settings", type=Path,
                        help="INI with the private LAN host address and shared key")
    args = parser.parse_args()
    if args.quick_race and (args.native_lan_traffic or args.native_lan_police or args.lan_be_the_cop
                            or args.lan_be_the_cop_menu):
        parser.error("LAN options require the multiplayer menu")
    game = args.game.resolve()
    report = args.report
    if report is None:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        logs = game.parent.parent / "logs"           # one folder for every session's log
        logs.mkdir(exist_ok=True)
        report = logs / f"lan-five-four-{timestamp}.jsonl"
    try:
        if game.name.casefold() != "hp2ramptest.exe" or sha256(game.read_bytes()).hexdigest() != BUILD_SHA256:
            raise ValueError("requires the identified PC 242 executable in an isolated test copy")
        settings_path = args.lan_sync_settings or settings_file(game.parent.parent)
        sync_note = None
        try:
            sync_settings = load_settings(settings_path) if not args.quick_race else None
        except ValueError as error:
            if args.lan_sync_settings:
                raise
            # One launcher for both: without a set-up HP2 LAN Sync.ini, play without LAN sync.
            sync_settings, sync_note = None, str(error)
        mark = key_mark(sync_settings[1]) if sync_settings else "lipseste, fara sincronizare"
        print(f"\n  Mod {mod_version()}   cheie {mark}\n  Folder {Path(__file__).resolve().parent.parent}\n"
              "  Mod si cheie trebuie sa fie la fel pe ambele PC-uri.\n", flush=True)
        with report.open("x", encoding="utf-8") as file:
            file.write(json.dumps({"build_sha256": BUILD_SHA256,
                                   "lan_mod_revision": 39,
                                   "mod_version": mod_version(),
                                   "python": sys.version.split()[0],
                                   "cores": os.cpu_count(),
                                   "scheduling": full_speed(),
                                   "mod_folder": Path(__file__).resolve().parent.parent.name,
                                   "key_mark": sync_settings and key_mark(sync_settings[1]),
                                   "lan_police_scope": "paired_when_two_pilots",
                                   "lan_radio_scope": "bidirectional",
                                   "lan_sync": sync_settings is not None,
                                   "lan_sync_note": sync_note,
                                   "mode": "offline-control" if args.quick_race else "menu",
                                   "lan_setup_ms": None if args.quick_race else LAN_SETUP_MILLISECONDS,
                                   "native_lan_bot": args.native_lan_bot,
                                   "native_lan_traffic": args.native_lan_traffic,
                                   "native_lan_police": args.native_lan_police,
                                   "lan_be_the_cop": args.lan_be_the_cop,
                                   "lan_be_the_cop_menu": args.lan_be_the_cop_menu}) + "\n")
        if args.lan_be_the_cop_menu:
            role_gui = ensure_role_toggle(game.parent)
            with report.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"probe": "role_gui", "status": role_gui}) + "\n")
        flags = ("+nomovie",)
        if args.quick_race:
            flags += ("-nofrontend", "-track", "0", "-aicars", "1", "-aicops", "0", "-laps", "1")
        crash_report = report.with_suffix(".crash.jsonl")
        raise SystemExit(capture(game, flags, crash_report,
                                 RaceSetupTrace(report, args.native_lan_bot,
                                                args.native_lan_traffic, args.native_lan_police,
                                                lan_setup_10s=not args.quick_race,
                                                sync_settings=sync_settings, game_dir=game.parent,
                                                lan_be_the_cop=args.lan_be_the_cop,
                                                lan_be_the_cop_menu=args.lan_be_the_cop_menu)))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
