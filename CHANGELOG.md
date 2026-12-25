# Changelog

What was added and which bugs were fixed, newest first. The **version** is the first 8 characters of the
SHA-256 of `Mod/trace_hp2_race_setup.py`; `actualizeaza-mod.bat` prints it, and both PCs need the same one.
"Confirmed" means seen in a race on two PCs, on screen or in the logs of both.

## 9D834848 (26 December 2026), latest

The race of 26 December, 01:06, was the first one connected over Radmin: `LAN Sync: live` / `1 peer`, no snapshot lost,
ping 4 to 18 ms. The friend's PC stuttered (49 pictures a second, 25 waits over 50 ms in ten seconds).

| Bug | Cause | Fix |
| --- | --- | --- |
| Stutter on one of the two PCs | Not the network: the Be the Cop rules took 8 to 12 ms of every frame there, about 1 ms on the other PC with the same version. Why that PC takes so long is not known yet; the log did not measure it | The mod asks Windows for full speed and high priority: it runs behind a full-screen game, where Windows 11 may use the slow cores. Where the rules take over 6 ms they run in two halves and less often, for about an eighth of the time |

New in the log, to find the rest: `rules` (ms a second for each rule), `read_us`, `write_us`, `writes_per_frame`,
`cpu_percent`, `rules_every_ms` in `lan_frame_cost`, and `python`, `cores`, `scheduling` in the first line. Not played yet.

## C85A5A9F (26 December 2026)

The two races over Radmin on 26 December, 00:50, were again not synchronised, and this time the host's log says why:
`LAN Sync: other key`. The packets of the other PC arrived over Radmin, so finding each other works, but its game had been
started from an older copy of the mod with another key, while the connection test had passed in the new folder.

| Bug | Cause | Fix |
| --- | --- | --- |
| Nothing showed that the game ran from another folder than the test | | The mod prints its version, four characters that stand for the key, and its folder at the start, and writes them in the log (`mod_version`, `key_mark`, `mod_folder`). The connection test prints the same, and fails for two versions |
| The players noticed only in the race that they were not connected | It was on the Tab screen only | Also the Windows error sound, 8 s after the start |
| `HP2_LAN_Sync.ini` was not found | Chat programs replace the spaces | That name is accepted too |

New: `joaca-in-doi.bat`, for both PCs: updates the mod, puts the newest received key file in place, checks the game and the
firewall, tests the connection for up to 5 minutes, and starts the game only when the PCs see each other. Not run on
Windows yet, only its steps with stand-ins.

## AF1EED41 (26 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Over Radmin VPN racers, police, arrests and roadblocks were different on the two PCs | The two mods never connected: both logs of 25 December say "LAN Sync: waiting" in all three races. The host listened only on its router address, the one in `HP2 LAN Sync.ini`, and the other PC sent only there. Each PC ran its own race | The host listens on all its addresses. The guest looks for it at the addresses in the file and by broadcast on its own networks and Radmin's, the host makes itself known the same way, and the first one that answers with the right key is taken. After a loss it searches again |
| Nothing said that the PCs were not connected | The Tab screen kept saying "waiting" | After 8 s it says `NOT CONNECTED`, `other key` or `other race or version`; so does the log |
| Part of the map was missing for one player at the start | The game draws one map part and its two neighbours, and does not follow a car that is put farther on. The mod looked at this once, on the first frame of the race, and in the two-player races of 25 December it found nothing to do although the police driver starts in the next part. Which way that one look went wrong is not in the log | The mod looks twice a second during the whole race and loads the map around the car when it is not there (`lan_quota_map_load`) |

Also for a slow or uneven connection: cars of the other PC are played 0.18 s late as before, and up to 0.30 s when their
positions come later than that; the last known position is used for 0.5 s instead of 0.35 s; clock samples count up to
0.6 s round trip instead of 0.25 s.

