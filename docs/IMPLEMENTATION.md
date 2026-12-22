# Implementation and open questions

For another mod, start with the [Porting guide](PORTING.md). Older sections describe how a part began; where two disagree, the later section and the source are current.

## What the mod does

- A two-pilot LAN race has three AI racers, three civilian cars, four police patrols and four reserves. Each pilot owns two patrols and two reserves.
- Both pilots can receive the other pilot's patrols, roadblock cars, spike strips and helicopter. Radio announcements originate on either PC and are replayed through the host.
- r38 starts idle local patrols in separate sectors using track-native spawn records. It prefers opposite headings when suitable points exist. The game handles the transition from patrol to pursuit. r39 adds diagnostics for police motion during a pursuit.

## How it works

The Python launcher opens the 32-bit Windows game under the debugger and registers probes for the supported PC 242 executable. At grid construction it reads the confirmed human car selections and fills the remaining slots with native vehicles. Bot selections are deterministic across peers and are based on the host's car class. The vehicle budget stays at 16 after a crash was observed while allocating index 16.

The mod sends authenticated, race-scoped UDP messages on port 47852. The host supplies bot and traffic poses. Each pilot publishes the police units in its own group. Clients interpolate poses on playback and match each received car to a native game slot before updating its transform. The mod uses native placement and activation for police replicas and uses available native objects for spike strips and helicopters. This keeps collision participation possible. Collision equivalence still needs a test.

The host distributes radio events in order. A client submits its own native radio samples, and the host schedules their replay. Event retransmission avoids replaying duplicate packets. Position snapshots use a separate stream.

## What we still need to identify

- **Patrols that appear to spin their wheels in place.** r38 logs confirmed two native patrol starts on each PC and replica activation in both directions. They did not record movement per slot through the transition to pursuit. Compare r39 motion samples for the same owner and replica. A stationary owner points to native AI or a physical obstruction. A moving owner and stationary replica point to replication or rendering.
- **Two-car roadblocks and helicopters.** Some earlier tests showed only one replicated roadblock car. Record whether both native reserve units were created, transmitted and activated. Check the helicopter pool and verify visual results from both seats.
- **Host switching.** A previous session produced Windows socket error 10049 after the client became host while the INI still pointed to the previous host. Test promotion with the correct Radmin address and investigate automatic host discovery.
- **Race finish and distance.** Retest AI and traffic far apart, including when one player finishes first. Earlier logs showed positions arriving while players still reported flicker.
- **Observer.** Keep Observer separate from the two-driver baseline. Verify the radio there and document which physical replicas are visible.

## Be the Cop

On PC 242 the human constructors take the model and skin from fields `+0x3C` and `+0x40` in the native roster. The appearance lookup at VA `0x430610` selects the dedicated entry for skin `0x10`. On each PC the mod sets the slot 0 skin before construction and confirms the roster field and actor slot when the grid is ready. Actor `+0x1F34` holds the controller pointer.

Both cars use the human network controllers. The siren uses actor `+0x62B`, which is read by the native audio paths at VA `0x51AB08` and `0x51B2AC`. On the guest, the mod selects the native remote siren path for the host's audio candidate while the siren is on. The host's siren state and confirmed arrest travel through the acknowledged race event stream. The mode adds a marker to the LAN race signature so compatible peers must enable the mode together.

The host validates F8 against both drivers' native physics and race records for 180 consecutive simulation steps. On each PC, VA `0x503EE0` records the guest's arrest in the LAN race and owns the race result. A short-lived condition in the native `Hud_BustedOverlay` callback at VA `0x477711` displays the notice on both PCs. The HUD callback leaves the single-player arrest scene's state untouched.

## Be the Cop as a LAN race type

The host's server configuration dialog fills its Race Type toggle at VA `0x484141`–`0x4842A5` with two hard-coded items: text `0x13` with value 0 and text `0x16` with value 1. On Accept, VA `0x484B43` copies the selected value into the launch configuration at `+0x38` as the race kind. The lobby names race kinds at VA `0x4987D0`: 0 Single Race, 1 Lap Knockout, 2 Tournament, 3 Time Trial, 4 and 10 Quota (text `0x2BD`, "Be the Cop"), 5 Free Run, 6 Cop vs. Perp, 7 Point to Point, 8 Endurance, 9 Pursuit and Capture, 11 Advanced Pursuit and Capture, 12 Fox and 13 Hound.

The race factory at VA `0x501240` dispatches LAN races (subtype 5) to VA `0x5026B0`. That table builds kind 10 with the single-player Quota constructor at VA `0x4FB400`. Kinds 4, 6 and 8 fall back to the base race at VA `0x4F9AE0`, so Cop vs. Perp has no LAN constructor on PC.

`--lan-be-the-cop-menu` stops at VA `0x484288` after the stock items. It replays the Lap Knockout item block from VA `0x4841EA` once and replaces the pushed text id at VA `0x484209` with `0x2BD` and the value at VA `0x484218` with 10.

