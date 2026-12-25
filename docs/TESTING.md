# Testing on two PCs

## Setup

1. On each PC, put your own isolated HP2 PC 242 copy in `Joc/`. The mod expects its executable to be named `Joc/HP2RampTest.exe` and verifies the supported executable hash at launch.
2. Copy `HP2 LAN Sync.example.ini` to `HP2 LAN Sync.ini` on both PCs. In `host`, set the IPv4 address of the PC hosting this session; the router and the Radmin address may both stand there with a comma between, as `setup-lan-host.bat` writes them. If it is wrong, the PCs still look for each other by broadcast. Keep PC1 as host for the baseline. If the host changes, set the new host address on both machines before starting the game.
3. Generate one fresh 32-byte key with `py -3 -c "import secrets; print(secrets.token_hex(32))"`. Enter the same 64 hexadecimal characters into `key` on both PCs. Exchange the key privately.
4. Connect both PCs to the same router or Radmin network and run `permite-firewall.bat` once on each (UDP 47852). With the game closed, run `testeaza-conexiunea.bat` on both. A successful test confirms traffic in both directions.

## Launch and reproduce

From the checkout root on each PC:

```powershell
py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --native-lan-bot --native-lan-traffic --native-lan-police
```

The optional C# launcher expects a local `Python/python.exe` and the same game and INI paths. To build it on a Windows machine with the .NET Framework compiler:

```powershell
& "$env:WINDIR/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /target:winexe /reference:System.Windows.Forms.dll '/out:Need for Speed Hot Pursuit 2 LAN.exe' HP2LanLauncher.cs
```

- Start a LAN Single Race with two pilots on the same revision. Test both orders of confirming the car selection if you are checking grid regressions.
- Drive far apart. Trigger a pursuit on each PC. Note the patrol slots if visible and record the time when a police car stops moving while its wheels spin.
- Compare both players' views of each patrol, the two cars in a roadblock, spike strips, helicopter and radio. Record individual results, since the logs alone cannot establish what appeared on screen or whether a collision occurred.
- Let one player finish first and check that bots and traffic continue moving on the remaining player's screen.

## Collect logs

Each PC writes `lan-five-four-*.jsonl` and, when an exception is captured, a corresponding `*.crash.jsonl` in the checkout's `logs\` folder. Keep both machines' logs for the same run and note which PC hosted. Share selected logs after reviewing their contents.

- `grid_complete` and `lan_sync_active` confirm the grid and the active synchronization role.
- `lan_pursuit_hazards_sent`, `lan_pursuit_hazards_received` and `lan_pursuit_replicas` show which patrol and hazard slots were sent, received and replicated.
- `native_police_pursuit_started.police_slot` identifies the patrol entering pursuit when available.
- `lan_pursuit_motion` samples movement about every two seconds. Match the same slot on its owner and replica. Movement on the owner with a stationary replica points to client reproduction. A stationary owner calls for investigation of native AI or a physical obstruction. A stopped car alone does not establish a bug.
- `lan_police_radio` records offered or replayed audio. `lan_sync_quality` records packet and event gaps.

r38 logs confirmed seeded patrols and cross-PC replication. Sustained movement and the reports of wheel spin during a pursuit need a matching r39 capture from both PCs.

## Be the Cop (first version, F7 and F8 in a Single Race)

Configure LAN Sync on both PCs and launch the same checkout with the mode enabled.

```powershell
py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --lan-be-the-cop
```

The launch command isolates the two drivers for the first check. The mode can also be combined with the bot, traffic, and AI police flags. The rebuilt Windows launcher accepts `--lan-be-the-cop` as an argument.

1. Start a LAN Single Race with two drivers. Have the host select the Corvette Z06 or Mustang Cobra R.
2. Press **F7** on the host. Check that the host's siren sounds and the guest hears it when nearby. Press **F7** again to switch it off.
3. Switch the siren back on. Bring both cars within 15 m and keep both at or below 36 km/h. Hold **F8** on the host for three seconds of race simulation. Both screens should show **Busted** and the guest should be eliminated.
4. Repeat with the guest outside the radius, moving too fast, or after the guest has finished. Check that no arrest is recorded. Release **F8** early in another run and check that the next hold starts from zero.

`grid_complete` should report `roster_skin: 16`, `actor_ready: true`, and `be_the_cop_controls: true` in the LAN Sync details on both PCs. A successful arrest records one `lan_manual_arrest` per PC. `lan_manual_arrest_hud` confirms the native widget's display condition was supplied. Check both screens and the guest's race result in the live test.

## Be the Cop in the LAN Race Type list