New: `permite-firewall.bat` (opens port 47852 for the home network and Radmin only) and `testeaza-conexiunea.bat` (run on
both PCs with the game closed; says whether they see each other, over what, the ping, or what is wrong).
`setup-lan-host.bat` writes the router and the Radmin address. The log has the connection (`over`), `ping_ms` and the real
`playback_delay_ms`, never an address. Not played yet: tested with two copies of the sync on one PC.

## FA4917D8 (24 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Be the Cop could not be picked on Scenic Drive, Tropical Sunset, Autumn Crossing and Mediterranean Paradise | On a point-to-point track the host's options dialog sets the race type to Single Race and locks it (VA 0x4849CF), and the host does the same on Accept (VA 0x4F3616). It is meant for Lap Knockout, which needs laps | The race type stays free there and only Lap Knockout is passed over; the host keeps Be the Cop. The race has one lap, as every race on these tracks |

So no Be the Cop race has run on these four tracks yet: the earlier entries about them come from the track files.

## A3561EA3 (24 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Siren key near a racer who had just been arrested: he was chased again | The game's own pick (VA 0x4C2090) takes the closest car ahead and never asks whether it is still in the race | The racers who are out (arrested or finished) are on a list the patched StartPursuit (VA 0x4AAC3F) refuses. The siren then goes to the nearest racer still racing within 120 m, if there is one |

Reported from the race of 24 December, 13:41 (Palm City Island, a Porsche Carrera GT). The arrest itself counted once.
An older log (01:11) has a pursuit of an arrested racer too. Not played yet.

## A3EE4511 (24 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| After the host changed the car class, no car was accepted, Police or Racer, on any track, until a dialog was closed without Police | The mod's own. When Choose Car opened, filling the Racer / Police toggle put the cars of the *last* dialog back in the list if that one had ended on Police. The player picked from the old class and the host refused the car | A new dialog starts without the last one's role and cars, so the list is the game's own for the class now set. A test goes from every class to every other one, as Police and as Racer |

In the logs of 24 December: the 01:11 session raced in class 4, then the host set class 5, and eight dialogs on Wine
Country, Calypso Coast, Coastal Parklands and National Forest still listed the cars of class 4. The 02:09 session was the
other way round, from class 5 to class 4 on National Forest. Races that kept their class were never affected. The fault
was in the mod from the first version with the toggle on.

New in the log: `role_choice` has the class the host set (`class`), and `role_refused` on the host's PC says why a car
was turned down.

Played on 24 December, 02:45, alone as the police driver, with a new class for each race: National Forest in class 1
(Murcielago), Island Outskirts in class 2 (Diablo) and Palm City Island in class 3. Every choice was taken the first
time, no `role_refused`. All 18 racers were arrested, 14 by the player and 4 by the AI cops, no crash, 60 frames per
second outside loading. That also confirms the police cars of class 1 and the two circuits of Tropics.

## 8C2C022B (24 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Class 1 (McLaren F1, CLK-GTR and others): the same refusal as in class 5 below | Its police cars, the Diablo and the Murcielago, are class 2 cars, and the host takes cars of the race's class only (VA 0x4F4AB1) | A racer's car of the class stands for each police car the host would refuse, and becomes the picked one at the race setup. A test goes through every police car of every class |

Played on 24 December, 02:09, alone as the police driver: Calypso Coast (the first race in Medit) in the Crown
Victoria and National Forest in class 4, all six racers arrested in both, no crash, no stutter. The start was 300 m
ahead in both, and all seven F6 jumps landed on the racing line, 1 m above the road. Not played yet: class 1, a
point-to-point track, the fixes for a lone racer. Classes 2, 3 and 4 were never affected. Also looked up in the
track files that day: all 24 layouts have one helicopter, roadblock points and police spawn points.

## A99A19C2 (24 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Class 5 (Lotus Elise, Opel Speedster, Vauxhall VX220): Police could be picked, but the player stayed out of the race or raced in a racer's car | The only police car of that class is the Crown Victoria, and the host refuses it from every player (VA 0x4F4ADD). Seen in the logs of 24 December, 01:11 and 01:46 | The request carries a racer's car of the class with the Police mark; the race setup makes the Crown Victoria of it on every PC |

