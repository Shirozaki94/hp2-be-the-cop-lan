"""Check what the mod does with every track, from the game's own files: python tools/check_tracks.py <game folder>

For all 24 layouts (12 tracks, both directions): the police drivers' and AI cops' starts, and the F6 jump from every
30 m of the route. Each must land on the road, at the right height and on the right stretch of the route.
"""
from math import dist
from pathlib import Path
import re
from struct import unpack_from
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "Mod")]
try:
    import test_be_the_cop as host         # stands in for the Windows API elsewhere
    tr = host.tr
except ImportError:
    import trace_hp2_race_setup as tr

NAMES = {"Parkland": ("Coastal Parklands", "National Forest", "Scenic Drive"),
         "Tropics": ("Island Outskirts", "Palm City Island", "Tropical Sunset"),
         "Alpine": ("Fall Winds", "Alpine Trail", "Autumn Crossing"),
         "Medit": ("Wine Country", "Calypso Coast", "Mediterranean Paradise")}
STEP = 10


class Layout:
    def __init__(self, folder: Path, level: int):
        place = folder / f"level0{level}"
        data = (place / "level.dat").read_bytes()
        offset, tables = 0, []
        for size in tr.LEVEL_TABLES:
            count, = unpack_from("<I", data, offset)
            tables.append((count, offset + 4))
            offset += 4 + count * size
        count, = unpack_from("<I", data, tables[7][1] + 0x14)      # the first line; shortcuts follow it
        self.line = tr.RacingLine([(x, y, -z) for x, y, z in (
            unpack_from("<3f", data, tables[8][1] + 12 * i) for i in range(count))])
        kinds = []
        for count, start in zip(unpack_from("<6I", data, offset), unpack_from("<6I", data, offset + 0x18)):
            rows = (unpack_from("<3f", data, offset + start + 0x24 * i) for i in range(count))
            kinds.append([(x, y, -z) for x, y, z in rows])
        self.grid, self.spawns = kinds[0], kinds[1]
        self.mod = tr.RaceSetupTrace.__new__(tr.RaceSetupTrace)    # only what the planners below use
        self.mod.finish_seen, self.mod.ground_folder, self.mod.ground_parts = (None, None), folder, []
        self.mod._police_spawn_points = lambda handle, base: self.spawns
        self.missing = []
        numbers = re.findall(r"(?i)compartmentid=\s*(\d+)", (place / "drvpath.ini").read_text("latin-1"))
        for index, number in enumerate(numbers):
            path = folder / f"comp{int(number):02d}.viv"
            mesh = tr.viv_file(path.read_bytes(), "mesh.sim") if path.is_file() else None
            if mesh:
                self.mod.ground_parts.append((index, mesh))
            else:
                self.missing.append(number)

    def road(self, point) -> list[float]:
        return [y for _, mesh in self.mod.ground_parts for y in tr.ground_heights(mesh, point[0], point[2])]

    def off_road(self, point, most: float) -> bool:
        return all(abs(y - point[1]) > most for y in self.road(point))

    def check(self) -> list[str]:
        line, mod, wrong = self.line, self.mod, [f"no ground file {n}" for n in self.missing]
        racers = dict(enumerate(self.grid[:6]))
        front, start = tr.leading_racer(line, racers)
        finish = mod._finish_metres(line)
        if finish is None:
            return wrong + ["no finish line"]
        for drivers in (1, 2):
            taken = []
            for driver in range(drivers):
                lead = tr.QUOTA_POLICE_LEAD + driver * tr.QUOTA_SECOND_DRIVER
                height = mod._road_height_ahead(line, start, racers[front][1], lead)
                point, _ = line.at(start + lead)
                if height is None:
                    wrong.append(f"no road under police driver {driver + 1}")
                taken.append((point[0], height or 0.0, point[2]))
            mod.quota_patrol_basis = line, (1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0), line.at(start)[1]
            for cop in taken[:drivers] * (2 // drivers):
                pose = next(iter(mod._quota_patrol_spawns(None, 0, cop, 1, taken)), None)
                if pose is None or self.off_road(pose[:3], 2.0):
                    wrong.append(f"AI cop start with {drivers} driver(s): {pose and pose[:3]}")
                else:
                    taken.append(pose[:3])
        # The route in steps, its height followed along the road.
        end = line.length if line.closed else finish - start
        height, route = racers[front][1], []
        for metres in range(0, int(end), STEP):
            point, direction = line.at(start + metres)
            road = self.road(point)
            height = min(road, key=lambda y: abs(y - height)) if road else height
            route.append((point[0], height, point[2], direction))
        for index in range(0, len(route), 3):
            x, y, z, direction = route[index]
            side = 5.0 if index % 2 else -5.0
            car = x - direction[1] * side, y + 0.5, z + direction[0] * side
            metres, _ = line.position(car, direction)
            gap = line.ahead(start + index * STEP, metres)
            if min(abs(gap), abs(line.length - gap)) > 60.0:
                wrong.append(f"a car {index * STEP} m from the start is taken for one {gap:.0f} m further on")
                continue
            leads = tr.QUOTA_CATCH_UP_LEADS
            if not line.closed:
                room = finish - tr.QUOTA_CATCH_UP_FINISH - metres
                if room < tr.QUOTA_CATCH_UP_LEAST:
                    continue
                leads = tuple(min(lead, room) for lead in leads)
            for lead in leads:
                height = mod._road_height_ahead(line, metres, car[1], lead)
                if height is not None:
                    break
            else:
                wrong.append(f"no place for F6, {index * STEP} m from the start")
                continue
            there = index + round(lead / STEP)
            there = there % len(route) if line.closed else min(there, len(route) - 1)
            point, _ = line.at(metres + lead)
            if dist((point[0], height, point[2]), route[there][:3]) > 60.0 or abs(height - route[there][1]) > 7.0:
                wrong.append(f"F6 lands on another road, {index * STEP} m from the start")
        return wrong


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    game, failed = Path(sys.argv[1]), 0
    tracks = next((game / name for name in ("Tracks", "tracks") if (game / name).is_dir()), game)
    for world, names in NAMES.items():
        for level in range(6):
            layout = Layout(tracks / world, level)
            wrong = layout.check()
            failed += bool(wrong)
            name = names[level % 3] + (", backwards" if level > 2 else "")
            kind = "circuit" if layout.line.closed else "point to point"
            print(f"{'WRONG' if wrong else 'ok':5} {name:34} {layout.line.length / 1000:5.1f} km  {kind}")
            for text in wrong[:10]:
                print("      ", text)
    print(f"{24 - failed} of 24 as expected")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
