# Testing on two PCs

## Setup

1. On each PC, put your own isolated HP2 PC 242 copy in `Joc/`. The mod expects its executable to be named `Joc/HP2RampTest.exe` and verifies the supported executable hash at launch.
2. Copy `HP2 LAN Sync.example.ini` to `HP2 LAN Sync.ini` on both PCs. In `host`, set the actual Radmin IPv4 address of the PC hosting this session. Keep PC1 as host for the baseline. If the host changes, set the new host address on both machines before starting the game.
3. Generate one fresh 32-byte key with `py -3 -c "import secrets; print(secrets.token_hex(32))"`. Enter the same 64 hexadecimal characters into `key` on both PCs. Exchange the key privately.
4. Connect both PCs to the same Radmin network. The mod uses UDP 47852. With the game closed, verify the link with `py -3 Mod/lan_tools.py`. Select **5** on both machines, then **1** on the host and **2** on the client. A successful test confirms traffic in both directions.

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

Each PC writes `lan-five-four-*.jsonl` and, when an exception is captured, a corresponding `*.crash.jsonl` in the checkout root. Keep both machines' logs for the same run and note which PC hosted. Share selected logs after reviewing their contents.

- `grid_complete` and `lan_sync_active` confirm the grid and the active synchronization role.
- `lan_pursuit_hazards_sent`, `lan_pursuit_hazards_received` and `lan_pursuit_replicas` show which patrol and hazard slots were sent, received and replicated.
- `native_police_pursuit_started.police_slot` identifies the patrol entering pursuit when available.
- `lan_pursuit_motion` samples movement about every two seconds. Match the same slot on its owner and replica. Movement on the owner with a stationary replica points to client reproduction. A stationary owner calls for investigation of native AI or a physical obstruction. A stopped car alone does not establish a bug.
- `lan_police_radio` records offered or replayed audio. `lan_sync_quality` records packet and event gaps.

r38 logs confirmed seeded patrols and cross-PC replication. Sustained movement and the reports of wheel spin during a pursuit need a matching r39 capture from both PCs.

## Be the Cop prototype

On both PCs, launch the same checkout with the prototype flag.

```powershell
py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --native-lan-bot --native-lan-traffic --native-lan-police --lan-be-the-cop
```

In LAN Single Race with two drivers, have the host select the Corvette Z06 or Mustang Cobra R and the guest select a regular racer. Start the race, drive both cars, and check the host's livery on both screens. Repeat with the host in an unsupported car, such as the McLaren F1. The host should get the selection from the lobby in that run.

Look for `lan_be_the_cop` on the `vehicle_budget` and `grid_complete` lines. The first records the decision and the second reports the skin read from the spawned vehicle. On both PCs the supported run should report slot 0, skin 16 and `confirmed: true`. The prototype covers the livery and human network control. Manual arrests, siren control, and cop scoring still need implementation.
