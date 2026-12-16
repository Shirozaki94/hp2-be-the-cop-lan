"""Offline checks for Be the Cop LAN: real UDP sync on localhost and a fake game memory.

Runs on any OS. The Windows APIs are stubbed, so nothing here touches a game process.
    python -m unittest discover -s tests -v
"""

import ctypes
import sys
import tempfile
import unittest
from pathlib import Path
from struct import pack, unpack
from time import sleep

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Mod"))


class _FakeFunction:
    def __init__(self, result=1):
        self.result = result
        self.argtypes = ()
        self.restype = None

    def __call__(self, *args):
        return self.result


class _FakeDll:
    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        function = _FakeFunction()
        setattr(self, name, function)
        return function


if not hasattr(ctypes, "WinDLL"):
    ctypes.WinDLL = _FakeDll

import lan_vehicle_sync as lvs  # noqa: E402
import trace_hp2_race_setup as tr  # noqa: E402

KEY = bytes(range(32))
BASE = 0x400000


class Memory:
    """Byte-addressed fake of the game process."""

    def __init__(self):
        self.bytes = {}

    def put(self, address, *words):
        for i, word in enumerate(words):
            for j, byte in enumerate(pack("<I", word & 0xFFFFFFFF)):
                self.bytes[address + 4 * i + j] = byte

    def put_floats(self, address, *values):
        self.put(address, *unpack(f"<{len(values)}I", pack(f"<{len(values)}f", *values)))

    def read_words(self, handle, address, count):
        if not address:
            return None
        try:
            raw = bytes(self.bytes[address + i] for i in range(4 * count))
        except KeyError:
            return None
        return unpack(f"<{count}I", raw)

    def write_data(self, handle, address, data):
        for i, byte in enumerate(data):
            self.bytes[address + i] = byte

    def byte(self, address):
        return self.bytes.get(address)


STATE, MANAGER, RACE, CLIENT, WORLD = 0x1000_0000, 0x1100_0000, 0x1200_0000, 0x1300_0000, 0x1400_0000
ACTORS = (0x1500_0000, 0x1600_0000)
BODIES = (0x1700_0000, 0x1800_0000)