This adds the single-player Be the Cop mode (native race kind 10, Quota) to the host's **Race Type** list next to Single Race and Lap Knockout. It is the first step toward the planned mode with up to two human police drivers. It does not combine with `--lan-be-the-cop`, which uses Single Race.

```powershell
py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --lan-be-the-cop-menu
```

1. On the host, open the LAN server configuration. **Race Type** should offer Single Race, Lap Knockout and Be the Cop. Select Be the Cop and accept.
2. Check that the guest's server list shows the race type as Be the Cop.
3. Start with the host alone, then with both PCs. Record which car each player drives, whether each player is a police car, whether AI speeders appear, and whether tickets, the timer and the results screen work on both screens.

The mod rebuilds the roster the way single-player Be the Cop does. The first two players who chose Police, in join order, drive police cars; everybody else races. Police cars are random police models of the class set by the host. A class without a police model, or a race without a class, uses the Lamborghini Diablo or Murcielago. Two AI cops, a backup car for every cop, two roadblock cars and AI racers up to six racers join. The speeders are random racers of the same class, or class 2 without one. As in Hot Pursuit on PS2, all speeders race from the start; a police driver switches on the siren near one to start a pursuit and busts it. All cops share ten backups, ten roadblocks and ten helicopters. After the start, the host sends the AI patrols out from a track spawn point at least 70 m from every car.

For two PCs, configure `HP2 LAN Sync.ini` on both and launch without `--lan-sync-settings`, so that the host sends the AI speeders' positions:

```powershell
py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --lan-be-the-cop-menu
```

With two police drivers, the race uses the paired-pursuit path of the LAN mod. Each PC runs one AI cop and its driver's backup car, the two roadblock cars go to whoever calls first, and each PC sends its own pursuit, roadblocks, spikes and helicopter to the other. Police radio plays on both PCs. The race ends four seconds after every speeder has finished or been busted. Until then the host holds back the game's own end, including the time limit.

Record on both screens: who drives a police car, whether the speeders appear in the same places, and whether each police driver can call support and bust a speeder. Check that each player sees the other's pursuit, backup, roadblock and helicopter and hears the radio. Logs: `lan_sync_active` with `police_scope: paired`, `lan_pursuit_hazards_sent`, `lan_pursuit_hazards_received`, `lan_police_radio`, `lan_race_end_check` with `deferred`, and `lan_quota_race_end` on the host.

Pursuit loss: start a pursuit, then let the speeder pull more than 250 m ahead (or stop the police car) for 5 seconds. The pursuit ends as an escape (radio: suspect escaped, helicopter leaves) and the log shows `lan_quota_pursuit_lost` with the suspect slot and distance. Re-activating the siren near the speeder starts a new pursuit, but never of a racer who has been arrested.

Bust: a busted AI racer stops and leaves the race (log `lan_quota_bust_applied`, then `lan_quota_arrest_applied` with `suspect_after` not `racing`); it does not reset and race on. A racer that crashes or gets stuck stays there. The log starts with `lan_quota_start_positions`.

- Bust an AI speeder on each PC. The other PC should show `Busted #N by #M` and the speeder should stop on both screens. Logs: `quota_bust` on the PC that busted, `lan_quota_bust_applied` on the others.
- Check that the AI patrols start about 50 m ahead of the police driver and that nobody is chased at the start line (log `lan_quota_patrol_start`).
- Alone as a racer: the AI cops wait about 350 m ahead of the grid, nobody is chased on it. Let them hold you still: "Busted!" shows and your race is over (`lan_quota_arrest_applied` with slot 0, `suspect_after` `busted`).
- Check that the AI patrols move on both screens.
- Check that both police drivers and both AI patrols can each chase a different racer at the same time (roster log: `suspects` status `moved`). The host sends its pose and the guest places its copy.
- With a third player as a human speeder, a police driver holds **F8** for three seconds within 15 m while both cars are at or below 36 km/h. The speeder's PC should show Busted. Logs: `lan_quota_arrest` on the police PC, `lan_quota_arrest_applied` on the speeder's PC.

The log should contain `lan_race_type_menu` when the list is built and `race_factory` with `race_type: 10, subtype: 5` when the race starts. `vehicle_budget` reports `native_be_the_cop` with the roster that was written, and `race_options` and `roster` with the values before the change. Keep the `*.crash.jsonl` file if the game stops.


## Cops vs racers

