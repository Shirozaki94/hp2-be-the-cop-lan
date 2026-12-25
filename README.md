# Hot Pursuit 2 Be the Cop LAN

This project develops a human police role for private LAN races and builds on the [Hot Pursuit 2 LAN mod](https://github.com/Shirozaki94/hp2-lan-mod).

It adds **Be the Cop** to the LAN race types of PC build 242: up to 2 human police drivers and 2 AI cops against six racers, human or AI in any mix, with a backup car for every cop and one roadblock; at most 16 cars. It also runs alone on one PC.

- Pick Racer or Police in the game's own Choose Car dialog; police cars of the host's class.
- Every cop, human or AI, runs its own pursuit with its own unit number, and calls backup, a roadblock with spikes, and the helicopter. There is one roadblock and one helicopter for everybody: whoever calls first has it, for at most 60 and 45 seconds. The ten calls of each kind are one stock for all cops. Support lights stars: backup 1, helicopter 2, roadblock or spikes 2. A chased human racer sees the same bar, filling with his damage.
- Damage as in the PS2 version: hits and roadblock cars slow a computer racer down, and at 100 % it is arrested. Repaired slowly while nobody chases it.
- Sirens, roof lights and map icons of the police cars are the same on both PCs. Two police drivers start in different places.
- Spikes burst the tyres that go over them, for every racer and on both PCs, without damage; they are back after 15 seconds without a pursuit.
- A suspect more than 250 m away for 5 seconds has escaped. A busted racer is out. The race ends when every racer has finished or is busted.
- An arrested player sees the game's "Busted!" on his own screen.
- F6 jumps ahead of the leading racer or of your suspect.

**Status, 24 December 2026, version 98F8D902:** races on two PCs run to the end at 60 fps, with two police drivers and with police against a human racer. What changed and which bugs were fixed is in the [Changelog](CHANGELOG.md); what is still open is in the [Handover](docs/HANDOVER.md#open-points).

The mod runs on Windows against the identified 32-bit PC 242 build. It uses Python 3.10 or later and its standard library, changes the running game and a private copy of it, and never the installed game. The game itself is not included.

| Document | For |
| --- | --- |
| [Handover](docs/HANDOVER.md) | Taking the project over: setup, rules of a race, code map, open points |
| [Changelog](CHANGELOG.md) | Every update, and each bug with its cause and fix |
| [Porting guide](docs/PORTING.md) | Addresses, structures, patches and values, for use in another mod |
| [Implementation](docs/IMPLEMENTATION.md) | How each part works and why |
| [Testing](docs/TESTING.md) | Setup, what to check and what the logs should show |

| File | Purpose |
| --- | --- |
| `Mod/trace_hp2_race_setup.py` | Native game integration, race setup, replication and diagnostics |
| `Mod/lan_vehicle_sync.py` | Authenticated UDP replication, event delivery and pose interpolation |
| `Mod/capture_hp2_crash.py` | Windows process debugger and JSONL exception capture |
| `Mod/log_transfer.py` | Brings the second PC's logs to the host over the LAN |
| `Mod/lan_tools.py` | Configuration, UDP connectivity test and race reports |
| `tools/emulate_patches.py` | Checks the engine patches on the game's code in an emulator (needs `unicorn` and `pefile`) |
| `tools/check_tracks.py` | Checks police starts, AI cop starts and F6 on every track, from the game's files |
| `tests/test_be_the_cop.py` | Unit tests, without the game |
| `HP2LanLauncher.cs` | Source of the optional Windows launcher for a portable install |

## Scripts (Windows)

- `setup-hp2-cop.bat`: clones `main` into an empty folder, copies the game into `Joc\` (read-only from Program Files), checks the exe SHA-256 and runs the tests.
- `start-be-the-cop.bat`: the one start script, alone or over LAN. With a set-up `HP2 LAN Sync.ini` (from `setup-lan-host.bat` on the host, same file on the other PC) the LAN sync runs; without it, or alone in the lobby, the game runs without sync.
- `joaca-in-doi.bat`: for a race with two PCs, start it on both: updates the mod, checks the key file and the firewall, tests the connection and starts the game only when the PCs see each other.
- `curata-folder.bat`: moves old session logs into `logs\` and removes the old start scripts and shortcuts.
- `setup-lan-host.bat`: on the host, writes `HP2 LAN Sync.ini` with this PC's LAN and Radmin IPv4 and a key (keeps an existing key). Copy that file to the other PC, privately.
- `permite-firewall.bat`: once on each PC, lets the sync (port 47852) through Windows Firewall from the home network and Radmin VPN. Asks for administrator rights.
- `testeaza-conexiunea.bat`: on both PCs at the same time, game closed: says whether the two mods reach each other, and if not, why.
- `fa-arhiva-laptop.bat`: on the host, writes the LAN settings and packs the mod and your own game copy into `arhiva\HP2-Be-the-Cop-laptop.zip` for your second PC. The archive holds your game and LAN key: do not share it.
- `actualizeaza-mod.bat`: gets the latest version of the mod from GitHub and prints its number; both PCs need the same one. It leaves the game, the LAN settings and the logs alone.
- `upload-log.bat` on the second PC and `download-log.bat` on the host: bring the second PC's logs into `logs\laptop` on the host, straight over the LAN. Start both, in any order.
- `verifica-laptop.bat`: on the second PC, checks Python, the game version, the normal game install and the LAN settings.

The game must be started with the start script; started directly, the mod is not loaded and writes no log.

Each session's log (`lan-five-four-<time>.jsonl`) is written to `logs\`.