Race option `+0xBC` holds the host's class setting as the game's class enum (table at VA `0x6983A0`): `kClass1`–`kClass5` are 38–42, `kRandomClass` 43 and `kClassSame` 44. The LAN network setup copies it from the host on every PC, so the mod picks police and speeder cars from it deterministically.

Single-player Be the Cop on this build sets race options +0xA8 total 12, +0xAC police 5, +0xB0 humans 1, +0xB4 opponents 6, +0xB8 traffic 4, +0xBC 43 and +0xE8 1. The human row has +0x08 = 1 (police), model 7 (Crown Victoria) and skin 15. The grid builder at VA `0x4C8DE2` sends every row with +0x08 set to the police constructor at VA `0x4CA0E0`. A local human passes its controller index and drives the car. A row without a local controller index (-1), including a remote human, becomes an AI police car. Remote human police drivers therefore need their own construction path before two-PC Be the Cop can work.

The player's police support comes from VA `0x502A60(type, count)`, which stores counts at VA `0x72CB00 + 4 * type`: 8 roadblocks, 7 helicopters and 3 backup units. Top Cop events read them from `m_numRoadBlock`, `m_numCopter` and `m_numBackUp`. The single-player Be the Cop screen sets all three from config `+0x904`. A virtual race routine at VA `0x502C20` copies them into the race config at `+0x8DC + 4 * type`, and the HUD (VA `0x476230`) and race code (VA `0x4FEB76`, `0x503657`) read that copy through VA `0x5356A0`. The LAN race sets neither, so the HUD shows 0. The mod writes 10 of each (`QUOTA_SUPPORT`) to both places when it builds the roster and again when the grid is complete. In single player, support can only be called during a pursuit.

AI speeder rows on a LAN grid reach the network branch at VA `0x4C8E72` and are not built. The native-bot redirect to VA `0x4C8E57` builds them. AI police rows reach the police constructor; they stay hidden until the mod starts them.

The first two players who chose Police, in join order, drive police cars. A local police driver gets +0x08 and the police constructor with its controller. A remote police driver keeps its network row with the police car, because +0x08 would build it as AI police. With LAN Sync configured, the mod sets the sync roster to the human cars so that the host sends the AI speeders' poses, as for Single Race bots. Only the host starts the AI patrol, with the native patrol routine at VA `0xAB860` from the LAN client tick.

Busts in the Be the Cop race go through Quota vtable slot 31 at VA `0x4FB470` (police slot, suspect slot, time). The police code at VA `0x4A87EA` calls it after a bust. The mod captures that call on the PC where it happened. A guest reports it to the host over a new uplink (`GUEST_COP_EVENT`), and the host announces it as event 15 with target `(police + 1) * 24 + suspect`. Each other PC replays the same handler on its race. If the speeder's record is still racing after the replay, the host, which owns the AI speeders, also records the arrest with VA `0x503EE0`. A human speeder is arrested with F8 held for 180 steps within 15 m at or below 36 km/h, as in the F8 mode. The police PC reports event 16, and the speeder's own PC applies VA `0x503EE0`. The AI patrol's pose reaches the guest through the physical-patrol path of `--native-lan-police`. The race record helper accepts the Quota vtable `0x664828`, so a human speeder busted by AI police is reported as in Single Race.

With two humans, Be the Cop uses the paired-pursuit path: the AI police rows (two AI cops, a backup car for each cop, reserves) are shared between host and guest (`quota_host_units`), so each PC calls backup and roadblocks from its own reserves and sends the result to the other, and police radio is captured on both. The race end routine (vtable slot 3, VA `0x4FD1E0`) is shared with Single Race; on LAN only the host runs it past VA `0x4FD219`, and guests follow the network phase. The host defers every native end until each speeder's record is finished or busted, then calls the routine with 4 seconds.

With a police driver on the grid, the AI spawn at VA `0x4C9DB0` gives speeders the Quota perp controller (prototype 5), and the Be the Cop race releases perps one at a time. As in Hot Pursuit on PS2, the mod clears that flag at the spawn call (VA `0x4C8E6B`, byte at `[esp+0xC]`), so speeders are stock racers (prototype 0, profile 3) that all race to the finish. The Quota bust handler leaves the speeder's record racing, so the race end counts captured busts.

The Quota race leaves vtable slot 30 (lap completed, VA `0x4FB600`) empty, so racers never finish there. For speeder slots the mod redirects it to the Single Race handler at VA `0x4FEBC0`, which records laps and the finish. Police slots keep the empty handler. The race shows one car at a time, so after the start the mod enables every hidden, unbusted speeder through its controller (actor `+0x1F34`, linked back through `+0x170`) with VA `0x4CC920`, and logs each speeder's state as `lan_quota_speeder`.

Roles: see "Cops vs racers" below. The first two players who chose Police drive police cars; AI racers fill the free places.

## Losing a pursuit by distance