Not played yet. On two PCs look at the other player's Crown Victoria: until now only the game's own cops drove one there.

## 7F0499F4 (24 December 2026)

All 12 tracks in both directions checked against the game's own files, with the mod's own planners
(`tools/check_tracks.py`): starts of the police, starts of the AI cops, and F6 from every 30 m of the route. Not
played yet.

The police drivers' starts and the ground files were right everywhere. What was wrong:

| Bug | Where | Fix |
| --- | --- | --- |
| F6 in the last 300 m put the police car behind the finish, where no racer comes; on one track at the very start of the map | Scenic Drive, Autumn Crossing, Mediterranean Paradise, Tropical Sunset, both directions; the start of the map on Tropical Sunset backwards | The mod reads the finish line from the track's `level.dat` and stays 50 m before it. With less than 60 m left F6 does nothing (`near the finish`) |
| F6 landed on another stretch of road, up to 500 m off, where roads run side by side or cross | Short stretches of Coastal Parklands, Scenic Drive, Tropical Sunset, Calypso Coast, Mediterranean Paradise | The place on the racing line is found by distance, height and direction of travel |
| F6 took a racer behind for the leader | Circuits whose racing line does not begin at the finish, most of all Alpine Trail (1 to 3 km) | Laps are counted from the finish line |
| An AI cop could start on a shortcut | Island Outskirts backwards, Autumn Crossing | Points more than 50 m from the racing line are left out |
| The police waited up to 75 m more or less than 300 m ahead | Coastal Parklands, whose racing line has few points | Measured from the car, not from the nearest point |

## C24909B4 (24 December 2026)

Two bugs of a race alone on one PC as a racer. Not played yet.

| Bug | Cause | Fix |
| --- | --- | --- |
| Held still by the police you are busted, but the race goes on for you, without "Busted!" | With one player in the race the game marks him busted for 300 ticks and then takes the mark back (VA 0x4ABDF2, 0x4ABE56), as in Hot Pursuit. The mod saw him as out already and did not take him out | Both branches are off in every Be the Cop race; the arrest ends his race as on two PCs |
| The AI cops stand on the grid and arrest a racer in the first seconds | With no police driver nothing planned their start: they were placed ahead of a driver only | They wait where they would with a driver: about 350 m ahead, at spawn points of the track or on the road |

## 98F8D902 (24 December 2026)

New damage values, a balance of the two sides. Played the same day: three Alpine races on two PCs and two alone as
the police driver, on two Alpine tracks. The most a hit cost an AI racer was 15 %, 7.5 % and 20 %, as in the table.
A human racer over a longer pursuit is still to be seen.

| | Before, all racers | Human racer | AI racer |
| --- | --- | --- | --- |
| Hit by a police driver, at most | 20 % | 10 %, from 30 km/h of jolt on | 15 % |
| Hit by an AI cop or backup car, at most | 10 % | 5 % | 7.5 % |
| Crash into a roadblock car | 20 % | 15 % | 20 % |
| Held in contact below 29 km/h | 25 % a second | 15 % a second | does not apply |
| Repair without a pursuit | 1 % a second | 1.5 % a second, after 10 s | 1 % a second |

## B1C8B02B (23 December 2026)

| Bug | Cause | Fix |
| --- | --- | --- |
| Alone on one PC as a racer: crash a few seconds after being busted (access violation at VA 0x4FE521) | The game's single-player arrest scene was switched off only with the LAN sync running. It hid every computer car, and when it ended the pursuit had no cop left: the bust routine (VA 0x4FB470) got police slot -1 | The scene is off in every Be the Cop race. A bust without a cop is given one (`_bust_with_a_cop`) |
| A racer out by damage was still chased | His pursuit stayed open on his own PC | It is closed with his arrest |

