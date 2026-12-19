# Hot Pursuit 2 Be the Cop LAN

This project develops a human police role for private LAN races and builds on the [Hot Pursuit 2 LAN mod](https://github.com/Shirozaki94/hp2-lan-mod).

The experimental PC 242 LAN base adds native AI racers, civilian traffic, police and synchronized radio. In a two-player LAN Single Race, each PC simulates two patrol cars and two reserves and sends their poses to the other PC. The race uses a 16-vehicle budget with two pilots, three bots, eight police cars and three civilian cars.

The mod runs on Windows against the identified 32-bit PC 242 build. It uses Python 3.10 or later and its standard library. The source checkout requires a local test copy of the game and a separate LAN configuration. See [Testing on two PCs](docs/TESTING.md) for setup, launch and what to capture. See [Implementation and open questions](docs/IMPLEMENTATION.md) for the architecture and remaining investigations.

The experimental [Be the Cop LAN mode](docs/TESTING.md#be-the-cop) gives the host a stock police livery, a siren on F7, and a manual arrest on F8 in a two-driver LAN Single Race. The host validates the arrest and both PCs apply the result through the game's LAN race routine.

| File | Purpose |
| --- | --- |
| `Mod/trace_hp2_race_setup.py` | Native game integration, race setup, replication and diagnostics |
| `Mod/lan_vehicle_sync.py` | Authenticated UDP replication, event delivery and pose interpolation |
| `Mod/capture_hp2_crash.py` | Windows process debugger and JSONL exception capture |
| `Mod/lan_tools.py` | Configuration, UDP connectivity test and race reports |
| `HP2LanLauncher.cs` | Source of the optional Windows launcher for a portable install |

## Scripts (Windows)

- `setup-hp2-cop.bat`: clones `main` into an empty folder, copies the game into `Joc\` (read-only from Program Files), checks the exe SHA-256 and runs the tests.
- `start-be-the-cop-menu.bat`: Be the Cop on one PC, no network sync.
- `setup-lan-host.bat`: on the host, writes `HP2 LAN Sync.ini` with this PC's LAN IPv4 and a key (keeps an existing key). Copy that file to the other PC.
- `start-be-the-cop-lan.bat`: Be the Cop over LAN with `HP2 LAN Sync.ini`.

The game must be started with one of the start scripts; started directly, the mod is not loaded and writes no log.