Two static suspect entries (VA 0x7030B0 and 0x703124, 0x74 bytes each) describe the active pursuits: +0x2C is the suspect's controller (its +0x170 the actor), +0x58 the state (0 none, 1 starting, 2 chased, 3 being arrested) and +0x60 the index of its roadblock (-1 when none). The police manager (static object VA 0x703348, pursuit array at +0x84) ends a pursuit as escaped with `thiscall` VA 0x4AC6E0(entry) (`ret 4`): it calls the pursuit's end at 0x4AEC10, which posts cop event 7 (`CopEventSpeederEscaped`) to every pursuing unit and releases the helicopter, then clears the entry. The native game never lets a racer escape a human police driver in this race, so the client tick does: when every car of that pursuit (its units +0x1C, count +0x28) is farther than 250 m (`QUOTA_LOSE_DISTANCE`) from the speeder for 5 s (`QUOTA_LOSE_SECONDS`), it marks the entry escaped (state 3, see below) and logs `lan_quota_pursuit_lost`.

## Busted racers are out; AI racers do not reset

The Quota bust handler (vtable slot 31, VA 0x4FB470) takes (police, suspect, time) but books the arrest on the police car's record only, so an AI racer that was busted reset onto the track and raced on. After it runs (probe at its entry; the arrest is queued and handled on the next client tick), the PC that owns the AI (solo or LAN host) calls the LAN race's busted routine VA 0x503EE0 for the suspect: bust count +0x20 and DNF time +0x374 on the racer record, then VA 0x5006C0 takes the car out of the race, as an eliminated car in Lap Knockout. The race-end call it can make is deferred by the Be the Cop end rule.

AI cars reset themselves in VA 0x4C3B80 / 0x4C3CF0 when (race clock - controller+0x25C) exceeds `Racer.ManualResetTime` (AI tunables at [0x83C024]+0x4C, +0x14A1C; `Racer.ResetSpeedMPH` +0x14A20, `Racer.FastResetDist` +0x14A24). Each client tick writes the race clock to +0x25C of every AI racer's controller, so a crashed or stuck racer stays where it is and can be arrested. AI police keep resetting normally.

The speeders are enabled once at the start (VA 0x4CC920); after that the game hides and shows far cars itself. The first tick logs `lan_quota_start_positions` (police driver and racers).

## Support: 10 of each, icons on LAN

Backup, helicopter and roadblock start at 10 each (`QUOTA_SUPPORT`). The top-left icons are HudStaticArt widgets (`HSA_IND_BACKUP`, `HSA_IND_HELI`, `HSA_IND_ROADBLOCKS` in `pc.view.hud.1p.view`); VA 0x476736 shows them only for a police player outside a network game (`jne` at VA 0x476755 after VA 0x4E49A0). The mod replaces that `jne` with two `nop`s in the running game when it sets the support counts, so the icons show next to the counts on LAN. Nothing is changed on disk.

Solo (`--lan-be-the-cop-menu` without a sync peer) runs the same Be the Cop client tick as LAN (`_quota_tick`): end rule, pursuit escape, busted racers out of the race, AI racers held from resetting.

## Normal start grid, police ahead

VA 0x41B290 builds the start positions (world+0x2BC, 12 bytes per grid index) and matrices (world+0x3DC, 36 bytes each). When every human row is police (+0x00 and +0x08 set) and there are AI racers, it uses the Hot Pursuit layout: the police at the police spawn points and the racers spread evenly around the whole track. The mod clears the human police flags at its entry (probe at VA 0x41B290), so the racers line up on the normal start grid, and sets them again at its returns (VA 0x41AFFF, 0x41B14E). There it moves the human police drivers' grid entries 300 m (`QUOTA_POLICE_LEAD`) ahead of the leading racer (the one furthest along the racing line, which runs in the race direction) along the racing line: spline [0x722F88] -> data +0x1C, node count +0x14, nodes +0x20 (x, y, -z floats; VA 0x4D8A90, 0x4D8CB0), walked in the race direction (back of the grid to its front). The nodes are flat (y = 0), so the police car starts 25 m above the highest racer and drops onto the road. The matrix is the leading racer's, turned about the vertical by the change of road direction; a second police driver waits 25 m further. Log: `lan_quota_police_starts`.

## Lost suspect on the radio

The mod does what single player does when a racer gets away: VA 0x4A8C20 (thiscall entry, `ret 4`) with result 2 (VA 0x4A8970: +0x5C = 2, state 0; result 1 is the arrest, state 3, which the game books as a bust), then the pursuit ends (VA 0x4AC6E0). The got-away radio call (VA 0x4A8A60: event 8, police channel [speech+0x44], ninth argument 2) is skipped by the game in Be the Cop races, so the mod makes it (log `lan_quota_escape_radio`).

## Race end: finished racers

The lap probe works out when the LAN lap handler finishes a racer (lap reaching config+0xE4, or the first lap on a point-to-point track) and counts it as finished for the end rule, so the race ends for the police drivers once every racer has finished or been busted.