class Game:
    """A two-driver LAN race in fake memory, seen from one PC."""

    def __init__(self, local_slot):
        self.mem = Memory()
        self.keys = set()
        self.focused = True
        m = self.mem
        m.put(STATE + 0x5C, MANAGER)
        m.put(MANAGER + 4, RACE)
        m.put(RACE, BASE + tr.LAN_RACE_VTABLE)
        m.put(STATE + 0x70, CLIENT)
        m.put(CLIENT + 0x178, local_slot << 16, 9)
        for slot in (0, 1):
            m.put(WORLD + 0x14 + slot * 4, ACTORS[slot])
            m.put(ACTORS[slot] + 0x6E8, BODIES[slot], slot)
            m.write_data(None, ACTORS[slot] + tr.COP_SIREN_FLAG, b"\0\xAA\xBB\xCC")
            self.set_slot(slot, "racing")
            self.place(slot, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.step = 1000
        m.put(BASE + tr.SIMULATION_STEP, self.step)

    def record(self, slot):
        return RACE + 0x248 + slot * 0x3DC

    def set_slot(self, slot, state):
        record = self.record(slot)
        place, finish, flags = {
            "racing": (0xFFFFFFFF, 0xFFFFFFFF, 0),
            "busted": (0xFFFFFFFF, 0xFFFFFFFF, 1),
            "finished": (2, 60_000, 0),
        }[state]
        self.mem.put(record + 0x370, place, finish)
        self.mem.put(record + 0x3AC, flags)

    def place(self, slot, position, velocity):
        self.mem.put_floats(BODIES[slot] + 0x2A8, *position)
        self.mem.put_floats(BODIES[slot] + tr.BODY_VELOCITY, *velocity)

    def advance(self, steps=1):
        self.step += steps
        self.mem.put(BASE + tr.SIMULATION_STEP, self.step)

    def siren_byte(self):
        return self.mem.byte(ACTORS[tr.COP_SLOT] + tr.COP_SIREN_FLAG)

    # Windows API stand-ins
    def key_state(self, key):
        return -0x8000 if key in self.keys else 0

    def foreground_window(self):
        return 1

    def window_pid(self, window, pid):
        pid._obj.value = 4242 if self.focused else 1
        return 0


class PatchedModule:
    def __init__(self, game):
        self.game = game

    def __enter__(self):
        g = self.game
        self.saved = {name: getattr(tr, name) for name in
                      ("read_words", "_write_data", "get_key_state", "get_foreground_window", "get_window_pid")}
        tr.read_words = g.mem.read_words
        tr._write_data = g.mem.write_data
        tr.get_key_state = g.key_state
        tr.get_foreground_window = g.foreground_window
        tr.get_window_pid = g.window_pid
        return g

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            setattr(tr, name, value)


def free_port():
    from socket import socket, AF_INET, SOCK_DGRAM
    with socket(AF_INET, SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pair(cop_track=True, guest_cop_track=True):
    port = free_port()
    track = pack("<7I", *range(7))
    host = lvs.LanVehicleSync(True, ("127.0.0.1", KEY), (3, 5),
                              track + (tr.COP_SIGNATURE if cop_track else b""), port=port)
    guest = lvs.LanVehicleSync(False, ("127.0.0.1", KEY), (3, 5),
                               track + (tr.COP_SIGNATURE if guest_cop_track else b""), port=port)
    return host, guest


def pump(host, guest, rounds=30, host_events=None, guest_events=None):
    now = 100.0
    for _ in range(rounds):
        now += 0.06
        _, fresh = host.tick(now, read_actors=lambda: [])
        if host_events is not None:
            host_events.extend(fresh)
        _, fresh = guest.tick(now)
        if guest_events is not None:
            guest_events.extend(fresh)
        sleep(0.002)
    return now


class SyncLayer(unittest.TestCase):
    def setUp(self):
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()

    def connect(self, **kw):
        host, guest = pair(**kw)
        self.socks += [host, guest]
        return host, guest

    def test_cop_events_arrive_in_order(self):
        host, guest = self.connect()
        got = []
        now = pump(host, guest, 10, guest_events=got)
        self.assertTrue(host.peers, "guest never registered with host")
        host.note(lvs.COP_SIREN_ON, tr.COP_SLOT, send_at=now)
        host.note(lvs.COP_SIREN_OFF, tr.COP_SLOT, send_at=now)
        host.note(lvs.COP_SIREN_ON, tr.COP_SLOT, send_at=now)
        host.note(lvs.COP_ARREST, tr.SUSPECT_SLOT, send_at=now)
        pump(host, guest, 15, guest_events=got)
        kinds = [(e[1], e[2]) for e in got]
        self.assertEqual(kinds, [(lvs.COP_SIREN_ON, 0), (lvs.COP_SIREN_OFF, 0),
                                 (lvs.COP_SIREN_ON, 0), (lvs.COP_ARREST, 1)])
        self.assertEqual(guest.event_gaps, 0)

    def test_events_survive_packet_loss(self):
        host, guest = self.connect()
        pump(host, guest, 10)
        real_send = host._send
        dropped = []

        def lossy(opcode, *args):
            if opcode == lvs.RACE_EVENTS and len(dropped) < 3:
                dropped.append(opcode)
                return
            real_send(opcode, *args)

        host._send = lossy
        host.note(lvs.COP_ARREST, tr.SUSPECT_SLOT, send_at=101.0)
        got = []
        pump(host, guest, 30, guest_events=got)
        self.assertEqual(len(dropped), 3)
        self.assertEqual([(e[1], e[2]) for e in got], [(lvs.COP_ARREST, 1)])

    def test_mode_mismatch_blocks_session(self):
        host, guest = self.connect(cop_track=True, guest_cop_track=False)
        pump(host, guest, 15)
        self.assertFalse(host.peers, "a PC without Be the Cop must not join a Be the Cop race")
        self.assertIsNone(guest.last_received)

    def test_no_duplicate_delivery(self):
        host, guest = self.connect()
        pump(host, guest, 10)
        got = []
        host.note(lvs.COP_SIREN_ON, 0, send_at=101.0)
        for _ in range(5):  # force several resends of the same event
            host.event_sent.clear()
            host._send_race_events(101.0)
        pump(host, guest, 15, guest_events=got)
        self.assertEqual(len(got), 1)


class HostCopTick(unittest.TestCase):
    def setUp(self):
        self.game = Game(local_slot=tr.COP_SLOT)
        self.patch = PatchedModule(self.game)
        self.patch.__enter__()
        self.dir = tempfile.TemporaryDirectory()
        self.t = tr.RaceSetupTrace(Path(self.dir.name) / "r.jsonl", lan_be_the_cop=True)
        self.t.game_pid = 4242
        self.t.cop_controls = True
        self.host, self.guest = pair()
        self.t.sync = self.host
        pump(self.host, self.guest, 8)
        self.assertTrue(self.host.peers)

    def tearDown(self):
        self.patch.__exit__()
        self.host.close()
        self.guest.close()
        self.dir.cleanup()

    def tick(self, phase=5):
        result = self.t._cop_tick(None, BASE, STATE, WORLD, phase, 200.0)
        self.game.advance()
        return result

    def press_siren(self):
        self.game.keys.add(tr.COP_SIREN_KEY)
        self.tick()
        self.game.keys.discard(tr.COP_SIREN_KEY)
        self.tick()

    def hold_arrest(self, ticks):
        self.game.keys.add(tr.COP_ARREST_KEY)
        results = [self.tick() for _ in range(ticks)]
        return [r for r in results if r]

    def test_siren_toggles_on_key_edge_only(self):
        self.game.keys.add(tr.COP_SIREN_KEY)
        for _ in range(10):  # holding the key must not flicker
            self.tick()
        self.assertTrue(self.t.cop_siren)
        self.assertEqual(self.game.siren_byte(), 1)
        self.game.keys.discard(tr.COP_SIREN_KEY)
        self.tick()
        self.press_siren()
        self.assertFalse(self.t.cop_siren)
        self.assertEqual(self.game.siren_byte(), 0)
        kinds = [e[1] for e in self.host.events]
        self.assertEqual(kinds, [lvs.COP_SIREN_ON, lvs.COP_SIREN_OFF])

    def test_siren_ignored_when_game_not_focused(self):
        self.game.focused = False
        self.press_siren()
        self.assertFalse(self.t.cop_siren)
        self.assertFalse(self.host.events)

    def test_arrest_after_180_steps(self):
        self.press_siren()
        self.game.place(1, (10.0, 0.0, 0.0), (3.0, 0.0, 0.0))
        actions = self.hold_arrest(tr.COP_ARREST_STEPS)
        self.assertEqual(actions, [], "arrest fired before 180 steps")
        actions = self.hold_arrest(1)
        self.assertEqual(len(actions), 1)
        routine, race, args, _, detail = actions[0]
        self.assertEqual(routine, tr.LAN_PLAYER_BUSTED)
        self.assertEqual(race, RACE)
        self.assertEqual(args, (tr.COP_SLOT, tr.SUSPECT_SLOT, 0))
        self.assertEqual(detail[0], "manual_arrest")

    def test_release_resets_hold(self):
        self.press_siren()
        self.hold_arrest(170)
        self.game.keys.discard(tr.COP_ARREST_KEY)
        self.tick()
        self.assertIsNone(self.t.cop_hold)
        self.assertEqual(self.hold_arrest(170), [])

    def test_long_step_gap_restarts_hold(self):
        self.press_siren()
        self.hold_arrest(170)
        self.game.advance(tr.COP_ARREST_MAX_GAP + 5)
        self.assertEqual(self.hold_arrest(20), [])

    def test_blocked_conditions(self):
        cases = {
            "too far": lambda g: g.place(1, (15.5, 0, 0), (0, 0, 0)),
            "suspect too fast": lambda g: g.place(1, (5, 0, 0), (10.5, 0, 0)),
            "cop too fast": lambda g: g.place(0, (0, 0, 0), (0, 0, 10.5)),
            "suspect finished": lambda g: g.set_slot(1, "finished"),
            "suspect already busted": lambda g: g.set_slot(1, "busted"),
            "cop finished": lambda g: g.set_slot(0, "finished"),
            "not focused": lambda g: setattr(g, "focused", False),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp_case()
                self.press_siren()
                change(self.game)
                self.assertEqual(self.hold_arrest(tr.COP_ARREST_STEPS + 20), [], name)

    def setUp_case(self):
        self.patch.__exit__()
        self.game = Game(local_slot=tr.COP_SLOT)
        self.patch = PatchedModule(self.game)
        self.patch.__enter__()
        self.t.cop_siren = False
        self.t.cop_hold = None
        self.t.cop_siren_key_down = False

    def test_no_arrest_without_siren(self):
        self.assertEqual(self.hold_arrest(tr.COP_ARREST_STEPS + 20), [])

    def test_no_arrest_without_peer(self):
        self.press_siren()
        self.host.peers.clear()
        self.assertEqual(self.hold_arrest(tr.COP_ARREST_STEPS + 20), [])

    def test_exact_limits_allow_arrest(self):
        self.press_siren()
        self.game.place(1, (tr.COP_ARREST_DISTANCE, 0, 0), (tr.COP_ARREST_SPEED, 0, 0))
        self.assertEqual(len(self.hold_arrest(tr.COP_ARREST_STEPS + 1)), 1)

    def test_complete_arrest_sends_event_and_hud(self):
        self.game.set_slot(1, "busted")
        armed = []
        self.t._arm = lambda h, b, offset: armed.append(offset)
        self.t._complete_cop_arrest(None, BASE, self.game.record(1))
        self.assertTrue(self.t.cop_arrested)
        self.assertIn(tr.COP_BUSTED_HUD, armed)
        self.assertEqual(self.host.events[-1][1:], (lvs.COP_ARREST, tr.SUSPECT_SLOT))
        got = []
        pump(self.host, self.guest, 10, guest_events=got)
        self.assertIn((lvs.COP_ARREST, 1), [(e[1], e[2]) for e in got])
        log = (Path(self.dir.name) / "r.jsonl").read_text()
        self.assertIn("lan_manual_arrest", log)

    def test_complete_arrest_ignored_if_native_routine_did_not_bust(self):
        self.t._arm = lambda *a: None
        self.t._complete_cop_arrest(None, BASE, self.game.record(1))
        self.assertFalse(self.t.cop_arrested)
        self.assertFalse(self.host.events)

    def test_second_arrest_impossible(self):
        self.press_siren()
        self.t.cop_arrested = True
        self.assertEqual(self.hold_arrest(tr.COP_ARREST_STEPS + 20), [])


class GuestCopTick(unittest.TestCase):
    def setUp(self):
        self.game = Game(local_slot=tr.SUSPECT_SLOT)
        self.patch = PatchedModule(self.game)
        self.patch.__enter__()
        self.dir = tempfile.TemporaryDirectory()
        self.t = tr.RaceSetupTrace(Path(self.dir.name) / "r.jsonl", lan_be_the_cop=True)
        self.t.cop_controls = True
        self.armed = []
        self.t._arm = lambda h, b, offset: self.armed.append(offset)
        self.host, self.guest = pair()
        self.t.sync = self.guest
        pump(self.host, self.guest, 8)
        self.assertIsNotNone(self.guest.last_received)

    def tearDown(self):
        self.patch.__exit__()
        self.host.close()
        self.guest.close()
        self.dir.cleanup()

    def tick(self, phase=5):
        from time import perf_counter
        return self.t._cop_tick(None, BASE, STATE, WORLD, phase, perf_counter())

    def test_remote_siren_sets_cop_actor_flag_and_audio_hook(self):
        self.guest.last_received = __import__("time").perf_counter()
        self.t.cop_siren = True
        self.tick()
        self.assertEqual(self.game.siren_byte(), 1)
        self.assertEqual(self.t.cop_audio_actor, ACTORS[0])
        self.assertIn(tr.COP_REMOTE_AUDIO, self.armed)
        self.t.cop_siren = False
        self.tick()
        self.assertEqual(self.game.siren_byte(), 0)
        self.assertEqual(self.t.cop_audio_actor, 0)

    def test_siren_off_when_host_silent(self):
        self.guest.last_received = -1000.0
        self.t.cop_siren = True
        self.tick()
        self.assertEqual(self.game.siren_byte(), 0)

    def test_arrest_event_drives_native_routine_then_completes(self):
        self.t.cop_arrest_event = (1, lvs.COP_ARREST, tr.SUSPECT_SLOT)
        action = self.tick()
        self.assertIsNotNone(action)
        self.assertEqual(action[0], tr.LAN_PLAYER_BUSTED)
        self.assertEqual(action[2], (tr.COP_SLOT, tr.SUSPECT_SLOT, 0))
        self.game.set_slot(1, "busted")  # the native routine ran
        self.assertIsNone(self.tick())
        self.assertTrue(self.t.cop_arrested)
        self.assertIsNone(self.t.cop_arrest_event)
        self.assertIn(tr.COP_BUSTED_HUD, self.armed)


class SlotStateAndSkin(unittest.TestCase):
    def test_slot_states(self):
        g = Game(0)
        with PatchedModule(g):
            for state in ("racing", "busted", "finished"):
                g.set_slot(1, state)
                self.assertEqual(tr.RaceSetupTrace._cop_slot_state(None, g.record(1)), state)
            self.assertEqual(tr.RaceSetupTrace._cop_slot_state(None, 0), "unavailable")

    def test_police_skin_only_for_supported_cars(self):
        g = Game(0)
        config = 0x1900_0000
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop=True)
            row = lambda car: tuple(car if i == 15 else 0 for i in range(21))
            self.assertIn("needs two", t._set_player_police_skin(None, config, (row(8),))["status"])
            self.assertIn("no supported", t._set_player_police_skin(None, config, (row(7), row(3)))["status"])
            self.assertIn("no supported", t._set_player_police_skin(None, config, (row(1), row(3)))["status"])
            for car in sorted(tr.PLAYER_POLICE_CARS):
                result = t._set_player_police_skin(None, config, (row(car), row(3)))
                self.assertEqual(result["status"], "assigned", car)
                self.assertEqual(g.mem.read_words(None, config + 0xF8 + 0x40, 1), (0x10,))


if __name__ == "__main__":
    unittest.main()