Played on 23 December, alone as a racer: busted by damage, "Busted!" shown, the race went on for minutes at 60 fps
and two AI racers were arrested after that, no crash. An arrest of the player by holding him still, which started
the scene in the crashed race, did not happen in it. Also confirmed that day: the roadblock's end after 60 s, and
the tyre repair of a human racer.

## 57FF4060 (22 December 2026)

Commits `87313f7`, `1317358`, `7ae48a1`.

**New**

- One roadblock for everybody, like the helicopter: two cars and a spike strip, for whoever calls first, a
  driver or an AI cop on either PC. It goes after 60 s (up to 75 s while a racer is within 150 m) or with its
  pursuit. Confirmed: six in one race, never two at once, complete on both screens.
- The 10 backups, 10 helicopters and 10 roadblocks are one stock for all cops of both PCs. The numbers at the
  top left are the same on both. Confirmed.
- An arrested human racer sees the game's own flashing "Busted!" for 5 s. Confirmed on one PC.

**Fixed**

- A roadblock stayed until its pursuit ended, sometimes for minutes, and kept its cars and strip busy.

The last race on this version (two police drivers, 6.5 minutes, Parkland): 60 fps on both PCs, no lost
messages, all six racers arrested, normal end.

## 298A33E4 (`59c7a7b`)

| Bug | Cause | Fix |
| --- | --- | --- |
| With two police drivers nobody could call a roadblock | The game wants two free cars (VA 0x4C2491), each PC owned one | One car was enough; replaced in 57FF4060 by two cars for the one roadblock |

## 640AB1DD (`fad7022`)

| Bug | Cause | Fix |
| --- | --- | --- |
| Spikes did nothing to AI racers | Their class (vtable VA 0x662DB8) never runs the spike test | The test runs before their think step (VA 0x4A5075). Confirmed |
| An AI racer was yellow on one PC and black on the other | The paint is drawn with each PC's own random numbers (VA 0x430650) | The same table of numbers on both PCs |
| The map was missing around the second police driver at the start; an AI cop stuck there arrested four racers in a row | Only the start line's sector and its neighbours are loaded | The map around each driver's own start is loaded (VA 0x4396A0). Confirmed |

New: an AI cop waits 10 s after an arrest before it hunts again.

## 657911D6 (`187a520`)

- Spikes burst only the tyres that go over them, on both PCs, and cost no damage. After 10 s on the rims there
  is no extra braking. Tyres come back after 15 s without a pursuit. Confirmed for AI racers.
- Fixed: passing close to a parked roadblock car counted as a hit. It now costs 20 % only when the car is hit.

## 35EA4B54 (`3cf2df8`)

- New line-up: six racers, human or AI in any mix, up to two police drivers, two AI cops, a backup car for each.
- The second police driver starts 500 m further on than the first.

| Bug | Cause | Fix |
| --- | --- | --- |
| Police cars of the other PC had no siren or roof lights and no icon on the map | The game never sends the siren flag (actor+0x62B); its map skips them | Each PC sends its sirens ten times a second; `siren_code`, `radar_code`. Confirmed |
| One hit took 84.6 % from a human racer | 1 % for each km/h, without a limit | The rules of the AI racers: at most 20 % a hit, half from AI cops, slow repair |

## 75114CB0 (`0830b56`)

- Fixed: short hitches when the radio spoke. The log was opened and closed for every line on the game's
  thread; it now has its own thread, and the speech bank is read ahead.

## 25CB1AE9 (`da25408`)

| Bug | Cause | Fix |
| --- | --- | --- |
| On the other PC the cars of a roadblock came only after its spikes had gone | The game lays the strip on the road, so its place never matched and it was placed again in every frame, in the cars' turn | The place is compared with the one asked for last. Confirmed |
| Copies of the other PC's police cars could arrest a racer a second time | They start pursuits of their own in this game | Their arrests are skipped; the PC that runs the car decides |

## 4D6E016F (`9831125`)

- Fixed: a player arrested on his own PC was still chased on the other. He is now out on every PC.
- Fewer debugger stops and memory reads in every frame.
- New: `upload-log.bat` and `download-log.bat` bring the second PC's logs over the LAN.