## Arrest bar

The cuffometer (`WCuffometer`, update VA 0x453A40) shows the viewer car's own bust meter, read through VA 0x414100 (controller suspect state +0x34: +0x14 progress over +0x10 needed), and hides itself in race kinds 10 and 4. While the local police driver's pursuit chases a racer (police controller c: pursuit [c + [[c+4]+0x10] + 0xC], suspect controller +0x2C, actor +0x170), a cave after the viewer lookup (VA 0x453A55, `cuffo_code`) puts that racer's actor in ecx and `[ebp-0x10]`, clears esi and resumes at the meter read (VA 0x453A8C), so the bar fills as that racer is being busted. It is code in the game, not a breakpoint: the breakpoints here stopped the game several times for every picture. A human racer is busted by damage, so his bar, on his own screen while he is chased and on that of the driver who chases him, goes on at VA 0x453AB0 with a meter of the mod's own that holds the damage. Only the chasing PC knows the pursuit and its stars, and only the racer's PC the damage: they tell each other ten times a second (`CHASES`, rows of slot, stars, damage; dropped after 0.6 s). Log: `lan_quota_chased`.

## AI patrol

The AI patrols start 50 m (`QUOTA_PATROL_LEAD`) beyond the last police driver on the racing line, 25 m apart: the start-grid planner computes their points with the drivers', and the host places each patrol once with the native police placement (VA 0x4A6380, position and rotation arrays) as soon as it exists in the running race (log `lan_quota_patrol_start`); the moving-patrol seed leaves it there and the hunt waits until both are placed (at most 5 s). Before, the stock patrol started among the racers and took one at the line.

The roster has two AI police patrols (grid 10, 11), the backup cars and the reserves (see "Every cop its own unit"). Each patrol is started on the client tick at a track spawn point away from the racers; they chase racers like the police drivers do, and a bust by an AI unit goes through the same Quota bust handler, so the racer is taken out of the race.

## Sirens and the map on both PCs

- Paint of the AI racers: the AI spawn (VA 0x4C9DB0) picks it with the game's own random numbers (VA 0x430650), so each PC saw another colour. `racer_paint_code` gives the slot's number from a table drawn from the line-up, the same on every PC.
- Siren: actor+0x62B, for the sound (VA 0x51B29F), the roof lights (VA 0x42C0BD) and the mod's map icons. The game sets it when a pursuit starts and never sends it, so the copies on the other PC were silent. Each PC sends the sirens of the cars it runs ten times a second (`CHASES`, one bit a slot) and sets them on its copies (`_quota_sirens`, log `lan_quota_sirens`). The sound code played a siren only for cars it built as police (type 3); `siren_code` lets a remote police driver have one. The horn (+0x629) of a human driver is in the game's own network data (VA 0x4DC058).
- Map: `HudMap` (VA 0x474250) draws each controller kind with its own shape: 0 AI racer, 1 this driver, 2 local police driver, 3 AI police, 5 perp, 6 remote player. An AI police car was drawn only while it chased the viewer's own suspect (VA 0x4741E0), and a remote police driver had a racer's icon. `radar_code` draws every police car with its siren on, gives the other PC's cars the police shape (map+0x1D8) and blue, and lets them flash while the siren is on.

## Stars on the arrest bar

The cuffometer lights `[state+0]` of its five stars (`[ebp-8]` at VA 0x453B0C). While it shows a chased racer, a second cave there sets the count from the kinds of support called since that pursuit started (`SUPPORT_STARS`): backup 1, helicopter 2, roadblock or spikes 2, each kind once, so five with all three. The race allows config+0x8DC+4*type calls of each kind (VA 0x5356A0) and counts each driver's calls on its race record (race+0x248+slot*0x3DC), +0x37C+4*type: VA 0x503630 adds a call, VA 0x503680 takes a failed one back; the allowed counts themselves never go down; `lan_quota_stars` logs each change and `lan_quota_support` every change of the units left.

## Every cop its own unit

