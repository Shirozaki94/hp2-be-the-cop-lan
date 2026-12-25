# Task for an AI agent: Be the Cop police in Single Race

You are helping a player of **Need for Speed Hot Pursuit 2, PC**. He wants the police of his **Single Race** to behave
like the AI police of the Be the Cop LAN mod:

- Source: <https://github.com/Shirozaki94/hp2-be-the-cop-lan>, branch `main`, MIT license. Keep the copyright notice
  with any code you copy.
- He is a racer in Single Race. Nobody drives a police car there. You are porting the **AI cops and the pursuit
  rules**, not the police role, its menus or the police car choice.

This page says what to take, what to leave, and what must be changed for Single Race. Nobody has built this port yet.
Lines marked **(check)** are expectations, not facts: test them before you build on them.

## 1. Ask the player first

1. Is his Single Race **offline** (Quick Race and the like) or on **LAN**? See section 4: the hook is different.
2. How is his own mod built: Python debugger like this one, DLL/ASI, patched exe, or nothing yet?
3. When he is busted, is he **out of the race** (as in Be the Cop) or does he lose time and drive on (as in the stock game)?
4. Does he want damage (section 3, F)? It changes a race the most.

Then check his executable. Every address here is for build 242, SHA-256
`3a08f1051319dc83341a63e61e7184496d3b92f7843712b195456d86b7f262c8`, image base `0x400000`. With another hash, stop and
tell him: the addresses do not apply. You can search for the byte patterns in `docs/PORTING.md`.

Work on a **copy** of the game folder, never in Program Files. Do not upload the game, its files, or
`HP2 LAN Sync.ini` (it holds a private key).

## 2. Read, in this order

| File | For |
| --- | --- |
| `docs/PORTING.md` | Patch table with original bytes, structures, game functions, values. Your main reference |
| `docs/HANDOVER.md` | Rules of a race, where the code is, what cost us time, what is not confirmed |
| `docs/IMPLEMENTATION.md` | How and why, feature by feature. Search it, do not read it through |
| `Mod/trace_hp2_race_setup.py` | The code. Constants first, then `*_code` functions (patches), then `RaceSetupTrace` |
| `tools/emulate_patches.py` | Runs the patches on the real exe in an emulator. Use the same method for yours |

VA = address in the docs. RVA = address in the Python code = VA - `0x400000`.

## 3. What makes the police feel the way it does

In order of effect for the work. Do them one at a time and let the player drive after each.

| | Behaviour | Values | Where |
| --- | --- | --- | --- |
| A | Arrest is quicker: held under 30 km/h for 2 s (stock 10 mph, 3 s) | `QUOTA_BUST_SPEED` 18.6 mph, `QUOTA_BUST_TIME` 2.0 | two floats at [[`0x83C024`]+0x4C] + `0x14A4C` |
| B | A racer gets away after 5 s more than 250 m from **every cop of his own pursuit** | `QUOTA_LOSE_DISTANCE`, `QUOTA_LOSE_SECONDS` | `_quota_escape_action` |
| C | Cops hunt: an idle AI cop takes the nearest racer nobody chases within 80 m, AI racers too; 10 s rest after an arrest | `QUOTA_AI_SIGHT`, `QUOTA_AI_REST_SECONDS` | `_quota_hunt_action`, `_free_racers` |
| D | Several pursuits at once, up to 4 instead of 2 | `SUSPECT_ENTRIES` | `_relocate_suspects`, `SUSPECT_REFS`, `SUSPECT_LIMITS` |
| E | A pursuit escalates: own backup car at 8 s, roadblock with spikes at 18 s, helicopter at 30 s | `QUOTA_AI_CALLS` | `_quota_ai_call_action`, `_quota_ai_called` |
| E | One roadblock (60 s) and one helicopter (45 s) at a time, then free for the next caller | `QUOTA_ROADBLOCK_SECONDS`, `QUOTA_HELICOPTER_SECONDS` | `_quota_roadblock_action`, `_quota_helicopter_action` |
| E | Each cop has its own backup car and its own radio number | | `cop_units_code`, `_set_cop_units` |
| F | Damage: hits slow a racer down, 100 % is an arrest; repaired slowly while nobody chases him | `AI_HIT_*`, `AI_DAMAGE_SPEED`, `QUOTA_HIT_*`, `QUOTA_REPAIR_*` | `_quota_ai_damage_action`, `_quota_damage_tick`, `ai_drive_code` |
| G | Spikes burst the tyres of whoever drives over them; back after 15 s without a pursuit | `TYRE_REPAIR_SECONDS` | `_set_spike_rule`, `racer_spikes_code`, `_quota_tyre_tick` |
| H | Arrest bar with stars for the chased player: backup 1, helicopter 2, roadblock 2 | `SUPPORT_STARS` | `cuffo_code`, `_quota_bar`, `_quota_own_chases` |

**A, B and C alone already change the feel a lot**, and they need no code cave. Start there.

## 4. What is different in Single Race

**The closest thing that already works.** Start a Be the Cop race where every human picks Racer. Then two AI cops, their
backup cars and two roadblock cars run with no police driver at all. It works alone on one PC. Watch or run that first:
it is the behaviour to reproduce.

**1. The race object.** Be the Cop is race kind 10, vtable VA `0x664828`. Single Race is kind 0, constructor VA
`0x503DC0`, vtable VA `0x664A98`; the offline factory (VA `0x501300`) and the LAN factory (VA `0x5026B0`) use the same
constructor. The mod's rules run only for kind 10. The places that say so:

- `_setup_lan_quota` returns unless the config says subtype 5, kind 10.
- `_quota_tick` returns unless the vtable is `QUOTA_RACE_VTABLE`.
- The `vehicle_budget` handler sets `quota_race = False` and puts the stock rules back for every other race. Keep this:
  a patch left on in another race type is a bug.

`_race_record` already accepts both vtables; records are at race + 0x248 + 0x3DC * slot in both.

**2. The arrest.** The race's bust routine is vtable slot 31 (counted from 0): `0x4FB470` in Be the Cop, `0x503EE0` in Single Race. You do
not need to redirect it. In Be the Cop the mod itself calls `0x503EE0` to take a racer out.

**3. The tick.** The rules run from `LAN_CLIENT_TICK` (VA `0x4DBEBB`), on the game's own thread, once a tick; most
of them look only 20 times a second (`QUOTA_SLOW_SECONDS`).

- LAN: use the same place.
- Offline: do not expect it to run **(check)**. Find a per-frame routine that runs on the game thread while a race is on;
  the police manager's update (it sends the helicopter at VA `0x4ACB10`) is the natural candidate **(check)**.

Call game functions only from that thread, and at most one per tick, as the mod does.

**4. The line-up.** The rules need cars to work with: AI cops on patrol, a spare patrol car for each backup, and exactly
two reserve cars for a roadblock.

- LAN: see `_add_lan_police` (option `--native-lan-police`), an older set-up of two patrols and two reserves for LAN
  Single Race. It has no spare backup cars.
- Offline: the game makes its own police when the player turns police on. Read the lists before you add anything:
  police manager VA `0x703348`, patrols +0x00 (count +0x50), reserves +0x20 (count +0x52).
- `cop_units_code` depends on the order of the patrol list: AI cops first, then their backup cars. Set
  `own = [0xFF, first backup, second backup]` when nobody drives a police car, as `_setup_lan_quota` does.
- Never more than **16 cars** in all, traffic included. A 17th crashed the game.

**5. Code that assumes a police driver.** With none:

- `_quota_escape_action` returns at once when `quota_local_police` is `None`. **Remove that check**, or nobody ever gets
  away by distance. The rest works without a driver: it measures to the cops of the pursuit.
- The "got away" radio line: the game skips it in Be the Cop races, so the mod plays it itself (`lan_quota_escape_radio`).
  In Single Race the game may play its own **(check)**. Do not play it twice.
- Leave out F6, F8, the siren key, the 300 m start, the Racer/Police dialog, `_quota_police_starts` and the driver's
  shared support stock. Give the AI cops a stock of their own: `_quota_ai_call_action` reads `quota_support_left`.
- The sets `quota_ai_police`, `quota_speeder_slots`, `quota_speeder_humans` and `quota_all_police` must be filled from his
  race. Most rules only need these four.

**6. The single-player arrest scene.** The mod switches it off (VA `0x4AC417`, `0x4ABDF2`, `0x4ABE56`): in a Be the Cop race
it hid every computer car, and its end crashed the game. If the player wants to drive on after an arrest, leave all
three stock and test an arrest early. If he wants to be out, take all three patches together with the call to `0x503EE0`.

**7. LAN with more than one PC.** Each police car must be run by one PC and copied by the others, or each PC gets a race of
its own. That is `Mod/lan_vehicle_sync.py` and `quota_host_units`. Both PCs need the same version. Get it right on one
PC first. Offline you need none of this.

## 5. Order of work

1. Copy the game, check the hash, start his mod unchanged, race once with police. Note what the stock police does.
2. Write a log first: for each police car its slot, list, state (controller +0x23C) and pursuit; for each pursuit entry its
   state (+0x58), cops (+0x1C, count +0x28) and suspect (+0x2C). You cannot judge the rules without it.
3. A, then B, then C. The player drives after each.
4. D. Check every original value before you write, as `_relocate_suspects` does, and move the table before any pursuit
   starts. Clear the bytes at VA `0x70319A` and `0x70319B` before a second pursuit of racers.
5. E: backup, then roadblock, then helicopter.
6. G and H, then F last, if he wants it.
7. Test the other race types and an offline race with police off. They must be as before.

## 6. Rules that save time

- Compare the original bytes before each patch. If they differ, do nothing and log it.
- With int3 probes: never re-arm the instruction the probe stands on. Re-arm from a second probe behind it, or the game hangs.
- What runs every frame should be a code patch, not a breakpoint.
- Pursuit entry +0x60 is the roadblock's index, not the pursuit's.
- A pursuit can end in an arrest after its last cop has left. The game then uses police slot -1 and crashes at VA
  `0x4FE521`. `_bust_with_a_cop` names a real police car instead. You will need it.
- Parkland has one helicopter, the other worlds up to two.
- AI police cars look idle to the game's own picks when another PC runs them (LAN only).
- If something is not confirmed in a race, say so to the player. `docs/HANDOVER.md`, "Open points", lists what we have
  not seen ourselves.

## 7. Done when

- An AI cop starts a pursuit of the player and of an AI racer without help.
- Slowing down near a cop for 2 s is an arrest; 250 m for 5 s is an escape, with the radio line.
- A long pursuit brings backup, then a roadblock with a strip, then the helicopter, and the roadblock and helicopter go
  away again.
- Three arrests in one race, no crash, about the same frame rate as before.
- Other race types behave as in the stock game.
