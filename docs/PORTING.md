# Porting guide

What another Hot Pursuit 2 mod needs to rebuild these features. The full story of each one is in
[Implementation](IMPLEMENTATION.md); this page is the map. To run or change the mod itself, start with the
[Handover](HANDOVER.md). To bring only the police to Single Race: [Single Race police](SINGLE-RACE-POLICE.md).

**Build.** All addresses are for the PC 242 executable, SHA-256
`3a08f1051319dc83341a63e61e7184496d3b92f7843712b195456d86b7f262c8`, image base `0x400000`. The text uses
virtual addresses (VA); the Python source uses RVAs (VA - 0x400000). Another build has other addresses:
search for the byte patterns below.

**Method.** The mod is a debugger written in Python: it starts the game, sets `int3` probes, and reads and
writes its memory. Two kinds of change can be copied into a DLL, an ASI loader or an exe patch:

- *Code patches*: a few bytes, some with a small routine in memory the mod allocates. They run without the mod.
- *Tick logic*: Python run on the game's thread once per LAN client tick (`_quota_tick`). In a DLL, hook the
  same routine (`LAN_CLIENT_TICK`) and call the game's functions directly.

A probe must never re-arm the instruction it stands on; re-arm it from a second probe behind it.

## Code patches

| What | Where | Original | Changed to |
| --- | --- | --- | --- |
| Spikes hit racers nobody chases | VA 0x4C2FE1 | `75 17` | `EB 17` |
| Support icons on LAN | VA 0x476755 | `75 11` | `90 90` |
| Own backup car for each cop | VA 0x4AB6C0 | `55 8B EC 0F B7 51 50` | jump, `cop_units_code` |
| Own radio number for each AI cop | VA 0x524BE0 | `55 8B EC 56 8B F1` | jump, `cop_units_code` |
| Voice of an AI cop's pursuit | VA 0x52621B | `56 8B B1 C8 48 01 00 ...` (25 bytes) | `cop_units_code` |
| Skip the other PC's units in the game's picks | VA 0x4ABF14, 0x4AB345, 0x4AB477, 0x4AB5E8 | `83 BE 3C 02 00 00 00` | call, `cop_units_code` |
| The same at a roadblock's second car | VA 0x4ABF74, 0x4AC012 | `8B 97 3C 02 00 00` | call, `cop_units_code` |
| Refuse a pursuit of the other police driver | VA 0x4AAC3F | `8A 88 54 02 00 00` | call, `cop_units_code` |
| Radio channel of the local driver | VA 0x526215 | `33 C0 5D C2 04 00` | jump, `cop_units_code` |
| Speed share of each AI car | VA 0x4A5140 | `D9 45 08 8B 55 08` | jump, `ai_drive_code` |
| Ground under the whole map | VA 0x43B2FE | `5F 66 C7 46 50 00 00` | jump, `ground_cave` |
| Spikes for AI racers | VA 0x4A5075 | `FF 92 A0 00 00 00` | call, `racer_spikes_code` |
| Same paint of AI racers on every PC | VA 0x4C9ED7 | `E8 74 67 F6 FF` | call, `racer_paint_code` |
| A driver's roadblock: always two cars and a strip | VA 0x4C24BF | `89 97 4C 02 00 00` | call, `roadblock_call_code` |
| Siren of remote police cars | VA 0x51B29F | `83 7F 18 03 8B 5F 0C` | jump, `siren_code` |
| Police cars of the other PC on the map | VA 0x4742EC, 0x4742FC, 0x47430F | `E8 EF FE FF FF`, `E8 1F FA FF FF`, `E8 1C FB FF FF` | call, `radar_code` |
| Arrest bar of the chased racer, its stars | VA 0x453A55, 0x453B0C | `8B C8 33 F6 3B CE`, `8B 45 F4 8B 4D FC` | `cuffo_code` |
| Helicopter of the other PC | VA 0x4B4391, 0x4B1A60, 0x4B2550 | `E8 7A DE FF FF`, `56 8B F1 8A 86 D4 00 00 00`, `56 8B F1 E8 68 A6 01 00` | `helicopter_code` |
| No single-player arrest scene | VA 0x4AC417 | `0F 8F 07 01 00 00` | `90 E9 07 01 00 00` |
| A lone player stays busted | VA 0x4ABDF2, 0x4ABE56 | `75 44` | `EB 44` |
| Four pursuits instead of two | 37 references, `SUSPECT_REFS` | table VA 0x7030B0, limits `cmp ax, 2` | new table, limits 4 |

`python tools/emulate_patches.py <exe>` runs the patches on the real code in an
emulator and compares stock with patched.

## Structures

Game state: `[0x83C024]`.