- Cars: a backup call (VA 0x4AB6C0) takes the first idle car of the police manager's patrol list (manager+0x00, count +0x50), roadblocks two cars of the reserve list (+0x20, count +0x52, at most 4). The AI cops are the first two cars of the patrol list, so a driver's backup was an AI cop, and with both chasing there was none. The roster adds patrol-list cars that are never sent on patrol, one for each cop: the drivers' first, then the AI cops'.
- Line-up, the same for any mix of players: six racers (`QUOTA_RACERS`, human racers take AI places), up to two police drivers, two AI cops, a backup car for each of them, and the places left of the 16, at most four, for roadblocks. The game has three kinds of roadblock (VA 0x4ABED0, entry+0x10): 0 a car and a strip, 1 two cars, 2 two cars and a strip; it does without the second car when none is free. The driver's call before it (VA 0x4C2440) does not: it wants two free cars, and the mod counts only this PC's own (VA 0x4AB7C0), so with two police drivers every call was refused. `roadblock_call_code` accepts one; the kind is then a car and a strip, never a lone car. With two police drivers one car per PC is left, so there it is one car, with or without a strip.
- `cop_units_code` (page allocated in the game, jump at VA 0x4AB6C0): the backup car is chosen by the pursuit's first unit (entry+0x1C); an occupied one refuses the call. Off (the game's own code) when the patrol list has another length and in other races.
- Radio numbers: VA 0x524BE0 gives a new AI pursuit the first channel neither +0x40 nor +0x44 uses, which is 0, the driver's own; VA 0x5261F0 returns -1 for an AI unit, which its callers turn into 0. Both now give AI cop n (controller+0x234) channel drivers + n, at most 3. Channels 0-3 have different unit numbers (table VA 0x6A35B0).
- AI cops' own calls (`_quota_ai_call_action`): the game never calls support against AI racers. While an AI cop leads a pursuit it calls backup after 8 s (VA 0x4A8BB0), spikes / cars / both after 18 s (entry+0x10, VA 0x4ABED0) and the helicopter after 30 s (entry+0x14 = 1, sent by VA 0x4ACB10), each once per pursuit and at most 10 per race. A roadblock only when all four reserves are free, so a full set stays for the driver. The helicopters come from the track (VA 0x4B3D50, at most two; count logged as `lan_quota_helicopters`): whoever calls first keeps it, and it leaves with the pursuit, after its barrels (the game, VA 0x4B3162) or at the latest after 45 s (`QUOTA_HELICOPTER_SECONDS`, VA 0x4A8D00), for the driver and the AI cops alike; then any cop can call it. A refused call is not counted (VA 0x4FEBA0). Log: `lan_quota_helicopter` (taken by radio channel, left after seconds). The game places a backup car behind its cop, on the road and out of sight: at least 100 m from the player (VA 0x4AD480, 0x4CD1B0). `lan_quota_backup_place` logs where it is 3 s after the call. Log: `lan_quota_ai_call`; status in the roster entry's `cop_units` and `backups`.

## Two PCs: whose unit is it

Each PC runs one AI cop with its backup car, its own driver's backup car and every other roadblock car (`quota_host_units`, `local_patrol_slots`); the other PC's stand in its game as copies.

- `_owns_unit` decides who places an AI cop, lets it hunt and calls its helicopter. Before, the host asked for the guest's AI cop too, whose copy never followed the racer.
- The game's own picks take the first idle unit of a list, copies included, so a driver's backup could be a copy and a roadblock had one car. `cop_units_code` makes them skip the other PC's units (data +0x18) and refuses a pursuit of the other police driver (data +0x28).
- Radio: each driver has his own channel (0 for the first police driver, 1 for the second), and both PCs put the four unit numbers (VA 0x6A35B0) in the same order.
- The host keeps the AI racers' damage. A racer with a police car of the other PC within 250 m counts as chased: it is not repaired and its tyres stay flat.
- With two PCs an AI cop calls its backup and the helicopter; roadblocks only on a PC without a police driver. Log: `lan_quota_other_units`.

## AI police hunt racers

The police manager tracks two suspects at a time (VA 0x7030B0, 0x703124) and starts a pursuit only when a police controller asks for one through vtable slot 57 (+0xE4), RequestPursuit(suspect controller, 0): VA 0x4C1C90 for the police driver (siren on the closest car ahead, VA 0x4C2090), VA 0x4A9CD0 for an AI police car (vtable VA 0x6625B0); both go to the manager's VA 0x4AAC10. A controller's pursuit is `[c + [[c+4]+0x10] + 0xC]` (0 when none). The AI patrols never ask for racers on their own in Be the Cop, so once a second the PC that owns the AI (solo or LAN host) lets each idle patrol (its slot 57 checked to be VA 0x4A9CD0) within 80 m (`QUOTA_AI_SIGHT`) of a racer nobody chases ask for that pursuit. With the suspect table moved to four entries (below) the patrols hunt while fewer than four racers are chased and clear the one-pursuit lock first; on the stock table only while no racer is chased, so a police driver always has a pursuit free. The manager refuses a pursuit when it already runs two (+0x58) or both suspect entries are taken; `lan_quota_ai_pursuit` logs the answer, the active count and the entries.

Four pursuits: the suspects live in a static array of two 0x74-byte C++ entries (VA 0x7030B0..0x703198, vtable 0x66253C, plain data). At the roster setup of the first Be the Cop race the mod allocates four entries in the game (VirtualAllocEx), copies the two and an idle one twice, and rewrites every code reference: 33 base and loop-end immediates (`SUSPECT_REFS`, including the +0x58 clear loop at VA 0x4ABD80 and the +0x2C update loop at VA 0x4ABDA0 with their ends 0x7031F0 / 0x7031C4), and the three `cmp ax, 2` limits (VA 0x4AAB37, 0x4AAB77 entry accessors; VA 0x4AAC90 active pursuits in manager+0x58) become 4. `byte ptr [0x703198]` reads at VA 0x4AA6D3 / 0x4AAB1B are a separate variable and stay. Every old value is checked first; on a mismatch, or with a pursuit active, nothing is written. Log: `suspects` in the roster entry. Two police drivers and two AI patrols can each run a pursuit.

