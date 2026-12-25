# Handover

Start here to take the project over, or to move its features into your own version. State of 24 December 2026,
version 98F8D902.

## What you need

- Windows, Python 3.10 or later (standard library only) and your own Hot Pursuit 2, PC build 242, executable
  SHA-256 `3a08f1051319dc83341a63e61e7184496d3b92f7843712b195456d86b7f262c8`. The mod refuses another one.
- The game is not in the repository. It runs from a private copy in `Joc\`, with the executable named
  `HP2RampTest.exe`. The installed game is only read.

## Run it

1. `setup-hp2-cop.bat` in an empty folder: gets the source, copies the game into `Joc\`, checks it and runs the
   tests.
2. `setup-lan-host.bat` on the host writes `HP2 LAN Sync.ini` with its address and a new key. Copy that file to
   the other PC and never publish it.
3. `start-be-the-cop.bat` on both PCs. The host chooses Be the Cop under Race Type; everybody picks Racer or
   Police in Choose Car. Run `permite-firewall.bat` once on each PC
   (UDP 47852, and TCP 47852 for the logs) and check the link with `testeaza-conexiunea.bat`, over a router or Radmin VPN.
   `joaca-in-doi.bat` on both PCs does all of this, the update included, and starts the game.
4. After a change: `actualizeaza-mod.bat` on each PC. Both must print the same version.

The script messages are in Romanian; the game text, log and documentation are in English.

## The rules of a race

- Six racers, human or AI. Up to two police drivers. Two AI cops. A backup car for each cop, two roadblock
  cars. 12 cars without a police driver, 14 with one, 16 with two.
- The first police driver starts 300 m ahead of the racers, the second 500 m beyond him.
- Siren near a racer: pursuit. Arrest: hold him under 18.6 mph for 2 s, or 100 % damage.
- More than 250 m away for 5 s: he got away.
- Support: 10 backups, 10 helicopters and 10 roadblocks for all cops together. One helicopter (45 s) and one
  roadblock (60 s) at a time. An AI cop calls backup 8 s into its pursuit, the roadblock after 18 s, the
  helicopter after 30 s.
- F6: a police driver who fell behind jumps ahead of the leader, or of his suspect; again after 10 s.
- The race ends 4 s after the last racer has finished or is busted.

## Where things are

| Where | What |
| --- | --- |
| `Mod/capture_hp2_crash.py` | Starts the game under the Windows debugger, reads and writes its memory |
| `Mod/trace_hp2_race_setup.py` | The mod. Constants and addresses first, then the patches (`*_code`), then `RaceSetupTrace` |
| `_setup_lan_quota` | The line-up and who owns which car |
| `_racer_rules`, `_set_cop_units`, `_install_code` | Put the code patches into the game |
| `_start_sync`, `_sync_tick` | Cars, roadblocks, spikes and helicopter of the other PC |
| `_quota_tick`, `_quota_slow_tick` | The rules, once a client tick. At most one game call is returned for each |
| `_lan_observer_context` | Makes that call on the game's thread and handles its result, by the name in the action |
| `Mod/lan_vehicle_sync.py` | The network: UDP, HMAC with the key, one stream for each race |
| `tests/test_be_the_cop.py` | The rules against a fake game memory |
| `tools/emulate_patches.py` | The code patches on the real executable, in an emulator |
| `tools/check_tracks.py` | Police starts, AI cop starts and F6 on all 24 layouts, from the game's track files |

An action is `(routine RVA, this, arguments, pose or None, (name, slot, object, detail))`.

Who decides, with two PCs: the host runs the AI racers. Each PC runs its driver, his backup car and one AI cop
with its backup car, and sends them; the other PC shows copies. The roadblock cars belong to the PC that called
them. A human racer's damage and arrest are decided on his own PC.

## Change something

1. Change the code. Values to tune are in the [Porting guide](PORTING.md#values-to-tune).
2. `py -3 -m unittest discover -s tests` (132 tests, 1 skipped away from Windows).
3. For a code patch also `python tools/emulate_patches.py <exe>` (needs `unicorn` and `pefile`; 44 checks).
   After a change to starts, F6 or the racing line `python tools/check_tracks.py <game folder>` (24 layouts).
4. If two different versions must not play together, raise `QUOTA_SIGNATURE`.
5. Play, bring the second PC's log with `upload-log.bat` and `download-log.bat`, and compare both files in
   `logs\`. [Testing](TESTING.md) says what each line should show.

Things that cost us time:

- A probe must not re-arm the instruction it stands on: the game hangs while loading.
- Every breakpoint in a frame costs time. What runs in each frame should be a code patch.
- Leave the single-player arrest scene off (VA 0x4AC417), also alone on one PC: it switches every computer car
  off, and its end crashed the game.
- Both directions of a circuit have racing lines with the same length, ends and number of nodes: compare every node.
- With one player the game takes single-player branches (config+0xB0 = 1). Test every change alone as well.
- Copies of the other PC's cars look idle to the game. Its own picks must skip them.
- An address found by the disassembler can lie inside an instruction. Check the original bytes first.

## Open points

Not seen in a race yet:

- From 9D834848 on: whether the second PC still stutters. The `rules`, `read_us`, `write_us` and `cpu_percent` of its
  `lan_frame_cost` say where its time goes.
- A whole race over Radmin with the sync connected (only its first minute has been seen), and the map kept around the car
  all race (`lan_quota_map_load`).
- The damage values of 24 December for a human racer in a longer pursuit; those of AI racers are confirmed.
- From FA4917D8 on, before that they could not be picked: any point-to-point track (Scenic Drive, Tropical Sunset, Autumn Crossing, Mediterranean Paradise). All 24
  layouts pass `tools/check_tracks.py`, and circuits were raced in all four worlds. Point to point the
  game reports one lap, at the finish (VA 0x4C2E24), and that ends the race for the racer.
- Alone as a racer, from C24909B4 on: an arrest by being held still ends his race with "Busted!", and the AI cops start
  ahead of the grid. Out by damage works.
- A second roadblock call refused while one is out, and two calls in the same moment.
- The same paint of AI racers on both PCs, F6 during a pursuit.
- From A3561EA3 on: the siren key next to an arrested racer starts no pursuit of him.
- How the other PC shows the police cars of class 1 (Diablo, Murcielago) and class 5 (Crown Victoria), and changing the class
  between two races with two PCs. Alone both work.
- Three or more PCs. The line-up allows eight players, but police units are exchanged between two PCs only.

Known limits:

- 16 cars. The 17th crashed the game and the cause is unknown. Most tables have room for 24, so the limit may
  be a single place. Ruled out: VA 0x4C974C, 0x430154, 0x4301C3 (a skin number), 0x4B0B41 (a sort threshold).
- After a roadblock has ended, its cars wait until the local player is 350 m away. Until then nobody can call
  another.
- The damage of AI racers is only in the log, not on screen.
- An access violation at VA 0x5380E6 while the game starts is caught by the game itself and is harmless; it is
  the only entry in most `*.crash.jsonl` files.

Ideas:

- More backups: one race with only one active driver used 8 of 10. Change `QUOTA_SUPPORT`, for example to 15.
- Show the damage of the chased AI racer on screen.
- Move the tick logic into a DLL. The patches are ready for it; see the [Porting guide](PORTING.md).