## FFBE41E6 (`4fac6fa`)

- Fixed: the helicopter of the other PC was not drawn, or acted on its own (`helicopter_code`). Confirmed.
- New: a chased human racer sees the arrest bar with stars. The bar is code in the game now; as breakpoints it
  cost several stops for every picture.
- The log shows the frame times and what the mod costs (`lan_frame_cost`).

## 6B19D56B and 46E4A35F (`c870ed3`, `bb25224`): first races on two PCs

| Bug | Cause | Fix |
| --- | --- | --- |
| Each player saw the other's police car as a normal car | The row carried skin 0x10; remote cars need 0x0F | Skin 0x0F for every police driver. Confirmed |
| A driver's backup or roadblock used cars that belong to the other PC | The game takes the first idle car, copies included | Each PC runs its own units; the game's picks skip the others (`cop_units_code`) |
| A cop could start a pursuit of the other police driver | The game allows it | Refused at VA 0x4AAC3F |

## 6FD405DD and 11A1D195 (`5ca3d8c`, `18cde23`)

- Damage as in the PS2 version: hits and roadblocks slow AI racers down (93, 85, 75 % of their speed from 25,
  50 and 75 % damage), at 100 % they are arrested. Repair 1 % a second without a pursuit. Easier arrest.

## C4055EA3 and 33F6F9F1 (`1f56484`, `e943b7c`)

- One helicopter, first caller, at most 45 s. Confirmed.
- Every cop has its own pursuit, backup car, radio number and support calls. Stars: backup 1, helicopter 2,
  roadblock 2.
- F6 also works in a pursuit: about 150 m ahead of the suspect.
- Fixed: stars did not grow; a driver's backup was one of the two AI cops, and none was left while both chased;
  a pursuit could not be lost when no roadblock had been called.

## 11F45921 and 9BA3CF24 (`425f968`, `0c7f23b`)

- Fixed: police cars fell from the sky, or through the ground, away from the player. The game knows the ground
  of three map parts only; the mod keeps the whole map's ground in memory and reads heights with the game's own
  test. F6 loads the map around the new place.

## 17 to 20 December 2026: the race type

**New**

- Be the Cop in the LAN Race Type list, alone or with other players; cars of the host's class.
- Racer or Police in the Choose Car dialog, with the list of police cars.
- All racers race at once and can finish. The race ends when each has finished or is busted.
- AI cops hunt racers; the arrest bar shows the chased racer; four pursuits instead of two.
- F6 for a police driver who fell behind. Setup, start, update and check scripts.

**Fixed**

| Bug | Fix |
| --- | --- |
| Busted AI racers were put back on the road and raced on | They are taken out of the race (VA 0x503EE0) and do not reset |
| Racers started in random places | Normal start grid; police 300 m ahead along the racing line |
| The race did not end for the police driver after every racer had finished | Finished racers count for the end |
| The radio said "busted" for a suspect who got away | Result 2, not 1, at VA 0x4A8C20, then the got-away call in the driver's own voice |
| "I stopped him" although he had escaped, stars did not match | Stars count the calls of the current pursuit |
| AI cops could not start a second pursuit | The manager's lock is cleared (VA 0x70319A, 0x70319B), four entries instead of two |
| Support icons were missing on LAN | VA 0x476755 |
| "Busted!" stood behind the Choose Car dialog | The line is hidden until the race runs |
| The game crashed while loading | A probe re-armed the instruction it stood on; it is re-armed from the next one |
| AI cops started a pursuit at once | They take a racer within 80 m, was 150 m |

## 11 to 16 December 2026: the LAN mod it is built on

- AI racers, traffic and police in LAN races, positions, tyres, radio and arrests sent between the PCs.
- Smoother cars on the other screen, setup countdown, and an arrest that ends the race properly (`b407470`,
  `ea8d09c`, `da92d2e`, merged from vitorinii's branch).
- First human police role: F7 siren, F8 arrest.