One-pursuit lock: VA 0x4AAC10 refuses a pursuit on a Quota-style suspect while the byte at VA 0x70319A (or 0x70319B) is set and sets it when such a pursuit starts, so once the AI patrol chased a racer the police driver could not start his own. The siren assist clears both bytes before its request. After its own arrest an AI cop asks for nobody for 10 s (`QUOTA_AI_REST_SECONDS`): in a pile-up one arrested four racers within half a minute.

Siren assist: the police driver's own target pick (VA 0x4C2090) runs once per key press and takes only a car ahead within a narrow angle. While the siren is on (actor+0x62B) without a pursuit, the mod asks through VA 0x4C1C90 for the nearest free racer within 120 m, in any direction. Log: `lan_quota_ai_pursuit`. A pursuit is lost when the racer stays 250 m from every car of that pursuit.


## Cops vs racers

Each player picks a role in the LAN Choose Car dialog (`pc\pc.dlg.client.choosecar`, vtable 0x663AD0, init VA 0x4DEF60). The car list is the game's own, already limited to the host's class (option 0xF; the Crown Victoria is never listed).

- Role toggle: at launch with `--lan-be-the-cop-menu` the mod adds a hidden `<ROLE>.ToggleButton` ("Cop vs. Perp", below Transmission) to the game copy's `FrontEnd\gui\GUI.viv` (BIGF; the dialog text is appended and only its directory entry and the archive size change; `GUI.viv.orig` is kept; never in Program Files). Log: `role_gui`.
- Filling it: when the dialog's init reaches VA 0x4DF3ED (edi = dialog) the mod calls VA 0x58F4E0 (find control by name, "<ROLE>" in a scratch page), points the dialog's transmission field (+0x12C) at the toggle and replays the transmission item block VA 0x4DF23F with texts 0x6A1 "Racer" (value 0) and 0x18 "Police" (value 1); the block selects item 0. Then +0x12C is restored and GS_HIDE (2) cleared in the toggle's style (+0x3C). Log: `role_toggle`.
- Choose Car (VA 0x4DF8E0, result 2) builds the player's roster row on the stack: at VA 0x4DF9A5 the mod reads the toggle (VA 0x4911E0) and, for Police, writes skin 0x10 (the mod's mark for Police) to the row's +0x40. The row reaches every PC with the roster. Log: `role_choice`.
- Appearance: the car record has two special liveries (VA 0x430610): 0x0F is the police car (+0x438), used by the local police constructor (VA 0x4CA338) whatever the row says, 0x10 the Hot Pursuit car (+0x404). A remote player is built from the row's skin (VA 0x4C9AE0), so the setup writes 0x0F to every police driver's row; with 0x10 each player saw the other in a normal car.
- Roster: the first two humans with skin 0x10 are police drivers, in join order; a police driver keeps the chosen car when the race's class has its police version, else gets a random police car of the class (Diablo or Murcielago without a class). A third Police choice races with its skin reset to 0. Nobody choosing Police: everyone races against the AI police. In other LAN race types a skin 0x10 is reset to 0 at race setup.
- Busting a human racer (`_quota_damage_tick`, his own PC) follows the rules of the AI racers in the next point: the jolt of a hit, at most 20 %, half from AI cops and backup cars, 20 % for crashing into a roadblock car, nothing for spikes, repaired 1 % a second while nobody chases him. Before, a contact cost 1 % per km/h of relative speed without a limit: one hit took 84.6 %. Copies of the other PC's cars may push without a jolt, so a new contact counts at least 0.25 % per km/h of closing speed above 8 km/h, at most 10 % (`QUOTA_TOUCH_RATE`, `QUOTA_TOUCH_MOST`), when the two centres would pass within 2 m of each other (`QUOTA_TOUCH_REACH`): driving through the gap of a roadblock is not a crash. Held in contact below 29 km/h: 25 % a second, not by a parked roadblock car. Hidden cars (body+0x2D8 = 0) do nothing. Unlike an AI racer he keeps his full speed. At 100 % he is eliminated and the arrest (QUOTA_ARREST) goes to the police car with the most damage. Logs: `lan_quota_hit` (jolt, closing speed, amount), `lan_quota_damage`, `lan_quota_damage_bust`.
- Damage of AI racers (`_quota_ai_damage_action`, the PC that owns the AI): a hit is the jolt itself, the change of the racer's horizontal speed beyond 35 m/s2 (`AI_HIT_GRIP`) while a police car in use is within 6.5 m; a close pass costs nothing, being pushed into a wall counts. 0.75 % per km/h of jolt above 4 km/h, at most 20 %; half from AI cops and backup cars; 20 % for a roadblock car (a jolt of at least 10 km/h); spikes burst tyres (actor+0x1F10) and cost no damage. From 25 / 50 / 75 % on the racer drives at 93 / 85 / 75 % of the speed it wants: a jump at VA 0x4A5140 in the AI cars' driving routine (VA 0x4A50E0, vtable +0x84) multiplies the wanted speed for the controllers in the mod's table. While nobody chases it, 1 % a second is repaired. At 100 % the game's own arrest runs (VA 0x4A8C20 with 1), so the bust goes to the cop leading that pursuit, whoever did the most damage (logged as `most_by`). The game's arrest is a little easier: tunables Cop.Bust.speed / Cop.Bust.time ([game+0x4C]+0x14A4C / +0x14A50, racetune.ini 10 mph and 3 s) become 18.6 mph (30 km/h) and 2 s. Logs: `lan_quota_ai_damage`, `lan_quota_ai_speed`, `lan_quota_ai_damage_bust`.