1. Start with a start script; the log's `role_gui` line says `added` the first time, `present` after.
2. In the Choose Car dialog, check the new "Cop vs. Perp" toggle under Transmission: Racer or Police. Log: `role_toggle` with a non-zero control.
3. Pick Police and a car, then Choose Car. Log: `role_choice` police. In the race the roster entry lists you as `police`. Do it once in class 5 (one car, "Police Crown Victoria") and class 1 (Diablo, Murcielago) too: you drive the one you picked.
   After a race as Police, change the class and the track in the options and pick Police again: the list shows the new class at once and the countdown starts. No `role_refused` in the log.
4. Pick Racer: you race against the AI police (and a friend who picked Police). Let a police car hit or box you in: `lan_quota_damage` rises; at 100 % `lan_quota_damage_bust` and you are out of the race.

- Police catch-up: fall behind the racers and press F6: you land about 300 m ahead of the leading racer, in a pursuit about 150 m ahead of the chased one. Again within 10 s: refused (`lan_quota_catch_up` status `wait`).
- Point-to-point track (Tropical Sunset): in the host's options the race type offers Single Race and Be the Cop, no Lap Knockout, and the race starts as Be the Cop. F6 near the end puts you 50 m before the finish at most; in the last 110 m nothing happens (status `near the finish`). Each racer's race ends at the finish, once.

- Own units: while both AI cops chase, call backup, helicopter and roadblock in your pursuit: all come, the helicopter only when no other cop has it (at most 45 s each), the roadblock only when none is on the road (at most 60 s, 75 s with a racer near). The AI cops use other unit numbers on the radio than you. `lan_quota_ai_call` lists their own calls (`channel` 1 and 2, yours is 0).
- Two PCs with two police drivers: `lan_quota_other_units` on each PC shows one AI cop under `own`, 2 and 3 between them, `drivers` 1 and different `channel` values. Each driver's backup car comes to him (`lan_quota_backup_place`), a roadblock has two cars on both screens, and the siren never locks on the other police driver. Each driver sees the other in a police car. A helicopter called on one PC is seen on the other, rotors turning, and nobody else can call it until it has left. In Police vs Racer the chased racer sees the arrest bar with the police driver's stars, filling with his damage; the driver sees the same damage.
- Sirens and map, two PCs: with a pursuit on one PC, the other one hears that police car's siren nearby, sees its roof lights, and has it on the map as a flashing police icon; both stop when the pursuit ends. `lan_quota_sirens` lists the slots.
- Two police drivers start about 500 m apart, on the road, each with an AI cop ahead. The race has six racers and each cop has a backup car.
- Damage of a human racer: `lan_quota_hit` never gives more than 10 % for one hit (15 % for a roadblock car). Repair starts 10 s after the pursuit has ended.
- Damage: ram an AI racer in a pursuit. Each `lan_quota_ai_damage` has the jolt, the amount and the total; from 25, 50 and 75 % on it gets slower (`lan_quota_ai_speed`), at 100 % it is arrested. Driving close past it without touching adds nothing.
- Alone as a racer: let the cops arrest you. The computer cars stay on the road and the race goes on.
- Arrested racer: "Busted!" flashes on his screen for 5 s (`lan_quota_busted_text`).
- Shared support: the numbers at the top left go down on both PCs with every call of a driver or an AI cop, and show the same (`lan_quota_support`, `left`). Stars still count only the calls of the pursuit they belong to.
- One roadblock: with two police drivers, one calls it: two cars and a strip come, on both screens. The other driver's call is refused with a beep and costs nothing. After 60 s the strip is gone, the cars follow once the caller is 350 m away, and then either can call (`lan_quota_roadblock` taken and left, `lan_quota_roadblock_cars` on both PCs).
- Both PCs show each AI racer in the same colour. The second police driver has walls and scenery around him from the first moment (`lan_quota_start_map`).
- Roadblock with two cars and spikes: through the gap over the strip the tyres burst and no damage is added; into a car 15 % for a human racer, 20 % for an AI racer (`lan_quota_hit`, `lan_quota_ai_damage`, kind `roadblock`). The other PC shows the same flat tyres.
- Spikes: every racer that drives over a strip gets flat tyres (`lan_quota_tyres` status `flat`), chased or not; after 15 s without a pursuit they are back (`repaired`).
- Stars: backup 1, helicopter 2, roadblock or spikes 2; all three in one pursuit light five.
- Lost suspect: more than 250 m away for 5 s ends the pursuit, also when no roadblock was called.
- Whole-map ground: the log has `whole_map_ground` with status `loaded` for every track load. Fall far behind and press F6: after at most a short pause the car stands on the road with the map drawn around it, and `lan_quota_catch_up` status `moved` gives the `compartment`.