| Game state | |
| --- | --- |
| +0x24 | track manager (+4 compartments, +0xA8 + 0x150 * n compartment ids) |
| +0x44 | world (+0x14 + 4 * slot actors, +0x2BC start positions, +0x3DC start matrices) |
| +0x48 | race config (+0xF8 + 0x54 * slot roster rows, +0x8DC + 4 * type support allowed) |
| +0x4C | AI tunables from `AI\racetune.ini` (+0x148C4 / +0x148C8 local drivers' controllers) |
| +0x54 | speech manager |
| +0x5C | race = [[+0x5C] + 4]; records at race + 0x248 + 0x3DC * slot |

| Actor | |
| --- | --- |
| +0x62B | siren |
| +0x6E8, +0x6EC | body, slot |
| +0x1F10, +0x1F14 | flat tyres (one bit each), time |
| +0x1F34 | controller |

| Body | |
| --- | --- |
| +0x08 | velocity, m/s, world axes |
| +0x48, +0x2B4 | inverse rotation, rotation |
| +0x2A8 | position |

| Controller | |
| --- | --- |
| +0x170 | actor |
| [c + [[c+4]+0x10] + 0xC] | its pursuit, 0 when none |
| +0x234 | police: place in the patrol list |
| +0x238 | police driver: when the roadblock he called is built, 0 none |
| +0x23C | police: state, 0 idle, 3 in a roadblock, 5 chasing, 7 leaving |
| +0x25C | AI racer: last reset (keep it at the race clock and it never resets) |

| Police manager, VA 0x703348 | |
| --- | --- |
| +0x00, count +0x50 | patrol list, at most 8: also where backup comes from |
| +0x20, count +0x52 | reserve list, at most 4: roadblock cars |
| +0x80, +0x84 | number of roadblock places, their table |
| +0x88 | two spike strips |
| VA 0x7031AC, count +8 | helicopters, at most 2; Parkland has one; vtable VA 0x662918, on/off with VA 0x4B1C60 (this, shown) |

| Pursuit entry, 0x74 bytes, VA 0x7030B0 | |
| --- | --- |
| +0x10 | roadblock type: 0 spikes, 1 cars, 2 both, -1 none |
| +0x14 | 1: send the helicopter |
| +0x1C, count +0x28 | police cars in it, at most 3; the first leads |
| +0x2C | the suspect's controller |
| +0x30 | its helicopter |
| +0x40 | pursuit number |
| +0x58 | state: 0 none, 1 starting, 2 chased, 3 being arrested |
| +0x60 | its roadblock (-1 none). Not the pursuit's own index |

| Roadblock, 0x40 bytes, in the manager's table | |
| --- | --- |
| +0x10 | place |
| +0x20, +0x24 | number of cars, up to two cars |
| +0x2C | its spike strip |

| Spike strip | |
| --- | --- |
| +0xE8 | in use |
| +0x11C | its roadblock |

| Race record | |
| --- | --- |
| +0x20, +0x374 | busts, time of leaving the race |
| +0x37C + 4 * type | support calls made: 3 backup, 7 helicopter, 8 roadblock |

## Game functions worth calling

| VA | Call | Does |
| --- | --- | --- |
| 0x4A9CD0 | thiscall AI cop (suspect controller, 0) | AI cop starts a pursuit |
| 0x4C1C90 | thiscall driver (suspect controller, 0) | police driver starts a pursuit |
| 0x4A8C20 | thiscall entry (result) | 1 arrest, 2 got away |
| 0x4AC6E0 | thiscall manager (entry) | end the pursuit |
| 0x4A8BB0 | thiscall entry () | add a backup car; the game puts it behind the cop, 100 m or more from the player |
| 0x4ABED0 | thiscall manager (entry) | build the roadblock of entry+0x10; returns 0 when there is no place |
| 0x4AEC10 | thiscall roadblock (table + 0x40 * index) | take it away; the caller sets entry+0x60 to -1 |
| 0x4A8D00 | thiscall entry () | helicopter leaves |
| 0x4A6380 | thiscall AI car (position, rotation, flag) | place an AI car |
| 0x4396A0 | thiscall track manager (player, compartment) | load the map around another place |
| 0x503EE0 | thiscall race (police, suspect, 0) | take a racer out of the LAN race |
| 0x524C40 | thiscall speech, 11 arguments | radio event: 0 backup, 8 got away, 0x0D helicopter, 0x15 roadblock |

Clear the bytes at VA 0x70319A and 0x70319B before a second pursuit of racers, or the manager refuses it.

## Features and where they are

| Feature | Source | Kind |
| --- | --- | --- |
| Be the Cop in the LAN race types | `--lan-be-the-cop-menu`, VA 0x484288 | probe |
| Roster: cops, AI cops, backup, reserves, racers | `_setup_lan_quota` | probe |
| Racer or Police in the Choose Car dialog | `role_*` | probe |
| Police start 300 m ahead, the second driver 800 m | `_quota_police_starts` | probe |
| Sirens of the other PC's police cars | `_quota_sirens`, `siren_code` | tick, VA 0x51B29F |
| Support counts shared by all cops | `_quota_share_support` | tick |
| One roadblock, shared, 60 s | `_quota_roadblock_action`, `_share_roadblock` | tick |
| A driver's roadblock is always two cars and a strip | `roadblock_call_code` | VA 0x4C24BF |
| Spikes for AI racers, their paint on every PC | `racer_spikes_code`, `racer_paint_code` | VA 0x4A5075, 0x4C9ED7 |
| Map kept around this PC's car | `_quota_map_action` | tick |
| Police cars on the map | `radar_code` | VA 0x4742EC, 0x4742FC, 0x47430F |
| AI cops hunt racers | `_quota_hunt_action` | tick |
| AI cops call support | `_quota_ai_call_action` | tick |
| One helicopter, shared, 45 s | `_quota_helicopter_action` | tick |
| Helicopter of the other PC drawn | `helicopter_code` | VA 0x4B4391, 0x4B1A60, 0x4B2550 |
| Arrest bar, also for a human racer | `cuffo_code`, `_quota_bar` | VA 0x453A55, 0x453B0C |
| Damage of AI racers | `_quota_ai_damage_action`, `ai_drive_code` | tick and patch |
| Damage of human racers | `_quota_damage_tick` | tick |
| Spikes for everyone, tyres back after 15 s | `_set_spike_rule`, `_quota_tyre_tick` | patch and tick |
| Losing a suspect by distance | `_quota_escape_action` | tick |
| "Busted!" for an arrested human racer | `_quota_busted_text`, VA 0x477711 | probe |
| Stars for support | `quota_stars`, VA 0x453B0C | probe |
| F6 catch-up | `_quota_catch_up` | tick |
| Ground of the whole map | `_load_whole_ground`, `ground_cave` | patch |

## Values to tune

All are constants at the top of `Mod/trace_hp2_race_setup.py`.

| Constant | Value | |
| --- | --- | --- |
| `QUOTA_SUPPORT` | 10 each | backup, helicopter, roadblock; one stock for all cops |
| `SUPPORT_STARS` | 1, 2, 2 | backup, helicopter, roadblock |
| `QUOTA_RACERS` | 6 | racers, human or AI |
| `QUOTA_POLICE_LEAD`, `QUOTA_SECOND_DRIVER` | 300 m, 500 m | first police driver ahead of the racers, second one beyond him |
| `QUOTA_TOUCH_RATE`, `QUOTA_TOUCH_MOST` | 0.25 %, 10 % | least damage of a contact, human racer |
| `QUOTA_AI_SIGHT` | 80 m | an AI cop takes a racer this close |
| `QUOTA_AI_CALLS` | 8, 18, 30 s | AI cop's backup, roadblock, helicopter |
| `QUOTA_HELICOPTER_SECONDS` | 45 s | longest use of the helicopter |
| `QUOTA_ROADBLOCK_SECONDS`, `QUOTA_ROADBLOCK_MOST` | 60, 75 s | longest use of the roadblock; the second while a racer is near |
| `QUOTA_LOSE_DISTANCE`, `QUOTA_LOSE_SECONDS` | 250 m, 5 s | suspect lost |
| `QUOTA_BUST_SPEED`, `QUOTA_BUST_TIME` | 18.6 mph, 2 s | the game's arrest; stock 10 mph, 3 s |
| `AI_HIT_FLOOR`, `AI_HIT_RATE`, `AI_HIT_MOST` | 4 km/h, 0.75 %, 15 % | damage of a hit, AI racer |
| `QUOTA_HIT_RATE`, `QUOTA_HIT_MOST` | 0.385 %, 10 % | damage of a hit, human racer |
| `QUOTA_ROADBLOCK_DAMAGE` | 15 % | crashing into a roadblock car, human racer |
| `QUOTA_REPAIR_RATE`, `QUOTA_REPAIR_WAIT` | 1.5 % a second, 10 s | human racer, after that long without a pursuit |
| `AI_HIT_BY_AI` | 0.5 | hits of AI cops and backup |
| `AI_ROADBLOCK_DAMAGE` | 20 % | crashing into a roadblock car, AI racer; spikes only burst tyres |
| `AI_REPAIR_RATE` | 1 % a second | AI racer without a pursuit |
| `AI_DAMAGE_SPEED` | 93, 85, 75 % | speed from 25, 50, 75 % damage |
| `TYRE_REPAIR_SECONDS` | 15 s | without a pursuit |

With these values a suspect took five to seven good hits plus the backup car's help in the one race measured
so far (Parkland, class 2).

## Limits

- 16 cars. Building a 17th crashed the game; the cause is unknown.
- At most 8 people, 2 of them police: the game has two local police drivers (+0x148C4 / +0x148C8) and the
  roster is built for two.
- One roadblock at a time, on both PCs together: two cars are left for it.
- The damage of AI racers is not shown on screen, only in the log.

What has not been seen in a race yet is in the [Handover](HANDOVER.md#open-points).