- Spikes: the game's spike test (VA 0x4C2FC0) skips a racer without a pursuit (`jne` at VA 0x4C2FE1). In Be the Cop it is a `jmp`, so a strip flattens the tyres of every racer that drives over it; other races get the original code back. A racer that stays 15 s (`TYRE_REPAIR_SECONDS`) without a pursuit gets its tyres back as in the game's car reset (VA 0x4290A0: actor+0x1F10 = 0, +0x1F14 = -1; controller+0x244 = 0). Each PC does it for the racers it drives. Log: `lan_quota_tyres` (flat, repaired). The test runs in the think step (vtable +0xA0, called at VA 0x4A5075) of human racers and of single player's speeders (vtable VA 0x663080), not of stock AI racers (VA 0x662DB8), which race here, so no log of a race had a burst tyre of theirs; `racer_spikes_code` runs it for them. The strip test (VA 0x4C7430) bursts exactly the wheels that go over it. 600 ticks after that the game holds a human racer's brake (VA 0x4C156B); his burst time (+0x1F14) is kept younger, so that he can still get away on the rims. Each PC sends the flat tyres of the racers it runs with the sirens (`CAR_STATE`, four bits a slot) and the copies follow, burst and repaired (`_quota_copy_tyres`).

- HUD message line in the Setup Phase: in a LAN Be the Cop race the HUD's message line (`<TITLE_1>`, centre) shows "Busted!" behind the Choose Car dialog. Its GUI event handler (VA 0x476E60, "HudView_Message", cdecl, event 0x15 each frame) sets it. Until the race runs (network phase 5) the mod sets GS_HIDE on the line and skips the handler; at phase 5 it clears GS_HIDE and stops watching until the next lobby (`lan_server_defaults`). The authored text "Busted!" in `pc\pc.view.hud.1p` is also blanked in GUI.viv.

- Catch-up (F6, police drivers): at most once every 10 s, F6 writes the driver's body pose (+0x2A8 position and rotation, +0x48 its transpose, velocity +0x08 zero) 300 m (`QUOTA_POLICE_LEAD`) ahead of the leading racer still racing, on the racing line, turned along the road from the leader's rotation and 1 m (`QUOTA_CATCH_UP_CLEARANCE`) above the road. The road height comes from the whole-map meshes (`ground_heights`, the game's cell lookup and face test), the face nearest the racing line's height; with no road there, 280, 320, 260 or 340 m are tried. The game moves its three loaded compartments one neighbour at a time, so before the car is placed the mod calls the game's own load around a new place (VA 0x4396A0, as its car reset does at VA 0x4F0FF7), which can pause the game for a moment. In a pursuit it goes 150 m (`QUOTA_CATCH_UP_CHASE_LEADS`) ahead of the chased racer instead, so the pursuit goes on. Without mesh data it falls back to 12 m (`QUOTA_CATCH_UP_LIFT`) above the leader's height and no load. The leader is the racer furthest along the line, laps counted from the lap callback. Log: `lan_quota_catch_up`.

- Map at the start: the game loads the start line's sector and its neighbours. A driver who starts farther on had no walls and no drawn map around him, so in the first ticks the mod asks for the sector he stands in (`_quota_start_map`, VA 0x4396A0 as for F6; log `lan_quota_start_map`).
- Police driver starts: the first 300 m ahead of the leading racer, the second another 500 m on (`QUOTA_SECOND_DRIVER`, at most a third of the lap), each on the road: its height is followed from the leader through the ground meshes in 50 m steps (`_road_height_ahead`), so that a bridge is not taken for the road. Each driver has one AI cop ahead of him. F6 uses different distances for the two.
- AI patrol starts: single player's own police spawn points (the police manager's pool, VA 0x703348+0x5C: records of position and quaternion), the first ones ahead of the police driver on the racing line, at least 35 m (`QUOTA_PATROL_MIN_GAP`) from the driver and from each other, at the point's road height, turned along the road. Without such points: the planned points at the landed driver's height. Log: `lan_quota_patrol_spawns`.
- Lost-suspect radio voice: the chasing player's own channel (VA 0x5261F0: 0 for player one [+0x148C4], 1 for player two [+0x148C8]), taken before the pursuit ends, so the line is in the voice of the unit number the player was given; an AI unit's pursuit uses the police channel [speech+0x44].

- Whole-map ground: the game loads every compartment's visuals (`compNN.o`) with the track, but the drivable surface (`mesh.sim` in `compNN.viv`) only for three compartments around the local player (plus one read ahead), and its ground query (VA 0x43B140) looks only in those. When a track has loaded (VA 0x43943D) the mod reads every compartment's mesh.sim from the game copy, fixes its pointers as VA 0x43C540 does and writes them to its own memory; the query's not-found exit (VA 0x43B2FE) jumps to a loop over all of them with the game's own cell lookup (VA 0x43BA80) and face test (VA 0x43AE10). Where the game found ground, the answer is the same. The streaming, camera and other users of the three compartments (VA 0x4397A0) are unchanged. An unknown track sets the count to 0. Log: `whole_map_ground` (status `loaded`, compartments, bytes).

## Helicopter of the other PC

- The helicopter's constructor (VA 0x4B12A0) leaves vtable VA 0x662918; VA 0x6629D0 is only its base class. The mod looked for the latter, never found a helicopter and never sent one (`helicopter_pool` was empty in every log).
- It is switched on and off with its own routine VA 0x4B1C60 (no physics, body and rotors shown), not with the general VA 0x4CC920.
- A copy has no pursuit and no place on the road, so the game's flight step (called at VA 0x4B4391) and thinking steps (VA 0x4B1A60, 0x4B2550) must not run for it: `helicopter_code` skips them for the listed helicopters and only updates the picture and the rotors (VA 0x433870, 0x4B25C0, 0x4B2880).
- It is sent until it has flown off, not only while it chases. The track has one helicopter, so while the copy is shown it is reserved here too: the whole LAN race shares it. Log: `lan_helicopter_copy`.

## What the breakpoints cost

`lan_frame_cost`, every ten seconds of a race: pictures a second, the middle, worst 1 % and longest time between two, how many took over 50 ms, the share of the time spent in the mod, stops a second and the six costliest probes as [stops a second, ms a second].

On the first measured race the mod held the game for 10 ms of every 16.7 ms frame. What brought that down:

- The game's threads stand still during a stop, so `PageCache` (capture_hp2_crash.py) reads each memory page once a stop instead of one call per value; the mod's own writes go into it too.
- The breakpoints met in every frame (VA 0x4DBEBB, 0x4D021C) stay in place: `_step_over` does the instruction below them itself (`movsx eax, word [ebx+0x17C]`, `test bl, bl`). Before, each cost a second stop to set it again.
- `_quota_slow_tick` runs twenty times a second; only damage, arrests and keys are looked at in every frame.
- A radio line sends its event alone, not a whole extra tick.
- The log is written by a thread of its own (`LogWriter`). Opening the file for every line cost 4 to 8 ms, more as it grew, and a radio message writes up to ten lines at once: the longest frames, 50 to 115 ms, were that.
- The police speech archives are read through once when the game starts, and a clip is identified only once.

Measured on the host after the first four: 16 to 25 % of the time instead of 60 to 75 %.

`lan_frame_cost` also gives `mod_in_longest` (what the mod did in the longest frame), `tick_parts` (ms a second for each part of the tick) and `pages_per_frame`.

## A player arrested on his own PC

A human racer is busted by damage on his own PC, which tells the others (`QUOTA_ARREST`). They take him out as well: nobody starts on him again, a pursuit of the credited driver ends with the usual arrest (VA 0x4A8C20, result 1), any other pursuit of him ends silently (`quota_drop`), then the race records him as busted. Log: `lan_quota_finished_elsewhere`. Before, only his own PC acted on it, and the police driver went on chasing the parked car.

## Logs of the second PC

`upload-log.bat` on the laptop sends the logs of the last two weeks (at most 40) to `download-log.bat` on the host, over TCP port 47852, into `logs\laptop`. Both sides prove that they have the key of `HP2 LAN Sync.ini` (HMAC over fresh numbers); only files named like a log are accepted (Mod/log_transfer.py).

## Roadblocks on the other PC

- The logs of both PCs showed roadblocks whose cars came up on the other PC only once their spikes were gone. The game lays a placed strip on the road (VA 0x4C7390 calls 0x4C7B00), so the strip's own place never matched the received one, and the mod placed it again in every frame. A frame has one such call, so the cars never got theirs. The received place is now compared with the one asked for last.
- Copies of another PC's police cars start pursuits of their own in this game (`native_police_pursuit_started`, `owner` false) and could arrest a racer a second time. The bust routine (VA 0x4FB470) is skipped for them, log `lan_quota_copy_bust`: the PC that runs the car says whom it arrests.
