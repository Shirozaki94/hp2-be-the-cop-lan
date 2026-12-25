"""Offline checks for Be the Cop LAN: real UDP sync on localhost and a fake game memory.

Runs on any OS. The Windows APIs are stubbed, so nothing here touches a game process.
    python -m unittest discover -s tests -v
"""

import json
import ctypes
import sys
import tempfile
import unittest
from unittest import mock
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
import capture_hp2_crash as crash  # noqa: E402
SessionLog, tr.LogWriter = tr.LogWriter, lambda path: path     # the other tests read the log at once
import log_transfer  # noqa: E402
import lan_tools  # noqa: E402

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

    def read_floats(self, address, count):
        return unpack(f"<{count}f", pack(f"<{count}I", *self.read_words(None, address, count)))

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

    def race(self, guest_host="127.0.0.1", guest_key=KEY, guest_cars=(3, 5), nearby=()):
        """A host as in the race of 25 December, set up for the router, and a guest with these settings."""
        port, track = free_port(), pack("<7I", *range(7))
        with mock.patch.object(lvs, "own_addresses", lambda: ()):
            host = lvs.LanVehicleSync(True, ("192.168.1.10", KEY), (3, 5), track, port=port)
            guest = lvs.LanVehicleSync(False, (guest_host, guest_key), guest_cars, track, port=port)
        host.nearby, guest.nearby = [], [(address, port) for address in nearby]
        self.socks += [host, guest]
        return host, guest

    def test_the_guest_finds_the_host_at_another_address(self):
        """25 December, over Radmin: both had the host's address at home, and no packet ever arrived."""
        for wrong, nearby in (("192.0.2.1", ("127.0.0.1",)), ("192.0.2.1, 127.0.0.1", ())):
            host, guest = self.race(wrong, nearby=nearby)
            pump(host, guest)
            self.assertEqual(len(host.peers), 1)
            self.assertTrue(guest.stream)
            self.assertEqual(guest.host[0], "127.0.0.1")
            self.assertEqual(guest._hello_targets(guest.heard), (guest.host,))         # found: only there
            self.assertGreater(len(guest._hello_targets(guest.heard + lvs.SESSION_TIMEOUT)), 1)

    def test_the_host_makes_itself_known(self):
        host, guest = self.race("192.0.2.1")
        host.nearby = [("127.0.0.1", guest.socket.getsockname()[1])]
        pump(host, guest)
        self.assertEqual((len(host.peers), guest.host[0]), (1, "127.0.0.1"))

    def test_one_guest_over_two_networks_is_one_peer(self):
        host, guest = self.race("127.0.0.1", nearby=("127.0.0.2",))
        pump(host, guest)
        self.assertEqual(len(host.peers), 1)
        self.assertTrue(guest.stream)

    def test_what_keeps_two_pcs_apart_is_named(self):
        for change, reason in (({"guest_key": bytes(32)}, "other key"), ({"guest_cars": (3, 6)}, "other race or version")):
            host, guest = self.race(**change)
            pump(host, guest)
            self.assertFalse(host.peers)
            self.assertIn(reason, host.problems)
            with tempfile.TemporaryDirectory() as d:
                t = tr.RaceSetupTrace(Path(d) / "r.jsonl", sync_settings=("127.0.0.1", KEY))
                t.sync, t.sync_started = host, 100.0
                self.assertEqual(t._sync_status(101.0), "LAN Sync: waiting")
                self.assertEqual(t._sync_status(110.0), f"LAN Sync: {reason}")
                host.problems = {}
                self.assertEqual(t._sync_status(110.0), "LAN Sync: NOT CONNECTED")

    def test_the_connection_test_says_what_is_wrong(self):
        from threading import Thread
        for key, right in ((KEY, True), (bytes(32), False)):
            port, host, guest, done = free_port(), {}, {}, []
            with mock.patch.object(lvs, "own_addresses", lambda: ()):
                other = Thread(target=lambda: done.append(lan_tools.connection_test(
                    True, ("127.0.0.1", KEY), timeout=3, port=port, found=host)))
                other.start()
                sleep(0.2)
                done.append(lan_tools.connection_test(False, ("127.0.0.1", key), timeout=2, port=port, found=guest))
                other.join()
            self.assertEqual(done, [right, right])
            self.assertEqual(guest["over"], "this pc" if right else None)
            self.assertEqual("other key" in host["problems"], not right)

    def test_the_same_settings_whatever_the_chat_program_did_to_the_name(self):
        text = f"[LAN]\nhost = 192.168.1.10, 26.1.2.3\nkey = {KEY.hex()}\n"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertIsNone(lvs.load_settings(lvs.settings_file(root)))
            (root / "HP2 LAN Sync.example.ini").write_text(text)
            self.assertIsNone(lvs.load_settings(lvs.settings_file(root)))
            (root / "HP2_LAN_Sync.ini").write_text(text)
            self.assertEqual(lvs.load_settings(lvs.settings_file(root)), ("192.168.1.10, 26.1.2.3", KEY))
            (root / "HP2 LAN Sync.ini").write_text(text.replace("10,", "11,"))
            self.assertEqual(lvs.load_settings(lvs.settings_file(root))[0], "192.168.1.11, 26.1.2.3")
        self.assertRegex(lvs.key_mark(KEY), "^[0-9A-F]{4}$")
        self.assertNotEqual(lvs.key_mark(KEY), lvs.key_mark(bytes(32)))
        self.assertRegex(lvs.mod_version(), "^[0-9A-F]{8}$")

    def test_host_addresses_and_networks(self):
        self.assertEqual(lvs.hosts_of("192.168.1.10, 26.1.2.3"), ("192.168.1.10", "26.1.2.3"))
        with self.assertRaises(ValueError):
            lvs.hosts_of("192.168.1.10, 8.8.8.8")
        self.assertEqual(lvs.broadcasts(("127.0.0.1", "192.168.1.9", "26.4.5.6", "8.8.8.8")),
                         ("192.168.1.255", "26.255.255.255", "255.255.255.255"))
        self.assertEqual([lvs.link_name(a) for a in ("26.1.2.3", "10.0.0.2", "127.0.0.1")], ["radmin", "lan", "this pc"])

    def test_a_slow_link_is_played_later_and_stays_smooth(self):
        """A car at 60 m/s seen over the internet: 150 ms late, up to 40 ms uneven, one packet of twenty lost."""
        import random
        still = {}
        for late, uneven in ((0.005, 0.002), (0.15, 0.04)):
            rng, buffer = random.Random(7), lvs.PoseBuffer()
            turn = (1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0)
            arrivals = sorted((n * 0.05 + late + rng.random() * uneven, n) for n in range(600) if rng.random() > 0.05)
            seen, last, stops, frames = 0, None, 0, 0
            for frame in range(60, 1700):
                now = frame / 60
                while arrivals and arrivals[0][0] <= now:
                    arrived, n = arrivals.pop(0)
                    if n > seen:
                        buffer.push(n * 0.05, arrived, [(8, lvs.POLICE, 1, (3.0 * n, 0.0, 0.0, *turn))], n - seen)
                        seen = n
                rows = buffer.playback(now, now)
                if rows and frame > 600:
                    place = rows[0][3][0]
                    frames += 1
                    stops += last is not None and place - last < 0.3        # a metre a frame is right
                    last = place
            self.assertGreater(frames, 1000)
            self.assertLess(stops, 12)
            still[late] = buffer.delay
        self.assertEqual(still[0.005], lvs.PLAYBACK_DELAY)                  # the router at home: as before
        self.assertGreater(still[0.15], 0.22)

    def test_chases_reach_the_other_pc_and_expire(self):
        host, guest = self.connect()
        host.own_chases = {1: (3, 0)}
        guest.own_chases = {1: (lvs.NOT_CHASED, 42)}
        now = pump(host, guest, 15)
        self.assertEqual(guest.chases(now), {1: (3, 0)})
        self.assertEqual(host.chases(now), {1: (lvs.NOT_CHASED, 42)})
        host._accept_chases(("127.0.0.1", 9), 1, pack("<QIQ6B", host.stream, 0, 0, 0, 0, 0, 1, 9, 0), now)    # not a star count
        self.assertEqual(host.remote_chases[("127.0.0.1", 9)][2], {})
        self.assertEqual(guest.chases(now + 1), {})
        self.assertEqual(lvs.LanVehicleSync._merge_chases([{1: (2, 10)}, {1: (lvs.NOT_CHASED, 50)}, {1: (5, 0)}]),
                         {1: (5, 50)})

    def test_sirens_reach_the_other_pc_and_expire(self):
        host, guest = self.connect()
        host.own_sirens, guest.own_sirens = 1 << 1 | 1 << 6, 1 << 3
        guest.own_tyres = 0xF << 60
        now = pump(host, guest, 15)
        self.assertEqual((guest.sirens(now), host.sirens(now)), (1 << 1 | 1 << 6, 1 << 3))
        self.assertEqual((guest.tyres(now), host.tyres(now)), (0, 0xF << 60))
        self.assertIsNone(host.tyres(now + 1))
        host.own_sirens = 0
        now = pump(host, guest, 40)
        self.assertEqual(guest.sirens(now), 0)
        self.assertEqual(host.sirens(now + 1), 0)                 # the other PC is gone

    def test_support_calls_are_told_to_the_other_pc(self):
        host, guest = self.connect()
        host.own_calls, guest.own_calls = (2, 1, 0), (1, 0, 3)
        now = pump(host, guest, 15)
        self.assertEqual((guest.calls(), host.calls()), ((2, 1, 0), (1, 0, 3)))
        host.remote_calls["another guest"] = (4, 0, 0)             # the host passes it on
        pump(host, guest, 40)
        self.assertEqual(guest.calls(), (6, 1, 0))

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

    def test_quota_target_round_trip(self):
        for police in range(-1, 14):
            for suspect in range(16):
                target = lvs.quota_target(police, suspect)
                self.assertLess(target, lvs.UNKNOWN_PLAYER)
                self.assertEqual(lvs.quota_slots(target), (police, suspect))
        self.assertIsNone(lvs.quota_target(14, 0))
        self.assertIsNone(lvs.quota_target(0, 16))

    def test_guest_bust_reaches_everyone_once(self):
        host, guest = self.connect()
        pump(host, guest, 10)
        target = lvs.quota_target(1, 6)     # guest police car busted the speeder in slot 6
        self.assertIsNone(guest.report_cop_event(lvs.QUOTA_BUST, target, 101.0))
        guest.report_cop_event(lvs.QUOTA_BUST, target, 101.0)  # reported twice by the guest
        host_got, guest_got = [], []
        pump(host, guest, 20, host_events=host_got, guest_events=guest_got)
        self.assertEqual([(e[1], e[2]) for e in host_got], [(lvs.QUOTA_BUST, target)])
        self.assertEqual([(e[1], e[2]) for e in guest_got], [(lvs.QUOTA_BUST, target)])
        self.assertFalse(guest.pending_cop_events)
        # The host's own report of the same bust is not announced again.
        self.assertIsNone(host.report_cop_event(lvs.QUOTA_BUST, target, 102.0))

    def test_host_arrest_reaches_guest(self):
        host, guest = self.connect()
        pump(host, guest, 10)
        target = lvs.quota_target(0, 2)
        event = host.report_cop_event(lvs.QUOTA_ARREST, target, 101.0)
        self.assertEqual(event[1:3], (lvs.QUOTA_ARREST, target))
        got = []
        pump(host, guest, 15, guest_events=got)
        self.assertEqual([(e[1], e[2]) for e in got], [(lvs.QUOTA_ARREST, target)])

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


class RaceTypeMenu(unittest.TestCase):
    """The host's Race Type toggle gets a third item: text "Be the Cop", race kind 10."""

    class Context:
        def __init__(self, eip, esp):
            self.eip, self.esp = eip, esp

    def run_dialog(self, t, g, armed):
        stack = 0x1A00_0000
        # Stock Lap Knockout block reaches the end of the item list.
        ctx = self.Context(BASE + tr.RACE_TYPE_ITEMS_ADDED, stack)
        t._race_type_menu(None, BASE, "race_type_items_added", ctx)
        self.assertEqual(ctx.eip, BASE + tr.RACE_TYPE_ITEM_BLOCK)
        # The replay comes back to the same address: it must be trapped again.
        self.assertIn(BASE + tr.RACE_TYPE_ITEMS_ADDED, armed)
        armed.discard(BASE + tr.RACE_TYPE_ITEMS_ADDED)
        # Replayed block: the text id and value pushed by stock code are replaced.
        g.mem.put(stack, 0x16)
        t._race_type_menu(None, BASE, "race_type_item_text", self.Context(0, stack))
        g.mem.put(stack, 0xAAAA, 1)
        t._race_type_menu(None, BASE, "race_type_item_value", self.Context(0, stack))
        self.assertEqual(g.mem.read_words(None, stack + 4, 1), (tr.BE_THE_COP_RACE_KIND,))
        # Second arrival continues to the stock selection code.
        ctx = self.Context(BASE + tr.RACE_TYPE_ITEMS_ADDED, stack)
        t._race_type_menu(None, BASE, "race_type_items_added", ctx)
        self.assertEqual(ctx.eip, BASE + tr.RACE_TYPE_ITEMS_ADDED)
        self.assertFalse(t.race_type_injecting)
        self.assertNotIn(BASE + tr.RACE_TYPE_ITEMS_ADDED, armed)
        t._race_type_menu(None, BASE, "race_type_items_rearm", ctx)
        self.assertIn(BASE + tr.RACE_TYPE_ITEMS_ADDED, armed)

    def test_the_type_stays_free_point_to_point(self):
        page = 0x2000_0000
        code, jumps = tr.race_type_code(page + 0x100, BASE, page)
        self.assertEqual({rva: len(patch) for rva, patch in jumps.items()},
                         {rva: len(stock) for rva, stock in tr.RACE_TYPE_SPRINT_CODE.items()})
        g = Game(0)
        read = lambda h, a, b, n, _: ctypes.memmove(b, bytes(g.mem.bytes[a + i] for i in range(n)), n) or 1
        with PatchedModule(g), tempfile.TemporaryDirectory() as d, mock.patch.object(tr, "read_process", read), \
                mock.patch.object(tr, "flush_instruction_cache", lambda *a: 1), \
                mock.patch.object(tr, "virtual_alloc", lambda *a: page):
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            for rva, stock in tr.RACE_TYPE_SPRINT_CODE.items():
                g.mem.write_data(None, BASE + rva, stock)
            for _ in range(2):                                   # the dialog can be opened again
                g.mem.put(page, 10)
                self.run_dialog(t, g, self.armed(t))
                self.assertEqual(g.mem.read_words(None, page, 1), (0xFFFF_FFFF,))
            for rva, patch in jumps.items():
                self.assertEqual(bytes(g.mem.bytes[BASE + rva + i] for i in range(len(patch))), patch)

    @staticmethod
    def armed(t):
        armed = set()
        t._arm = lambda handle, base, offset: armed.add(base + offset)
        return armed

    def test_third_item_added_once_per_dialog(self):
        g = Game(0)
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            armed = set()
            t._arm = lambda handle, base, offset: armed.add(base + offset)
            for _ in range(2):  # the dialog can be opened again
                armed.clear()
                self.run_dialog(t, g, armed)

    def test_stock_items_untouched_outside_injection(self):
        g = Game(0)
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda *a: None
            g.mem.put(0x1A00_0000, 0x16, 1)
            t._race_type_menu(None, BASE, "race_type_item_text", self.Context(0, 0x1A00_0000))
            t._race_type_menu(None, BASE, "race_type_item_value", self.Context(0, 0x1A00_0000 - 4))
            self.assertEqual(g.mem.read_words(None, 0x1A00_0000, 2), (0x16, 1))

    def test_probe_offsets_match_build(self):
        exe = ROOT / "Joc" / "HP2RampTest.exe"
        if not exe.exists():
            self.skipTest("needs the PC 242 executable in Joc/")
        import pefile  # optional: only for this check
        pe = pefile.PE(str(exe), fast_load=True)
        raw = exe.read_bytes()
        for offset, (opcode, _) in tr.VEHICLE_PROBES.items():
            if offset in (tr.RACE_TYPE_ITEMS_ADDED, tr.RACE_TYPE_ITEMS_NEXT,
                          tr.RACE_TYPE_ITEM_TEXT, tr.RACE_TYPE_ITEM_VALUE):
                self.assertEqual(raw[pe.get_offset_from_rva(offset):][:1], opcode, hex(offset))



class NativeBeTheCopRoster(unittest.TestCase):
    CONFIG = 0x1900_0000

    def lan_race(self, g, host=(1, 0, 0), total=1, humans=1, class_setting=40, police=True):
        c = self.CONFIG
        g.mem.put(c + 0x94, 5, tr.BE_THE_COP_RACE_KIND, 0, 0, 0, total, 0, humans, 0)
        for slot in range(24):
            g.mem.put(c + 0xF8 + slot * 0x54, *([0] * 21))
        skin = tr.PLAYER_POLICE_SKIN if police else 0       # the Choose Car role toggle
        g.mem.put(c + 0xF8, *host, 0, 0, 3, *([0] * 9), 15, skin, *([0] * 4))
        g.mem.put(c + 0xE8, 3)
        g.mem.put(c + tr.QUOTA_CLASS_OPTION, class_setting)

    def row(self, g, slot):
        return g.mem.read_words(None, self.CONFIG + 0xF8 + slot * 0x54, 21)

    def build(self, g, **kw):
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True, **kw)
            t._arm = lambda *a: None
            return t, t._setup_lan_quota(None, BASE, self.CONFIG)

    def test_solo_host_roster(self):
        g = Game(0)
        self.lan_race(g)                       # class 3 (kClass3 = 40)
        t, result = self.build(g)
        self.assertEqual(result["status"], "police roster")
        self.assertEqual(result["class"], 3)
        host = self.row(g, 0)
        self.assertEqual((host[0], host[2], host[5]), (1, 1, 8))
        self.assertIn(host[15], tr.POLICE_BY_CLASS[3])
        self.assertEqual(host[16], tr.POLICE_LIVERY)
        cops = [self.row(g, s) for s in (1, 2)]
        self.assertEqual([(c[0], c[2], c[3], c[5]) for c in cops], [(0, 1, 0, 10), (0, 1, 0, 11)])
        backups = [self.row(g, s) for s in (3, 4, 5)]          # one for the driver, one per AI cop
        self.assertEqual([(r[2], r[3], r[5]) for r in backups], [(1, 0, 9), (1, 0, 1), (1, 0, 0)])
        reserves = [self.row(g, s) for s in range(6, 8)]       # one roadblock at a time: two cars
        self.assertEqual([(r[2], r[3], r[5]) for r in reserves], [(1, 1, 12), (1, 1, 13)])
        self.assertEqual(len({self.row(g, s)[5] for s in range(14)}), 14)
        self.assertEqual(t.quota_ai_police, frozenset({1, 2}))  # the backups never hunt on their own
        for r in (*cops, *backups, *reserves):
            self.assertIn(r[15], tr.POLICE_BY_CLASS[3])
        speeders = [self.row(g, s) for s in range(8, 14)]
        self.assertEqual([r[13] for r in speeders], [tr.QUOTA_RACER_PROFILE] * 6)   # stock racers
        self.assertTrue(all(r[2] == 0 and tr.CAR_CLASSES[r[15]] == 3 for r in speeders))
        self.assertEqual(len({r[15] for r in speeders}), 6)   # six different class-3 racers
        counts = g.mem.read_words(None, self.CONFIG + 0xA8, 4)
        self.assertEqual(counts, (14, 7, 1, 6))
        self.assertEqual(g.mem.read_words(None, self.CONFIG + 0xE8, 1), (1,))
        self.assertEqual(g.mem.read_words(None, self.CONFIG + tr.QUOTA_CLASS_OPTION, 1), (40,))  # kept
        support = BASE + tr.POLICE_SUPPORT_COUNTS
        self.assertEqual(g.mem.read_words(None, support + 4 * 3, 1), (10,))   # backup
        self.assertEqual(g.mem.read_words(None, support + 4 * 7, 2), (10, 10))  # helicopter, roadblock
        copy = self.CONFIG + tr.RACE_SUPPORT_COUNTS
        self.assertEqual([g.mem.read_words(None, copy + 4 * k, 1)[0] for k in (3, 7, 8)], [10, 10, 10])
        self.assertEqual(self.row(g, 16), (0,) * 21)
        # Speeders are registered for the native AI branch redirect.
        self.assertEqual(t.bot_rows, tuple(self.CONFIG + 0xF8 + s * 0x54 for s in range(8, 14)))

    def test_without_class_police_drive_diablo_or_murcielago(self):
        for setting in (43, 44, 0):            # kRandomClass, kClassSame, unset
            g = Game(0)
            self.lan_race(g, class_setting=setting)
            _, result = self.build(g)
            self.assertIsNone(result["class"])
            self.assertIn(self.row(g, 0)[15], (8, 16))
            self.assertEqual(tr.quota_human_cops([self.row(g, 0)]), (0,))   # still police in the next race
            self.assertTrue(all(tr.CAR_CLASSES[self.row(g, s)[15]] == 2 for s in range(8, 14)))

    def test_class_without_police_model(self):
        g = Game(0)
        self.lan_race(g, class_setting=38)     # class 1
        _, result = self.build(g)
        self.assertIn(self.row(g, 0)[15], (8, 16))
        self.assertTrue(all(tr.CAR_CLASSES[self.row(g, s)[15]] == 1 for s in range(8, 14)))

    def test_patrol_start_waits_for_race_and_stops_after(self):
        g = Game(0)
        self.lan_race(g)
        state, world, network = 0x1A10_0000, 0x1A20_0000, 0x1A30_0000
        g.mem.put(BASE + tr.GAME_STATE_POINTER, state)
        g.mem.put(state + 0x44, world, self.CONFIG)
        g.mem.put(state + 0x68, network)
        g.mem.put(network + 8, 4)  # still loading
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda *a: None
            t._setup_lan_quota(None, BASE, self.CONFIG)
            self.assertEqual(t.quota_patrol_slots, {1, 2})
            self.assertEqual(t.quota_racer_slots, (0, 8, 9, 10, 11, 12, 13))
            self.assertIsNone(t._quota_patrol_action(None, BASE))
            self.assertEqual(t.quota_patrol_slots, {1, 2})
            for slot in (1, 2):
                t.patrol_seed_points[slot] = None   # started (or already deployed by the game)
            g.mem.put(network + 8, 5)
            self.assertIsNone(t._quota_patrol_action(None, BASE))
            self.assertEqual(t.quota_patrol_slots, set())

    def three_humans(self, g, local_slot, roles=("police", "police", "racer")):
        """Host, then two guests in join order, seen from the PC driving local_slot."""
        self.lan_race(g, total=3, humans=3)
        for slot, (car, grid) in enumerate(((15, 7), (8, 6), (3, 5))):
            local = slot == local_slot
            skin = tr.PLAYER_POLICE_SKIN if roles[slot] == "police" else 0
            g.mem.put(self.CONFIG + 0xF8 + slot * 0x54, int(local), int(not local), 0, 0, 0, grid,
                      *([0] * 9), car, skin, *([0] * 4))

    def test_roles_follow_the_choose_car_toggle(self):
        g = Game(0)
        self.three_humans(g, 0, roles=("racer", "police", "police"))
        t, result = self.build(g)
        self.assertEqual([d["role"] for d in result["drivers"]], ["speeder", "police", "police"])
        self.assertEqual(t.quota_police_slots, frozenset({1, 2}))
        self.assertEqual(self.row(g, 0)[15:17], (15, 0))                  # the host races its own car
        # Class 3 has a police Corvette (5): a police driver who picked it keeps it.
        g = Game(0)
        self.three_humans(g, 0, roles=("police", "racer", "racer"))
        g.mem.put(self.CONFIG + 0xF8 + 0x3C, 5)
        t, result = self.build(g)
        self.assertEqual([d["role"] for d in result["drivers"]], ["police", "speeder", "speeder"])
        self.assertEqual(self.row(g, 0)[15:17], (5, tr.POLICE_LIVERY))

    def test_third_police_choice_races(self):
        g = Game(0)
        self.three_humans(g, 0, roles=("police", "police", "police"))
        _, result = self.build(g)
        self.assertEqual([d["role"] for d in result["drivers"]], ["police", "police", "speeder"])
        self.assertEqual(self.row(g, 2)[16], 0)                         # not drawn as a police car

    def test_solo_racer_against_ai_police(self):
        g = Game(0)
        self.lan_race(g, police=False)
        t, result = self.build(g)
        self.assertEqual(result["drivers"][0]["role"], "speeder")
        self.assertEqual(t.quota_police_slots, frozenset())
        self.assertEqual(t.quota_speeder_humans, frozenset({0}))
        self.assertTrue(t.quota_ai_police)

    def test_first_two_humans_police_on_every_pc(self):
        rosters = {}
        for local_slot in (0, 1, 2):
            g = Game(local_slot)
            self.three_humans(g, local_slot)
            with PatchedModule(g), tempfile.TemporaryDirectory() as d:
                t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True,
                                      sync_settings=("127.0.0.1", KEY))
                t._arm = lambda *a: None
                result = t._setup_lan_quota(None, BASE, self.CONFIG)
            self.assertEqual([d["role"] for d in result["drivers"]], ["police", "police", "speeder"])
            for slot in (0, 1):
                row = self.row(g, slot)
                # Only the local police driver takes the police constructor; a remote one stays networked.
                self.assertEqual(row[2], int(slot == local_slot))
                self.assertIn(row[15], tr.POLICE_BY_CLASS[3])
                self.assertEqual(row[16], tr.POLICE_LIVERY)       # police colours on every PC's screen
            self.assertEqual((self.row(g, 2)[2], self.row(g, 2)[15]), (0, 3))
            # AI police, then speeders on grid places the human racer does not use.
            speeders = [self.row(g, s) for s in range(11, 16)]     # with the human racer six
            self.assertNotIn(5, [r[5] for r in speeders])
            self.assertEqual(t.sync_cars, (self.row(g, 0)[15], self.row(g, 1)[15], 3))
            self.assertEqual(t.quota_racer_slots, (0, 1, 2, 11, 12, 13, 14, 15))
            rosters[local_slot] = [tuple(v for i, v in enumerate(self.row(g, s)) if i not in (0, 1, 2))
                                   for s in range(16)]
        # Apart from the local/remote flags, every PC builds the same roster.
        self.assertEqual(rosters[0], rosters[1])
        self.assertEqual(rosters[1], rosters[2])

    def test_two_police_drivers_share_paired_police(self):
        g = Game(0)
        self.lan_race(g, total=2, humans=2)
        g.mem.put(self.CONFIG + 0xF8 + 0x54, 0, 1, 0, 0, 0, 6, *([0] * 9), 8, tr.PLAYER_POLICE_SKIN, *([0] * 4))
        t, result = self.build(g, sync_settings=("127.0.0.1", KEY))
        self.assertEqual([d["role"] for d in result["drivers"]], ["police", "police"])
        police = [self.row(g, s) for s in range(2, 10)]
        self.assertEqual([(r[2], r[3]) for r in police], [(1, 0)] * 6 + [(1, 1)] * 2)  # AI cops, four backups, reserves
        self.assertEqual(len(t.police_rows), 8)
        self.assertEqual(t.quota_speeder_slots, frozenset(range(10, 16)))
        self.assertEqual(g.mem.read_words(None, self.CONFIG + 0xA8, 1), (16,))

    def test_each_pc_uses_the_backup_car_it_runs(self):
        for slot, hosting, own, channel in ((1, 1, 3, 1), (0, 0, 2, 0), (0, 1, 2, 0), (1, 0, 3, 1)):
            g = Game(slot)
            self.lan_race(g, total=2, humans=2)
            for s in (0, 1):
                g.mem.put(self.CONFIG + 0xF8 + s * 0x54, 1, int(s != slot), 0, 0, 0, 6 + s, *([0] * 9), 8,
                          tr.PLAYER_POLICE_SKIN, *([0] * 4))
            units = []
            with mock.patch.object(tr.RaceSetupTrace, "_set_cop_units", lambda s, h, b, data: units.append(data)), \
                    mock.patch.object(tr.RaceSetupTrace, "_lan_hosting", staticmethod(lambda h, b: bool(hosting))):
                t, _ = self.build(g, sync_settings=("127.0.0.1", KEY))
            self.assertEqual(units, [(6, own, 4, 5, 2, channel)])
            # Rows 2 and 3 are the AI cops, 4 and 5 the drivers' backups, 6 and 7 theirs, 8 and 9 for roadblocks.
            mine = (t.quota_host_units if hosting else set(range(2, 10)) - t.quota_host_units) - t.quota_roadblock_slots
            ai_cop = 2 if hosting else 3
            self.assertEqual(mine, {ai_cop, 2 + own, ai_cop + 4})
            self.assertEqual(t.quota_roadblock_slots, {8, 9})

    def test_line_up_for_any_mix_of_players(self):
        for humans in range(1, 7):
            for cops in range(0, min(humans, 2) + 1):
                views = []
                for hosting in (True, False):
                    g = Game(0)
                    self.lan_race(g, total=humans, humans=humans)
                    local = 0 if hosting else humans - 1
                    for s in range(humans):
                        skin = tr.PLAYER_POLICE_SKIN if s < cops else 0
                        g.mem.put(self.CONFIG + 0xF8 + s * 0x54, int(s == local), int(s != local), 0, 0, 0, 7 - s,
                                  *([0] * 9), 8, skin, *([0] * 4))
                    units = []
                    with mock.patch.object(tr.RaceSetupTrace, "_set_cop_units", lambda s, h, b, data: units.append(data)), \
                            mock.patch.object(tr.RaceSetupTrace, "_lan_hosting", staticmethod(lambda h, b: hosting)):
                        t, _ = self.build(g, sync_settings=("127.0.0.1", KEY))
                    total = g.mem.read_words(None, self.CONFIG + 0xA8, 1)[0]
                    rows = [self.row(g, s) for s in range(total)]
                    reserves = sum(r[3] for r in rows[humans:])
                    self.assertLessEqual(total, 16)
                    self.assertEqual(len(t.quota_speeder_slots), 6, (humans, cops))        # racers, human or AI
                    self.assertEqual(len(t.quota_all_police), cops + 2 + cops + 2 + reserves)
                    self.assertEqual(reserves, 2)
                    self.assertEqual(t.quota_roadblock_slots, {s for s in range(humans, total) if rows[s][3]})
                    self.assertEqual(len({r[5] for r in rows}), total)                     # a grid place each
                    self.assertEqual(units[0][2:4], (2 + cops, 3 + cops))
                    views.append(([r[3:] for r in rows], t.quota_host_units if humans == 2 else None))
                self.assertEqual(views[0], views[1])       # both PCs agree on the cars and on whose they are

    def test_other_rosters_untouched(self):
        g = Game(0)
        self.lan_race(g)
        g.mem.put(self.CONFIG + 0x98, 0)  # Single Race
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda *a: None
            self.assertIn("skipped", t._setup_lan_quota(None, BASE, self.CONFIG)["status"])
        self.assertEqual(self.row(g, 0)[2], 0)



class PageCache(unittest.TestCase):
    def test_a_page_is_read_once_a_stop_and_follows_the_mods_writes(self):
        game, reads = bytearray(0x3000), []
        game[0x1100:0x1108] = pack("<2I", 7, 8)

        def read_process(handle, address, buffer, size, _):
            reads.append((address, size))
            if not 0x10000 <= address <= 0x13000 - size:
                return 0
            ctypes.memmove(buffer, bytes(game[address - 0x10000:address - 0x10000 + size]), size)
            return 1
        with mock.patch.object(crash, "read_process", read_process):
            crash.memory.start()
            try:
                self.assertEqual(crash.read_words(1, 0x11100, 2), (7, 8))
                self.assertEqual(crash.read_words(1, 0x11104, 1), (8,))
                self.assertEqual(reads, [(0x11000, 0x1000)])
                crash.memory.wrote(0x11104, pack("<I", 9))
                self.assertEqual(crash.read_words(1, 0x11100, 2), (7, 9))
                self.assertEqual(crash.read_words(1, 0x11FFE, 1), (0,))      # over two pages: straight
                game[0x1FFE:0x2002] = b"abcd"
                crash.memory.wrote(0x11FFE, b"abcd")                         # a write over two pages: read again
                self.assertEqual(crash.read_words(1, 0x12000, 1), (unpack("<I", b"cd\0\0")[0],))
                self.assertIsNone(crash.read_words(1, 0x50000, 1))
                self.assertIsNone(crash.read_words(1, 0, 1))
            finally:
                crash.memory.stop()
            game[0x1100] = 1
            self.assertEqual(crash.read_words(1, 0x11100, 1), (1,))          # the game ran on


class Log(unittest.TestCase):
    def test_lines_are_written_in_order_without_waiting(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.jsonl"
            path.write_text("first\n")
            log = SessionLog(path)
            log.close()                                    # nothing written yet
            for number in range(500):
                with log.open("a", encoding="utf-8") as file:
                    file.write(f"{number}\n")
            log.close()
            self.assertEqual(path.read_text().split(), ["first", *map(str, range(500))])


class LogTransfer(unittest.TestCase):
    def test_logs_reach_the_other_pc(self):
        from threading import Thread
        quiet = mock.patch("builtins.print", lambda *a, **k: None)
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two, quiet:
            laptop, pc, port = Path(one), Path(two), free_port()
            (laptop / "logs").mkdir()
            name = "lan-five-four-20261222-192207-558750.jsonl"
            (laptop / "logs" / name).write_text('{"a": 1}\n' * 1000)
            (laptop / "logs" / "HP2 LAN Sync.ini").write_text("key")
            sent = []
            first = Thread(target=lambda: sent.append(log_transfer.upload(laptop, ("127.0.0.1", KEY), port, 20)))
            first.start()                                          # the laptop may start first
            sleep(0.3)
            self.assertEqual(log_transfer.download(pc, ("127.0.0.1", KEY), port, 20), 0)
            first.join()
            self.assertEqual(sent, [0])
            self.assertEqual([p.name for p in (pc / "logs" / "laptop").iterdir()], [name])
            self.assertEqual((pc / "logs" / "laptop" / name).read_text(), '{"a": 1}\n' * 1000)
            port = free_port()
            wrong = Thread(target=lambda: sent.append(log_transfer.upload(laptop, ("127.0.0.1", bytes(32)), port, 5)))
            wrong.start()
            self.assertEqual(log_transfer.download(pc, ("127.0.0.1", KEY), port, 3), 1)
            wrong.join()
            self.assertEqual(sent, [0, 1])

    def test_only_logs_are_unpacked(self):
        from io import BytesIO
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as folder:
            for name in ("../lan-five-four-20261222-1922.jsonl", "start.bat", "/tmp/x"):
                blob = BytesIO()
                with ZipFile(blob, "w") as archive:
                    archive.writestr(name, "x")
                with self.assertRaises(ValueError):
                    log_transfer.unpack_logs(blob.getvalue(), Path(folder) / "in")


class QuotaTick(unittest.TestCase):
    """Two-PC Be the Cop on one PC: slot 0 drives police, slot 1 is a human speeder."""

    def setUp(self):
        self.game = Game(local_slot=0)
        self.game.mem.put(RACE, BASE + tr.QUOTA_RACE_VTABLE)
        self.patch = PatchedModule(self.game)
        self.patch.__enter__()
        self.dir = tempfile.TemporaryDirectory()
        self.t = tr.RaceSetupTrace(Path(self.dir.name) / "r.jsonl", lan_be_the_cop_menu=True)
        self.t.game_pid = 4242
        self.t.quota_race = True
        self.t.quota_police_slots = frozenset({0})
        self.t.quota_speeder_humans = frozenset({1})
        self.t._arm = lambda *args: None
        self.host, self.guest = pair()
        self.t.sync = self.host
        pump(self.host, self.guest, 8)

    def tearDown(self):
        self.patch.__exit__()
        self.host.close()
        self.guest.close()
        self.dir.cleanup()

    def test_f6_puts_a_police_driver_ahead_of_the_leader(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-80, 80)]
        self.game.place(0, (-400.0, 0.0, 0.0), (0.0, 0.0, 0.0))            # the police driver, far behind
        self.game.place(1, (50.0, 3.0, 0.0), (30.0, 0.0, 0.0))             # the leading racer
        self.game.mem.put_floats(BODIES[1] + 0x2B4, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.t.quota_speeder_slots = frozenset({1})
        self.game.keys.add(tr.QUOTA_CATCH_UP_KEY)
        with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes), \
                mock.patch.object(type(self.t), "_quota_chased_actor", lambda s, h, w: 0):
            self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 100.0)
            position = self.game.mem.read_floats(BODIES[0] + 0x2A8, 3)
            self.assertAlmostEqual(position[0], 350.0, places=3)           # 300 m ahead of the leader
            self.assertAlmostEqual(position[1], 3.0 + tr.QUOTA_CATCH_UP_LIFT, places=3)
            # Held down: no second jump; pressed again too soon: refused.
            self.game.place(0, (-400.0, 0.0, 0.0), (0.0, 0.0, 0.0))
            self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 101.0)
            self.game.keys.discard(tr.QUOTA_CATCH_UP_KEY)
            self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 102.0)
            self.game.keys.add(tr.QUOTA_CATCH_UP_KEY)
            self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 103.0)
            self.assertAlmostEqual(self.game.mem.read_floats(BODIES[0] + 0x2A8, 1)[0], -400.0, places=3)

    def test_hits_slow_an_ai_racer_and_arrest_it_at_full_damage(self):
        self.end_setup()
        controller, entry, chief, tuning = 0x1D00_0000, 0x1D10_0000, 0x1D20_0000, 0x1D30_0000
        put = self.game.mem.put
        self.t.sync = None
        self.t.quota_speeder_humans = frozenset()
        self.t.quota_all_police = frozenset({0})
        put(STATE + tr.AI_TUNING, tuning)
        put(tuning + tr.BUST_SPEED, 0, 0)
        put(ACTORS[1] + tr.ACTOR_CONTROLLER, controller)
        put(ACTORS[1] + tr.FLAT_TYRES, 0)
        put(entry, *([0] * (tr.SUSPECT_ENTRY // 4)))
        put(entry + 0x1C, chief)
        put(entry + 0x2C, controller)
        put(entry + tr.SUSPECT_STATE, 2)
        put(chief + 0x170, ACTORS[0])
        shares, logs, now = [], [], [10.0]
        with mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)), \
                mock.patch.object(type(self.t), "_set_ai_speed_shares",
                                  lambda s, h, b, wanted: shares.append(dict(wanted)) or "set"), \
                mock.patch.object(type(self.t), "_quota_log", lambda s, payload: logs.append(payload)):
            def step(speed, cop=3.0, dt=1 / 60):
                now[0] += dt
                self.game.place(1, (0.0, 0.0, 0.0), (speed, 0.0, 0.0))
                self.game.place(0, (cop, 0.0, 0.0), (speed, 0.0, 0.0))
                return self.t._quota_ai_damage_action(None, BASE, STATE, WORLD, now[0])
            damage = lambda: sum(self.t.ai_damage[1]["by"].values())
            step(40.0)
            self.assertEqual(self.game.mem.read_floats(tuning + tr.BUST_SPEED, 2)[1], tr.QUOTA_BUST_TIME)
            step(39.8)                                  # braking beside a cop: no hit
            step(30.0, cop=50.0)                        # a wall, nobody near: no hit
            step(30.0, dt=0.3)
            self.assertEqual(damage(), 0.0)
            step(24.0)                                  # rammed: 6 m/s in one step
            step(24.0, dt=0.3)
            self.assertAlmostEqual(damage(), ((6 - 35 / 60) * 3.6 - 4) * 0.75, places=3)
            put(ACTORS[1] + tr.FLAT_TYRES, 1)           # spikes: a flat tyre, no damage
            step(24.0)
            self.assertAlmostEqual(damage(), 11.625, places=3)
            step(2.0)                                   # rammed again, as much as one hit can do
            step(2.0, dt=0.3)
            self.assertAlmostEqual(damage(), 11.625 + tr.AI_HIT_MOST, places=3)
            self.assertEqual(shares[-1], {controller: 0.93})
            action = None
            for speed in (10.0, 40.0, 10.0, 40.0, 10.0):
                step(speed)
                action = step(speed, dt=0.3) or action
            self.assertEqual(shares[-1], {controller: 0.75})
            self.assertEqual(action[:3], (tr.SUSPECT_RESULT, entry, (1,)))     # the game's own arrest
            self.assertEqual(logs[-1]["probe"] if logs[-1]["probe"] != "lan_quota_ai_speed" else
                             logs[-2]["probe"], "lan_quota_ai_damage_bust")
            put(entry + tr.SUSPECT_STATE, 0)            # it got away: slowly repaired
            before = damage()
            step(40.0, dt=1.0)
            self.assertAlmostEqual(damage(), before - tr.AI_REPAIR_RATE, places=3)

    def test_flat_tyres_come_back_after_15_seconds_without_a_pursuit(self):
        self.end_setup()
        controller, entry = 0x1D00_0000, 0x1D10_0000
        put, tyres = self.game.mem.put, ACTORS[1] + tr.FLAT_TYRES
        self.t.sync = None
        self.t.quota_speeder_humans = frozenset()
        put(entry + 0x2C, controller)
        put(entry + tr.SUSPECT_STATE, 2)
        put(tyres, 3, 1000)
        put(controller + tr.SPIKE_HIT, 1)
        with mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)), \
                mock.patch.object(type(self.t), "_controller_of", lambda *a: (controller, (0, 0, 0))):
            check = lambda now: self.t._quota_tyre_tick(None, BASE, STATE, WORLD, now)
            check(10.0)
            check(40.0)                                  # chased all along: still flat
            self.assertEqual(self.game.mem.read_words(None, tyres, 1), (3,))
            put(entry + tr.SUSPECT_STATE, 0)
            check(41.0)
            check(54.0)
            self.assertEqual(self.game.mem.read_words(None, tyres, 1), (3,))
            put(entry + tr.SUSPECT_STATE, 2)             # a new pursuit starts the 15 seconds again
            check(54.5)
            put(entry + tr.SUSPECT_STATE, 0)
            check(69.0)
            self.assertEqual(self.game.mem.read_words(None, tyres, 1), (3,))
            check(69.6)
            self.assertEqual(self.game.mem.read_words(None, tyres, 2), (0, 0xFFFFFFFF))
            self.assertEqual(self.game.mem.byte(controller + tr.SPIKE_HIT), 0)

    def test_f6_in_a_pursuit_jumps_ahead_of_the_chased_racer(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-80, 80)]
        self.game.place(0, (-400.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.place(1, (50.0, 3.0, 0.0), (30.0, 0.0, 0.0))
        self.game.mem.put_floats(BODIES[1] + 0x2B4, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.t.quota_speeder_slots = frozenset({1})
        self.game.keys.add(tr.QUOTA_CATCH_UP_KEY)
        with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes), \
                mock.patch.object(type(self.t), "_quota_chased_actor", lambda s, h, w: ACTORS[1]):
            self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 100.0)
        self.assertAlmostEqual(self.game.mem.read_floats(BODIES[0] + 0x2A8, 1)[0], 200.0, places=3)
        self.assertLess(max(tr.QUOTA_CATCH_UP_CHASE_LEADS), tr.QUOTA_LOSE_DISTANCE)

    def test_f6_loads_the_map_there_and_lands_on_the_road(self):
        def flat(height):       # one 200 m square face around x = 350, one grid cell
            corners = [(250, height, -100), (450, height, -100), (450, height, 100), (250, height, 100)]
            face = b"".join(pack("<3f", *c) for c in corners) + bytes(4) + pack("<3h", 0, 16383, 0) + bytes(6)
            return pack("<2I", 1, 0) + face + pack("<4f", 250, -100, 1000, 1000) + pack("<2I", 1, 1) \
                + pack("<2HI", 1, 0, 0) + pack("<H", 0)
        self.assertEqual(tr.ground_heights(flat(20.0), 350.0, 0.0), [20.0])
        self.assertEqual(tr.ground_heights(flat(20.0), 460.0, 0.0), [])
        nodes = [(10.0 * i, 21.0 if i > 10 else 0.0, 0.0) for i in range(-80, 80)]   # the road climbs
        self.game.place(0, (-400.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.place(1, (50.0, 3.0, 0.0), (30.0, 0.0, 0.0))
        self.game.mem.put_floats(BODIES[1] + 0x2B4, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.t.quota_speeder_slots = frozenset({1})
        self.t.ground_track = track = 0x2200_0000
        self.t.ground_parts = [(2, flat(2.0)), (5, flat(20.0))]      # a road below, near the leader's height
        self.game.keys.add(tr.QUOTA_CATCH_UP_KEY)
        with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes), \
                mock.patch.object(type(self.t), "_quota_chased_actor", lambda s, h, w: 0):
            action = self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 100.0)
        routine, this, args, _, (kind, leader, body, (pose, compartment)) = action
        self.assertEqual((routine, this, args), (tr.TRACK_MOVE_PLAYER, track, (0, 5)))
        self.assertEqual((kind, leader, body, compartment), ("quota_catch_up", 1, BODIES[0], 5))
        self.assertAlmostEqual(self.game.mem.read_floats(BODIES[0] + 0x2A8, 1)[0], -400.0, places=3)  # map first
        self.t._quota_catch_up_place(None, body, pose, leader, compartment)
        x, y, _ = self.game.mem.read_floats(BODIES[0] + 0x2A8, 3)
        self.assertGreater(x, 300.0)
        self.assertAlmostEqual(y, 20.0 + tr.QUOTA_CATCH_UP_CLEARANCE, places=3)

    def test_ai_patrols_use_single_player_spawns_ahead(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-80, 80)]
        identity = (1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0)
        self.t.quota_patrol_basis = tr.RacingLine(nodes), identity, (1.0, 0.0)
        spawns = [(-50.0, 2.0, 3.0),     # behind the driver
                  (20.0, 5.0, 4.0),      # too close
                  (90.0, 6.0, -3.0),     # first ahead
                  (100.0, 6.5, 2.0),     # too close to the first
                  (140.0, 6.5, 80.0),    # on a shortcut
                  (160.0, 7.0, 1.0)]     # second ahead
        with mock.patch.object(type(self.t), "_police_spawn_points", lambda s, h, b: spawns):
            poses = self.t._quota_patrol_spawns(None, BASE, (0.0, 1.0, 0.0), 2)
        self.assertEqual([pose[:3] for pose in poses],
                         [(90.0, 6.0 + tr.QUOTA_PATROL_CLEARANCE, -3.0), (160.0, 7.0 + tr.QUOTA_PATROL_CLEARANCE, 1.0)])

    def test_lost_suspect_radio_uses_the_chasing_players_voice(self):
        entry, pursuer, players = 0x1D10_0000, 0x1D20_0000, 0x1D30_0000
        self.game.mem.put(entry + 0x1C, pursuer)
        self.game.mem.put(entry + 0x28, 1)
        self.game.mem.put(BASE + tr.GAME_STATE_POINTER, STATE)
        self.game.mem.put(STATE + 0x4C, players)
        self.game.mem.put(players + 0x148C4, pursuer)
        self.game.mem.put(players + 0x148C8, 0x1D40_0000)
        self.assertEqual(self.t._pursuer_voice(None, BASE, entry), 0)
        self.game.mem.put(players + 0x148C4, 0x1D50_0000)
        self.game.mem.put(players + 0x148C8, pursuer)
        self.assertEqual(self.t._pursuer_voice(None, BASE, entry), 1)
        self.game.mem.put(players + 0x148C8, 0x1D40_0000)
        self.assertIsNone(self.t._pursuer_voice(None, BASE, entry))           # an AI unit

    def damage(self, now):
        self.t._quota_damage_tick(None, BASE, STATE, WORLD, 1, now)

    def hit(self, now, side=(3.0, 0.0, 0.0), police=(-20.0, 0.0, 30.0), pushed=0.0):
        """One contact from the side; pushed: the jolt in m/s the racer's car takes."""
        self.game.place(1, (0.0, 0.0, 0.0), (0.0, 0.0, 30.0))
        self.game.place(0, (20.0, 0.0, 0.0), (0.0, 0.0, 30.0))
        self.damage(now)
        self.game.place(0, side, police)
        self.game.place(1, (0.0, 0.0, 0.0), (-pushed, 0.0, 30.0))
        self.damage(now + 0.02)
        self.game.place(0, (20.0, 0.0, 0.0), (0.0, 0.0, 30.0))
        self.damage(now + 0.04)
        self.damage(now + 0.4)
        return sum(self.t.quota_damage.values())

    def test_human_racer_is_hurt_by_hits(self):
        self.t.quota_all_police, self.t.quota_police_slots = frozenset({0}), frozenset({0})
        self.t.quota_own_stars = 1                                          # chased: no repair
        self.assertAlmostEqual(self.hit(1.0), tr.QUOTA_TOUCH_MOST)          # 72 km/h closing, no jolt: a push
        self.t.quota_damage = {}
        jolt = (6.0 - tr.AI_HIT_GRIP * 0.02) * 3.6
        self.assertAlmostEqual(self.hit(2.0, police=(-8.0, 0.0, 30.0), pushed=6.0),
                               (jolt - tr.AI_HIT_FLOOR) * tr.QUOTA_HIT_RATE)           # below the most a hit can do
        self.t.quota_damage = {}
        self.assertEqual(self.hit(3.0, police=(-90.0, 0.0, 30.0), pushed=40.0), tr.QUOTA_HIT_MOST)  # never a bust at once
        self.t.quota_damage = {}
        self.assertEqual(self.hit(4.0, side=(4.9, 0.0, 0.0), police=(0.0, 0.0, -40.0)), 0.0)     # driving past
        self.t.quota_police_slots, self.t.quota_ai_police = frozenset(), frozenset({0})
        self.game.mem.put(BODIES[0] + tr.BODY_SHOWN, 1)
        self.assertEqual(self.hit(5.0, pushed=40.0), tr.QUOTA_HIT_MOST * tr.AI_HIT_BY_AI)        # an AI cop: half
        self.t.quota_police_slots, self.t.quota_ai_police = frozenset({0}), frozenset()
        self.t.quota_damage = {}
        for number in range(10):
            self.assertIsNone(self.t.quota_arrest_pending)
            self.hit(10.0 + number, pushed=40.0)
        self.assertEqual(self.t.quota_arrest_pending, (0, 1))               # ten full hits
        self.assertIn((tr.QUOTA_ARREST, tr.quota_target(0, 1)), self.t.quota_applied)

    def test_roadblock_with_two_cars_and_spikes(self):
        """The strip bursts tyres and costs nothing; only hitting a car costs QUOTA_ROADBLOCK_DAMAGE."""
        self.t.quota_all_police, self.t.quota_police_slots = frozenset({0, 7}), frozenset({7})
        self.t.quota_roadblock_slots = frozenset({0})
        self.t.quota_own_stars = 1
        put = self.game.mem.put
        put(BODIES[0] + tr.BODY_SHOWN, 1)
        put(ACTORS[1] + tr.FLAT_TYRES, 0)
        real = type(self.t)._human_actor
        def drive(x, now):                                  # the car stands at x = 0, the racer passes at x
            for step in range(24):
                self.game.place(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
                self.game.place(1, (x, 0.0, -12.0 + step), (0.0, 0.0, 30.0 if x or step < 9 else 5.0))
                if step == 10:
                    put(ACTORS[1] + tr.FLAT_TYRES, 0x0F)    # over the spikes
                self.damage(now + step / 30)
            self.game.place(0, (90.0, 0.0, 0.0), (0.0, 0.0, 0.0))
            self.damage(now + 1.2)
            self.damage(now + 1.6)
            return round(sum(self.t.quota_damage.values()), 1)
        with mock.patch.object(type(self.t), "_human_actor",
                               staticmethod(lambda h, w, slot: (0, 0) if slot == 7 else real(h, w, slot))):
            self.assertEqual(drive(3.5, 1.0), 0.0)                     # through the gap, over the spikes
            self.assertEqual(drive(0.0, 5.0), tr.QUOTA_ROADBLOCK_DAMAGE)  # into the car, flat tyres and all

    def test_human_racer_is_repaired(self):
        self.t.quota_all_police = self.t.quota_police_slots = frozenset({0})
        self.game.place(1, (0.0, 0.0, 0.0), (0.0, 0.0, 30.0))
        self.game.place(0, (90.0, 0.0, 0.0), (0.0, 0.0, 30.0))
        self.t.quota_damage, self.t.quota_own_stars = {0: 20.0}, 0
        self.damage(1.0)
        self.damage(1.25)
        self.assertEqual(self.t.quota_damage, {0: 20.0})                    # chased
        self.t.quota_own_stars = None                                       # he got away
        for step in range(40):
            self.damage(1.5 + step * 0.25)
        self.assertEqual(self.t.quota_damage, {0: 20.0})                    # not yet: 10 s first
        self.t.quota_own_stars = 0
        self.damage(11.5)                                                   # chased again: 10 s from the start
        self.t.quota_own_stars = None
        for step in range(41):
            self.damage(11.75 + step * 0.25)
        self.assertAlmostEqual(self.t.quota_damage[0], 20.0 - 0.25 * tr.QUOTA_REPAIR_RATE, places=3)
        for step in range(16):
            self.damage(22.0 + step * 0.25)
        self.assertAlmostEqual(self.t.quota_damage[0], 20.0 - 4.25 * tr.QUOTA_REPAIR_RATE, places=3)

    def test_human_racer_drives_on_with_flat_tyres(self):
        """The game would hold his brake 600 ticks after the tyres burst."""
        self.t.quota_speeder_humans = self.t.quota_speeder_slots = frozenset({1})
        self.t.sync = None
        clock, state = BASE + tr.RACE_CLOCK, ACTORS[1] + tr.FLAT_TYRES
        self.game.mem.put(state, 3, 1000)
        with mock.patch.object(type(self.t), "_local_lan_slot", lambda *a: 1), \
                mock.patch.object(type(self.t), "_suspect_entries", lambda *a: ()), \
                mock.patch.object(type(self.t), "_controller_of", lambda *a: (0, None)):
            for number in range(50):                        # 12.5 seconds, 60 ticks each
                now = 1000 + number * 15
                self.game.mem.put(clock, now)
                self.t._quota_tyre_tick(None, BASE, STATE, WORLD, 50.0 + number / 4)
                flat, burst = self.game.mem.read_words(None, state, 2)
                self.assertEqual(flat, 3)
                self.assertLess(now + 15 - burst, 600)
            self.assertEqual(burst, now - tr.TYRE_FLAT_TICKS)

    def test_copies_get_the_tyres_their_owner_says(self):
        put, tyres = self.game.mem.put, lambda slot: self.game.mem.read_words(None, ACTORS[slot] + tr.FLAT_TYRES, 2)
        put(BASE + tr.RACE_CLOCK, 700)
        self.t.quota_speeder_slots = self.t.quota_speeder_humans = frozenset({0, 1})
        self.t.quota_local_racer = 0
        put(ACTORS[0] + tr.FLAT_TYRES, 5, 100)
        put(ACTORS[1] + tr.FLAT_TYRES, 0, 0xFFFFFFFF)
        told = [None]
        self.t.sync = mock.Mock(tyres=lambda now: told[0], hosting=True)
        with mock.patch.object(type(self.t), "_queue_tire_sound", lambda *a: popped.append(a[-1])):
            popped = []
            copy = lambda now: self.t._quota_copy_tyres(None, BASE, WORLD, now)
            copy(1.0)
            self.assertEqual((self.t.sync.own_tyres, tyres(1)), (5, (0, 0xFFFFFFFF)))    # the other PC is silent
            told[0] = 0b1100 << 4
            copy(1.1)
            copy(1.2)
            self.assertEqual((tyres(1), popped), ((0b1100, 700), [0b1100]))
            told[0] = 0
            copy(1.3)
            self.assertEqual(tyres(1)[0], 0b1100)                   # it may only have burst here first
            copy(1.4 + tr.COPY_TYRE_SECONDS)
            self.assertEqual(tyres(1), (0, 0xFFFFFFFF))
            self.assertEqual(tyres(0), (5, 100))                    # his own are never touched
        self.t.sync = None

    def test_hidden_backup_car_on_the_grid_does_no_damage(self):
        self.t.quota_all_police, self.t.quota_police_slots = frozenset({0}), frozenset()
        self.game.place(1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))                # waiting at the start
        self.game.place(0, (3.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.mem.put(BODIES[0] + tr.BODY_SHOWN, 0)
        for step in range(40):
            self.damage(1.0 + step * 0.25)
        self.assertEqual(self.t.quota_damage, {})
        self.game.mem.put(BODIES[0] + tr.BODY_SHOWN, 1)
        self.damage(12.0)
        self.damage(12.2)
        self.assertGreater(self.t.quota_damage[0], 0)

    def test_held_racer_is_busted(self):
        self.t.quota_all_police = self.t.quota_police_slots = frozenset({0})
        self.game.place(1, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))               # nearly stopped
        self.game.place(0, (0.0, 0.0, 4.5), (0.0, 0.0, 1.0))               # boxed in, no impact
        now = 10.0
        for _ in range(17):
            self.damage(now)
            now += 0.25
        self.assertIsNone(self.t.quota_arrest_pending)                      # 4 s: not yet
        for _ in range(12):
            self.damage(now)
            now += 0.25
        self.assertEqual(self.t.quota_arrest_pending, (0, 1))               # 15 % a second, 7 s

    def tick(self):
        result = self.t._quota_tick(None, BASE, STATE, WORLD, 200.0)
        self.game.advance()
        return result

    def test_remote_bust_is_replayed_through_the_native_handler(self):
        event = (1, lvs.QUOTA_BUST, lvs.quota_target(1, 5))
        self.t._accept_quota_event(None, BASE, STATE, event, 200.0)
        self.t._accept_quota_event(None, BASE, STATE, event, 200.0)   # duplicate delivery
        routine, native, args, _, completion = self.tick()
        self.assertEqual((routine, native, args), (tr.QUOTA_BUST_HANDLER, RACE, (1, 5, 0)))
        self.assertEqual(completion[0], "quota_bust")
        self.assertTrue(self.t.quota_replaying)
        self.assertIsNone(self.tick())   # queued once only

    def test_held_f8_arrests_a_slow_human_speeder_in_range(self):
        self.game.keys.add(tr.COP_ARREST_KEY)
        for _ in range(tr.COP_ARREST_STEPS + 1):
            self.assertIsNone(self.tick())
        target = lvs.quota_target(0, 1)
        self.assertEqual([e[1:3] for e in self.host.events], [(lvs.QUOTA_ARREST, target)])
        for _ in range(tr.COP_ARREST_STEPS + 1):   # no second arrest of the same speeder
            self.tick()
        self.assertEqual(len(self.host.events), 1)

    def test_no_arrest_when_too_fast_or_released(self):
        self.game.keys.add(tr.COP_ARREST_KEY)
        self.game.place(1, (0.0, 0.0, 0.0), (20.0, 0.0, 0.0))
        for _ in range(tr.COP_ARREST_STEPS + 1):
            self.tick()
        self.game.place(1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        for _ in range(tr.COP_ARREST_STEPS // 2):
            self.tick()
        self.game.keys.discard(tr.COP_ARREST_KEY)
        self.tick()
        self.game.keys.add(tr.COP_ARREST_KEY)
        for _ in range(tr.COP_ARREST_STEPS // 2):
            self.tick()
        self.assertEqual(len(self.host.events), 0)

    def end_setup(self):
        state_ptr, network = BASE + tr.GAME_STATE_POINTER, 0x1B00_0000
        self.game.mem.put(state_ptr, STATE)
        self.game.mem.put(STATE + 0x68, network)
        self.game.mem.put(network + 8, 5)
        self.t.quota_speeder_slots = frozenset({1})
        self.t.quota_end_allowed = False

    def test_race_ends_when_every_speeder_is_done(self):
        self.end_setup()
        self.assertIsNone(self.t._quota_end_action(None, BASE))          # speeder 1 still racing
        self.assertEqual(self.t._quota_still_racing(None, BASE, STATE), (1,))
        self.game.set_slot(1, "busted")
        routine, native, args, _, completion = self.t._quota_end_action(None, BASE)
        self.assertEqual((routine, native, args), (tr.QUOTA_END_ROUTINE, RACE, (tr.QUOTA_END_SECONDS,)))
        self.assertTrue(self.t.quota_end_allowed)
        self.assertIsNone(self.t._quota_end_action(None, BASE))          # once only

    def test_busted_speeder_counts_as_done(self):
        # The Quota handler leaves the speeder's record racing; the captured bust counts.
        self.end_setup()
        self.t._accept_quota_event(None, BASE, STATE, (1, lvs.QUOTA_BUST, lvs.quota_target(0, 1)), 200.0)
        self.assertEqual(self.t._quota_still_racing(None, BASE, STATE), ())
        self.assertIsNotNone(self.t._quota_end_action(None, BASE))

    def test_finished_speeder_counts_as_done(self):
        self.end_setup()
        self.game.set_slot(1, "finished")
        self.assertIsNotNone(self.t._quota_end_action(None, BASE))

    def test_guest_never_ends_the_race(self):
        self.end_setup()
        self.t.sync = self.guest
        self.game.set_slot(1, "busted")
        self.assertIsNone(self.t._quota_end_action(None, BASE))

    def test_hidden_speeder_is_shown(self):
        self.end_setup()
        self.game.mem.put(BASE + tr.GAME_STATE_POINTER, STATE)
        self.game.mem.put(STATE + 0x44, WORLD)
        controller = 0x1C00_0000
        self.game.mem.put(ACTORS[1] + tr.ACTOR_CONTROLLER, controller)
        self.game.mem.put(controller + 0x170, ACTORS[1])
        self.game.mem.put(BODIES[1] + 0x2D8, 0)
        routine, native, args, _, completion = self.t._quota_show_action(None, BASE)
        self.assertEqual((routine, native, args), (tr.SET_ACTOR_ENABLED, controller, (1,)))
        self.t.quota_show_at = 0.0
        self.game.mem.put(BODIES[1] + 0x2D8, 1)
        self.assertIsNone(self.t._quota_show_action(None, BASE))
        self.t.quota_show_at = 0.0
        self.game.mem.put(BODIES[1] + 0x2D8, 0)
        self.assertIsNone(self.t._quota_show_action(None, BASE))   # once: the game hides far cars itself
        self.t.quota_enabled.clear()
        self.t.quota_show_at = 0.0
        self.t.quota_busted.add(1)                 # a busted speeder stays as the race left it
        self.assertIsNone(self.t._quota_show_action(None, BASE))

    def test_idle_ai_patrol_chases_a_nearby_racer(self):
        self.end_setup()
        self.game.mem.put(STATE + 0x44, WORLD)
        self.t.quota_ai_police = frozenset({0})
        cop, racer, table, links = 0x1C10_0000, 0x1C20_0000, 0x1C30_0000, 0x1C40_0000
        self.game.mem.put(links + 0x10, 0x200)
        for actor, controller in ((ACTORS[0], cop), (ACTORS[1], racer)):
            self.game.mem.put(actor + tr.ACTOR_CONTROLLER, controller)
            self.game.mem.put(controller + 0x170, actor)
            self.game.mem.put(controller + 4, links)
        self.game.mem.put(cop, table)
        self.game.mem.put(table + 0xE4, BASE + tr.AI_REQUEST_PURSUIT)
        self.game.place(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.place(1, (60.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        routine, native, args, _, completion = self.t._quota_hunt_action(None, BASE, WORLD)
        self.assertEqual((routine, native, args), (tr.AI_REQUEST_PURSUIT, cop, (racer, 0)))
        self.assertEqual(completion[0], "quota_ai_pursuit")
        # Once a second has passed: a racer already chased is left alone.
        self.t.quota_hunt_at = 0.0
        self.game.mem.put(racer + 0x200 + 0xC, 0x1C50_0000)
        self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))
        # Too far to see.
        self.t.quota_hunt_at = 0.0
        self.game.mem.put(racer + 0x200 + 0xC, 0)
        self.game.place(1, (400.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))

    def test_suspect_table_moves_to_four_entries(self):
        mem = Memory()
        for rva, old, _ in tr.SUSPECT_REFS:
            mem.put(BASE + rva, old)
        for rva in tr.SUSPECT_LIMITS:
            mem.write_data(None, BASE + rva, b"\x02\x00")
        entry = bytes(range(0x58)) + bytes(4) + bytes(range(0x74 - 0x5C))
        mem.write_data(None, BASE + 0x3030B0, entry + entry)
        table = 0x2000_0000

        def read_process(handle, address, buffer, size, _):
            try:
                C_data = bytes(mem.bytes[address + i] for i in range(size))
            except KeyError:
                return 0
            ctypes.memmove(buffer, C_data, size)
            return 1

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(tr, "read_words", mem.read_words), \
                mock.patch.object(tr, "read_process", read_process), \
                mock.patch.object(tr, "_write_data", mem.write_data), \
                mock.patch.object(tr, "flush_instruction_cache", lambda *a: 1), \
                mock.patch.object(tr, "virtual_alloc", lambda *a: table):
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            result = t._relocate_suspects(None, BASE)
            self.assertEqual(result["status"], "moved")
            self.assertEqual(t.suspect_entries, tuple(table + i * 0x74 for i in range(4)))
            self.assertEqual(bytes(mem.bytes[table + i] for i in range(4 * 0x74)), entry * 4)
            refs = {rva: mem.read_words(None, BASE + rva, 1)[0] for rva, _, _ in tr.SUSPECT_REFS}
            self.assertEqual(refs[0x0AACA2], table)                  # StartPursuit's first entry
            self.assertEqual(refs[0x0AACC2], table + 4 * 0x74)       # and its loop end
            self.assertEqual(refs[0x0ABD81], table + 0x58)
            self.assertEqual(refs[0x0ABD8F], table + 4 * 0x74 + 0x58)
            self.assertEqual(refs[0x0ABDAD], table + 0x2C)
            self.assertEqual(refs[0x0ABEA2], table + 4 * 0x74 + 0x2C)
            self.assertTrue(all(mem.bytes[BASE + rva] == 4 for rva in tr.SUSPECT_LIMITS))
            self.assertEqual(t._relocate_suspects(None, BASE)["status"], "already")

    def test_suspect_table_left_alone_on_unknown_code(self):
        mem = Memory()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tr, "read_words", mem.read_words):
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            self.assertEqual(t._relocate_suspects(None, BASE)["status"], "code differs")
            self.assertIsNone(t.suspect_entries)

    def test_two_ai_patrols_chase_two_racers_on_the_moved_table(self):
        self.end_setup()
        self.game.mem.put(STATE + 0x44, WORLD)
        self.t.quota_ai_police = frozenset({0})
        self.t.suspect_entries = tuple(0x2000_0000 + i * 0x74 for i in range(4))
        cop, racer, table, links = 0x1C10_0000, 0x1C20_0000, 0x1C30_0000, 0x1C40_0000
        self.game.mem.put(links + 0x10, 0x200)
        for actor, controller in ((ACTORS[0], cop), (ACTORS[1], racer)):
            self.game.mem.put(actor + tr.ACTOR_CONTROLLER, controller)
            self.game.mem.put(controller + 0x170, actor)
            self.game.mem.put(controller + 4, links)
        self.game.mem.put(cop, table)
        self.game.mem.put(table + 0xE4, BASE + tr.AI_REQUEST_PURSUIT)
        self.game.place(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.place(1, (60.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        writes = {}
        with mock.patch.object(type(self.t), "_free_racers",
                                  lambda s, h, w: ([(1, racer, (60.0, 0.0, 0.0))], 2)), \
                mock.patch.object(tr, "_write_data", lambda h, a, data: writes.__setitem__(a, data)):
            action = self.t._quota_hunt_action(None, BASE, WORLD)
        # Two racers already chased: on four entries the patrol still takes a third.
        self.assertEqual(action[:3], (tr.AI_REQUEST_PURSUIT, cop, (racer, 0)))
        self.assertEqual(writes.get(BASE + tr.PURSUIT_LOCKS), b"\x00\x00")
        self.t.quota_hunt_at = 0.0
        self.t.suspect_entries = None                     # stock table: only while nobody is chased
        with mock.patch.object(type(self.t), "_free_racers",
                               lambda s, h, w: ([(1, racer, (60.0, 0.0, 0.0))], 1)):
            self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))

    def test_siren_starts_a_pursuit_on_the_nearest_racer(self):
        self.end_setup()
        self.t.quota_local_police = 0
        cop, racer, table, links = 0x1C10_0000, 0x1C20_0000, 0x1C30_0000, 0x1C40_0000
        self.game.mem.put(links + 0x10, 0x200)
        for actor, controller in ((ACTORS[0], cop), (ACTORS[1], racer)):
            self.game.mem.put(actor + tr.ACTOR_CONTROLLER, controller)
            self.game.mem.put(controller + 0x170, actor)
            self.game.mem.put(controller + 4, links)
        self.game.mem.put(cop, table)
        self.game.mem.put(table + 0xE4, BASE + tr.DRIVER_REQUEST_PURSUIT)
        self.game.place(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.game.place(1, (-60.0, 0.0, 0.0), (30.0, 0.0, 0.0))   # behind the police car
        self.assertIsNone(self.t._quota_siren_action(None, BASE, WORLD))   # siren off
        self.t.quota_siren_at = 0.0
        self.game.mem.put(ACTORS[0] + tr.COP_SIREN_FLAG, 1)
        writes = {}
        with mock.patch.object(tr, "_write_data", lambda h, a, data: writes.__setitem__(a, data)):
            routine, native, args, _, _ = self.t._quota_siren_action(None, BASE, WORLD)
        self.assertEqual(writes.get(BASE + tr.PURSUIT_LOCKS), b"\x00\x00")   # lock released first
        self.assertEqual((routine, native, args), (tr.DRIVER_REQUEST_PURSUIT, cop, (racer, 0)))

    def test_police_start_ahead_of_the_leading_racer(self):
        # A straight road along x, a node every 10 m; racers lined up from x=0 to x=50.
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-60, 60)]
        racers = {7: (0.0, 0.0, 1.0), 5: (30.0, 0.0, -1.0), 2: (50.0, 0.0, 1.0)}
        # The racing line runs towards +x: the racer at x=50 leads, the police wait ahead of it.
        front, places = tr.plan_police_starts(nodes, racers, 2, 300.0, 25.0)
        self.assertEqual(front, 2)
        self.assertEqual([p[0][0] for p in places], [350.0, 375.0])   # 300 m, then 25 m further
        cos, sin, heading = places[0][1]
        self.assertAlmostEqual(cos, 1.0)
        self.assertAlmostEqual(sin, 0.0)
        # The racing line runs towards -x: the racer at x=0 leads, whatever its grid index.
        front, places = tr.plan_police_starts(nodes[::-1], racers, 1, 300.0, 25.0)
        self.assertEqual(front, 7)
        self.assertEqual(places[0][0][0], -300.0)

    def test_place_on_the_line_where_roads_meet(self):
        # Out along z = 0 and back along z = 12, then over the first leg on a bridge.
        out = [(10.0 * i, 5.0, 0.0) for i in range(41)]
        back = [(400.0 - 10.0 * i, 5.0, 12.0) for i in range(21)]
        bridge = [(200.0, 20.0, 12.0 - 10.0 * i) for i in range(1, 60)]
        line = tr.RacingLine(out + back + bridge)
        self.assertFalse(line.closed)
        self.assertAlmostEqual(line.position((250.0, 5.5, 7.0), (1.0, 0.0))[0], 250.0)      # nearer to the way back
        self.assertGreater(line.position((250.0, 5.5, 5.0), (-1.0, 0.0))[0], 500.0)
        self.assertAlmostEqual(line.position((200.0, 5.5, 0.0))[0], 200.0)                  # under the bridge
        self.assertGreater(line.position((200.0, 21.0, 0.0))[0], 600.0)                     # on it
        self.assertEqual(line.at(1e6)[0], line.nodes[-1])                                   # never round again
        ring = tr.RacingLine([(0.0, 1.0, 0.0), (100.0, 1.0, 0.0), (100.0, 1.0, 100.0), (0.0, 1.0, 100.0), (0.0, 1.0, 0.0)])
        self.assertTrue(ring.closed)
        self.assertEqual((ring.length, ring.at(450.0)[0], ring.ahead(390.0, 10.0)), (400.0, (50.0, 1.0, 0.0), 20.0))

    def test_finish_line_comes_from_the_layout_that_runs(self):
        nodes = [(0.0, 1.0, 0.0), (100.0, 1.0, 0.0), (100.0, 1.0, 100.0), (0.0, 1.0, 100.0), (0.0, 1.0, 0.0)]
        def level(nodes, finish):
            line = pack("<I", len(nodes)) + b"".join(pack("<3f", x, y, -z) for x, y, z in nodes)
            points = pack("<6I", 0, 0, 0, 0, 0, 1) + pack("<6I", *[0x30] * 6) + pack("<3f", finish[0], finish[1], -finish[2])
            return bytes(4 * 8) + line + points + bytes(24)
        folder = Path(self.dir.name)
        for name, data in (("level00", level(nodes, (60.0, 1.0, 0.0))), ("level03", level(nodes[::-1], (0.0, 1.0, 30.0)))):
            (folder / name).mkdir()
            (folder / name / "level.dat").write_bytes(data)
        self.t.ground_folder = folder
        self.assertAlmostEqual(self.t._finish_metres(tr.RacingLine(nodes)), 60.0)
        self.assertAlmostEqual(self.t._finish_metres(tr.RacingLine(nodes[::-1])), 30.0)      # same ends, same count
        self.assertIsNone(self.t._finish_metres(tr.RacingLine([(x + 5.0, y, z) for x, y, z in nodes])))

    def test_f6_stops_before_the_finish_and_counts_laps_from_it(self):
        self.game.place(0, (-900.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        bodies = {0: BODIES[0], 1: BODIES[1], 2: 0x2300_0000}
        for slot in (1, 2):
            self.game.mem.put_floats(bodies[slot] + 0x2B4, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.game.keys.add(tr.QUOTA_CATCH_UP_KEY)
        def press(nodes, finish, places, laps):
            motion = {bodies[slot]: (place, (30.0, 0.0, 0.0)) for slot, place in places.items()}
            self.t.quota_speeder_slots, self.t.quota_laps = frozenset(places), laps
            self.t.quota_catch_up_at, self.t.quota_catch_up_held = float("-inf"), False
            with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes), \
                    mock.patch.object(type(self.t), "_finish_metres", lambda s, line: finish), \
                    mock.patch.object(type(self.t), "_human_actor", lambda s, h, w, slot: (slot + 1, bodies[slot])), \
                    mock.patch.object(type(self.t), "_body_motion", lambda s, h, body: motion[body]), \
                    mock.patch.object(type(self.t), "_cop_slot_state", lambda s, h, record: "racing"), \
                    mock.patch.object(type(self.t), "_quota_chased_actor", lambda s, h, w: 0):
                self.t._quota_catch_up(None, BASE, STATE, WORLD, 0, 100.0)
            return self.game.mem.read_floats(BODIES[0] + 0x2A8, 1)[0]
        road = [(10.0 * i, 0.0, 0.0) for i in range(101)]                        # point to point, 1000 m
        self.assertAlmostEqual(press(road, 900.0, {1: (300.0, 3.0, 0.0)}, {}), 600.0, places=3)
        self.assertAlmostEqual(press(road, 900.0, {1: (700.0, 3.0, 0.0)}, {}), 850.0, places=3)   # 50 m before it
        before = press(road, 900.0, {1: (300.0, 3.0, 0.0)}, {})
        self.assertEqual(press(road, 900.0, {1: (820.0, 3.0, 0.0)}, {}), before)                  # too near: stays
        # A circuit whose finish is at 1500 m: the car past the line's first node leads one still before it.
        ring = [(10.0 * i, 0.0, 0.0) for i in range(101)] + [(1000.0 - 10.0 * i, 0.0, 400.0) for i in range(101)] \
            + [(0.0, 0.0, 0.0)]
        length = tr.RacingLine(ring).length
        x = press(ring, 1500.0, {1: (100.0, 3.0, 0.0), 2: (300.0, 3.0, 400.0)}, {1: 1, 2: 1})
        self.assertGreater(length, 2000.0)
        self.assertAlmostEqual(x, 400.0, places=3)

    def test_start_points_stay_apart_on_a_coarse_spline(self):
        # Nodes 120 m apart (as on the logged track): two patrols 25 m apart are not one point.
        nodes = [(120.0 * i, 0.0, 0.0) for i in range(-10, 10)]
        racers = {7: (0.0, 0.0, 0.0), 2: (10.0, 0.0, 0.0)}
        _, places = tr.plan_police_starts(nodes, racers, 3, 300.0, [50.0, 25.0])
        self.assertEqual([round(p[0][0], 1) for p in places], [310.0, 360.0, 385.0])   # from the car at x = 10

    def test_ai_patrols_start_fifty_metres_beyond_the_police_driver(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-60, 60)]
        racers = {7: (0.0, 0.0, 1.0), 2: (50.0, 0.0, 1.0)}
        # One police driver at 300 m, then two patrols: 50 m further, then 25 m apart.
        front, places = tr.plan_police_starts(nodes, racers, 3, 300.0, [50.0, 25.0])
        self.assertEqual([p[0][0] for p in places], [350.0, 400.0, 425.0])

    def test_ai_patrol_is_placed_before_it_hunts(self):
        self.end_setup()
        self.game.mem.put(STATE + 0x44, WORLD)
        patrol = 0x1C10_0000
        self.game.mem.put(ACTORS[0] + tr.ACTOR_CONTROLLER, patrol)
        self.game.mem.put(patrol + 0x170, ACTORS[0])
        self.game.mem.put(patrol, BASE + tr.POLICE_CAR_VTABLE)
        self.game.place(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.t.quota_ai_police = frozenset({0})
        target = (400.0, 25.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
        self.t.quota_patrol_targets = {0: target}
        self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))       # not placed yet
        routine, native, args, pose, completion = self.t._quota_patrol_place_action(None, BASE, WORLD)
        self.assertEqual((routine, native, args), (tr.PLACE_ROADBLOCK_CAR, patrol, (1,)))
        # On the road: the landed police driver's height (slot 0 at y = 0), not 25 m above it.
        self.assertEqual(pose, (400.0, tr.QUOTA_PATROL_CLEARANCE, *target[2:]))
        self.assertEqual(completion[:2], ("quota_patrol_start", 0))
        self.assertIsNone(self.t.patrol_seed_points[0])                     # the seed leaves it there
        self.assertIsNone(self.t._quota_patrol_place_action(None, BASE, WORLD))  # once

    def test_hud_message_line_has_no_authored_busted(self):
        files = [(tr.ROLE_GUI_FILE, b"[<CARLIST>.GListBox]\r\n"),
                 (tr.HUD_GUI_FILE, b"[<TITLE_1>.FlashText]\r\nGUI.mText=Busted!\r\n\r\n[busted2.FlashText]\r\nGUI.mText=kTxtBusted\r\n")]
        header = 16 + sum(8 + len(name) + 1 for name, _ in files)
        start = header + (-header) % 4
        directory, data = b"", b""
        for name, body in files:
            directory += pack(">II", start + len(data), len(body)) + name.encode() + b"\0"
            data += body + bytes((-len(body)) % 4)
        viv = b"BIGF" + pack(">III", start + len(data), len(files), header) + directory
        viv += bytes(start - len(viv)) + data
        patched = tr.add_role_toggle(viv)
        position = 16 + 8 + len(tr.ROLE_GUI_FILE) + 1
        offset, size = unpack(">II", patched[position:position + 8])
        hud = patched[offset:offset + size]
        self.assertNotIn(b"Busted!", hud)
        self.assertIn(b"kTxtBusted", hud)                                  # the bust overlay keeps its text
        self.assertIsNone(tr.add_role_toggle(patched))

    def test_role_toggle_is_added_to_the_choose_car_dialog(self):
        files = [("pc\\pc.frm1", b"[a.GText]\r\n"), (tr.ROLE_GUI_FILE, b"[<CARLIST>.GListBox]\r\n\r\n")]
        header = 16 + sum(8 + len(name) + 1 for name, _ in files)
        start = header + (-header) % 4
        directory, data, offset = b"", b"", start
        for name, body in files:
            directory += pack(">II", offset, len(body)) + name.encode() + b"\0"
            data += body + bytes((-len(body)) % 4)
            offset = start + len(data)
        viv = b"BIGF" + pack(">III", start + len(data), len(files), header) + directory
        viv += bytes(start - len(viv)) + data
        patched = tr.add_role_toggle(viv)
        self.assertIsNone(tr.add_role_toggle(patched))                     # once
        entries, position = {}, 16
        for _ in range(2):
            offset, size = unpack(">II", patched[position:position + 8])
            end = patched.index(b"\0", position + 8)
            entries[patched[position + 8:end].decode()] = patched[offset:offset + size]
            position = end + 1
        self.assertEqual(entries["pc\\pc.frm1"], b"[a.GText]\r\n")         # untouched
        dialog = entries[tr.ROLE_GUI_FILE]
        self.assertTrue(dialog.startswith(b"[<CARLIST>.GListBox]"))
        self.assertIn(b"[<ROLE>.ToggleButton]", dialog)
        self.assertIn(b"GS_HIDE", dialog)
        self.assertIn(b"GUI.mZOrder=8", dialog)                            # in front, like Transmission
        # An older section is replaced, not doubled.
        old = patched.replace(b"GUI.mZOrder=8", b"GUI.mZOrder=9")
        again = tr.add_role_toggle(old)
        position = 16 + 8 + len(b"pc\\pc.frm1") + 1
        offset, size = unpack(">II", again[position:position + 8])
        self.assertEqual(again[offset:offset + size].count(b"[<ROLE>.ToggleButton]"), 1)
        self.assertIn(b"GUI.mZOrder=8", again[offset:offset + size])

    def test_role_toggle_is_filled_and_read(self):
        g = Game(0)
        dialog, toggle, transmission, stack = 0x1E10_0000, 0x1E20_0000, 0x1E30_0000, 0x1E40_0100
        g.mem.put(dialog + tr.DIALOG_TRANSMISSION, transmission)
        g.mem.put(toggle + tr.GUI_STYLE, 0x206)
        armed = []
        with PatchedModule(g), tempfile.TemporaryDirectory() as d, \
                mock.patch.object(tr, "virtual_alloc", lambda *a: 0x1E50_0000):
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda h, b, offset: armed.append(offset)
            context = tr.Wow64Context()
            context.edi, context.esp, context.ebp, context.eip = dialog, stack, stack + 0x100, BASE + tr.CHOOSECAR_END
            call = t._role_dialog(None, BASE, "role_dialog_end", 7, context)
            # The dialog asks for its <ROLE> control by name and comes back to the probe.
            self.assertEqual((call.eip, call.ecx), (BASE + tr.GUI_FIND_CONTROL, dialog))
            self.assertEqual(g.mem.read_words(None, call.esp, 2), (BASE + tr.CHOOSECAR_END, 0x1E50_0000))
            call.eax = toggle
            replay = t._role_dialog(None, BASE, "role_dialog_end", 7, call)
            self.assertEqual((replay.eip, replay.esp), (BASE + tr.CHOOSECAR_BLOCK, stack))
            self.assertEqual(g.mem.read_words(None, dialog + tr.DIALOG_TRANSMISSION, 1), (toggle,))
            for name, value in (("role_text_first", 0x6A1), ("role_value_first", 0),
                                ("role_text_second", 0x18), ("role_value_second", 1)):
                t._role_dialog(None, BASE, name, 7, replay)
                self.assertEqual(g.mem.read_words(None, stack, 1), (value,))
            t._role_dialog(None, BASE, "role_dialog_end", 7, replay)
            self.assertEqual(g.mem.read_words(None, dialog + tr.DIALOG_TRANSMISSION, 1), (transmission,))
            self.assertEqual(g.mem.read_words(None, toggle + tr.GUI_STYLE, 1), (0x204,))    # shown
            # Choose Car with Police selected: the row's skin becomes the police appearance.
            select = tr.Wow64Context()
            select.esp, select.ebp, select.eip = stack, stack + 0x100, BASE + tr.CHOOSECAR_SELECT
            call = t._role_dialog(None, BASE, "role_select", 7, select)
            self.assertEqual((call.eip, call.ecx), (BASE + tr.TOGGLE_VALUE, toggle))
            call.eax = tr.ROLE_POLICE
            back = t._role_dialog(None, BASE, "role_select", 7, call)
            self.assertEqual(back.eip, BASE + tr.CHOOSECAR_SELECT)
            self.assertEqual(g.mem.read_words(None, stack + 0x100 - 0x50, 1), (tr.PLAYER_POLICE_SKIN,))
            # The host refuses car 7, class 5's only police car: it gets a racer's car with the Police mark.
            for chosen, sent in ((7, 9), (14, 14)):
                t.role_racer_ids = [9, 21, 17]
                g.mem.put(stack + 0x100 - 0x54, chosen, 0)
                call = t._role_dialog(None, BASE, "role_select", 7, select)
                call.eax = tr.ROLE_POLICE
                t._role_dialog(None, BASE, "role_select", 7, call)
                self.assertEqual(g.mem.read_words(None, stack + 0x100 - 0x54, 2), (sent, tr.PLAYER_POLICE_SKIN))

    def test_the_car_list_follows_the_class_the_host_sets_next(self):
        """Every class after every other one: the dialog lists, and asks for, a car the host's rule takes."""
        car_list, toggle, transmission, stack = 0x1E15_0000, 0x1E20_0000, 0x1E30_0000, 0x1E40_0100
        vtable, records = 0x1E60_0000, 0x1E70_0000
        clear, add, get, select = 0x1111_0000, 0x1111_0010, 0x1111_0020, 0x1111_0030
        items = car_list + tr.CAR_LIST_ITEMS
        g = Game(0)
        m, shown = g.mem, []

        def fill(cars):
            shown[:] = cars
            m.put(items + 0x10, len(shown))
            for index, car in enumerate(shown):
                m.put(records + index * 0x40 + 0x18, car)

        def native(call):
            routine, args = call.eip, m.read_words(None, call.esp + 4, 3)
            if routine == BASE + tr.TOGGLE_VALUE:
                return self.role
            if routine == BASE + tr.CAR_ITEM_NEW:
                m.put(call.ecx + 0x18, args[1])
            elif routine == clear:
                fill([])
            elif routine == add:
                fill([*shown, *m.read_words(None, args[0] + 0x18, 1)])
            elif routine == get:
                return records + args[0] * 0x40
            else:
                self.assertIn(routine, (select, BASE + tr.GUI_NOTIFY))
            return 0

        def switch(t, dialog, role):
            """The toggle shows another item: the game tells the dialog, the mod changes the list."""
            self.role = role
            m.put(stack + 4, toggle, 0x44)
            context = tr.Wow64Context()
            context.ecx, context.esp, context.eip = dialog, stack, BASE + tr.CHOOSECAR_NOTIFY
            context = t._role_dialog(None, BASE, "role_notify", 7, context)
            while context.eip != BASE + tr.CHOOSECAR_NOTIFY:
                context.eax = native(context)
                context = t._role_dialog(None, BASE, "role_chain_return", 7, context)

        def choose_car(t, dialog, car_class, role):
            """One Choose Car dialog, from the game's own list to the car the host is asked for."""
            stock = [car for car in tr.CAR_ORDER if car in tr.RACERS_BY_CLASS[car_class] and car != 7]
            fill(stock)
            m.put(dialog + tr.DIALOG_TRANSMISSION, transmission)
            m.put(dialog + tr.DIALOG_CAR_LIST, car_list)
            m.put(toggle + tr.GUI_STYLE, 0x206)
            context = tr.Wow64Context()
            context.edi, context.esp, context.ebp, context.eip = dialog, stack, stack + 0x100, BASE + tr.CHOOSECAR_END
            call = t._role_dialog(None, BASE, "role_dialog_end", 7, context)
            call.eax = toggle
            replay = t._role_dialog(None, BASE, "role_dialog_end", 7, call)
            switch(t, dialog, tr.ROLE_RACER)                    # the toggle's first item
            t._role_dialog(None, BASE, "role_dialog_end", 7, replay)
            self.assertEqual(shown, stock)                      # the game's list for this class, as it was
            if role == tr.ROLE_POLICE:
                switch(t, dialog, role)
                self.assertEqual(shown, tr.role_police_cars(stock))
            row = tr.Wow64Context()
            row.esp, row.ebp, row.eip = stack, stack + 0x100, BASE + tr.CHOOSECAR_SELECT
            m.put(stack + 0x100 - 0x54, shown[-1], 0)
            call = t._role_dialog(None, BASE, "role_select", 7, row)
            call.eax = role
            t._role_dialog(None, BASE, "role_select", 7, call)
            return m.read_words(None, stack + 0x100 - 0x54, 1)[0]

        m.put(stack - 0x100, *[0] * 0x80)
        m.put(items, vtable)
        m.put(vtable + 4, clear)
        m.put(vtable + 0x20, add, get, select)
        with PatchedModule(g), tempfile.TemporaryDirectory() as d, \
                mock.patch.object(tr, "virtual_alloc", lambda *a: 0x1E50_0000), \
                mock.patch.object(tr, "read_process", lambda *a: 1):
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda h, b, offset: None
            dialog = 0x1E10_0000
            for before in tr.RACERS_BY_CLASS:
                for after in tr.RACERS_BY_CLASS:
                    for role in (tr.ROLE_POLICE, tr.ROLE_RACER):
                        choose_car(t, dialog, before, tr.ROLE_POLICE)
                        sent = choose_car(t, dialog + 0x1000, after, role)
                        with self.subTest(before=before, after=after, role=role):
                            self.assertIn(sent, tr.RACERS_BY_CLASS[after])
                            self.assertNotEqual(sent, 7)

    def test_a_car_list_at_the_old_toggle_address_is_left_alone(self):
        g = Game(0)
        dialog, control, stack = 0x1E10_0000, 0x1E20_0000, 0x1E40_0100
        g.mem.put(dialog + tr.DIALOG_CAR_LIST, control)
        g.mem.put(stack + 4, control, 0x44)
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True)
            t._arm = lambda h, b, offset: None
            t.role_control = control
            context = tr.Wow64Context()
            context.ecx, context.esp, context.eip = dialog, stack, BASE + tr.CHOOSECAR_NOTIFY
            after = t._role_dialog(None, BASE, "role_notify", 7, context)
        self.assertEqual(after.eip, BASE + tr.CHOOSECAR_NOTIFY)

    def test_a_refused_car_says_why(self):
        g = Game(0)
        request, frame, server, config, option = 0x1E10_0000, 0x1E40_0100, 0x1E50_0000, 0x1E60_0000, 0x1E80_0000
        g.mem.put(STATE + 0x48, config)
        g.mem.put(BASE + tr.GAME_STATE_POINTER, STATE)
        g.mem.put(config + tr.RACE_OPTION_VALUES + 4 * tr.CAR_CLASS_OPTION, option)
        g.mem.put(option, 4)
        g.mem.put(request + 0x40, 9, tr.PLAYER_POLICE_SKIN)
        g.mem.put(frame + 0xC, 1)
        g.mem.put(frame - 0x50, 1)
        g.mem.put(frame - 0x10, server)
        g.mem.put(server + 0xC, 3)
        with PatchedModule(g), tempfile.TemporaryDirectory() as d:
            report = Path(d) / "r.jsonl"
            t = tr.RaceSetupTrace(report, lan_be_the_cop_menu=True)
            armed = []
            t._arm = lambda h, b, offset: armed.append(offset)
            context = tr.Wow64Context()
            context.esi, context.ebp, context.eip = request, frame, BASE + tr.CAR_REFUSED
            t._role_dialog(None, BASE, "role_refused", 7, context)
            t._role_dialog(None, BASE, "role_refused_rearm", 7, context)
            row = json.loads(report.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(armed, [tr.CAR_REFUSED_NEXT, tr.CAR_REFUSED])
        self.assertEqual(row, {"probe": "role_refused", "car": 9, "skin": 16, "car_class": 5, "class": 4,
                               "player_found": True, "lock_taken": True, "phase": 3})

    def test_the_host_accepts_every_police_choice(self):
        # Its rule (VA 0x4F4AB1): a car of the race's class, or any without a class, but never car 7.
        lists = [(39 + c - 2, c, [car for car in cars if car != 7]) for c, cars in tr.RACERS_BY_CLASS.items()]
        self.assertEqual([tr._quota_class(setting) for setting, _, _ in lists], [1, 2, 3, 4, 5])
        for setting, car_class, racers in lists:
            choices = tr.role_police_cars(racers)
            self.assertTrue(choices)
            for car in choices:
                sent = tr.quota_sent_car(car, racers)
                self.assertIn(sent, racers)                                     # the class's own, not 7
                self.assertEqual(tr.quota_police_version(sent, -1, setting), car)   # the picked car in the race
        everything = [car for car in tr.CAR_ORDER if car != 7]
        for car in tr.role_police_cars(everything):
            self.assertEqual(tr.quota_sent_car(car, everything), car)
            self.assertEqual(tr.quota_police_version(car, -1, 43), car)

    def test_police_list_follows_the_racers_class(self):
        self.assertEqual(tr.role_police_cars([5, 6, 20, 15, 0, 13]), [13, 5, 6, 20, 0])   # class 3
        self.assertEqual(tr.role_police_cars([3, 14, 18, 22, 23]), [18, 14])           # class 4
        self.assertEqual(tr.role_police_cars([4, 10, 11, 12]), [8, 16])        # class 1: Diablo, Murcielago
        self.assertEqual(tr.role_police_cars([7, 9, 17, 21]), [7])             # class 5: Crown Victoria
        everything = tr.role_police_cars(list(range(24)))
        self.assertNotIn(7, everything)
        self.assertEqual(set(everything), set(tr.PLAYER_POLICE_CARS))

    def test_hud_message_line_hidden_until_the_race_runs(self):
        self.end_setup()
        config, control, caller = 0x1F10_0000, 0x1F20_0000, 0x0045_1234
        self.game.mem.put(STATE + 0x48, config)
        self.game.mem.put(config + 0x94, 5, tr.BE_THE_COP_RACE_KIND)
        self.game.mem.put(0x1B00_0000 + 8, 3)                               # Setup Phase
        self.game.mem.put(control + tr.GUI_STYLE, 0x200)
        stack = 0x1F30_0100
        self.game.mem.put(stack, caller, control, 0x15)
        context = tr.Wow64Context()
        context.esp, context.eip = stack, BASE + tr.HUD_MESSAGE_EVENT
        skipped = self.t._hud_message_setup(None, BASE, context)
        self.assertEqual((skipped.eip, skipped.esp), (caller, stack + 4))     # handler skipped
        self.assertEqual(self.game.mem.read_words(None, control + tr.GUI_STYLE, 1), (0x202,))
        armed = []
        self.t._arm = lambda h, b, offset: armed.append(offset)
        self.game.mem.put(stack, caller, control, 0x12)                      # another event
        context.esp, context.eip = stack, BASE + tr.HUD_MESSAGE_EVENT
        other = self.t._hud_message_setup(None, BASE, context)
        self.assertEqual(other.eip, BASE + tr.HUD_MESSAGE_EVENT)             # the handler runs
        self.assertEqual(armed, [tr.HUD_MESSAGE_NEXT])                       # never the entry it stands on
        self.game.mem.put(0x1B00_0000 + 8, 5)                               # the race runs
        context.esp, context.eip = stack, BASE + tr.HUD_MESSAGE_EVENT
        running = self.t._hud_message_setup(None, BASE, context)
        self.assertEqual(running.eip, BASE + tr.HUD_MESSAGE_EVENT)           # the game's own handler
        self.assertEqual(self.game.mem.read_words(None, control + tr.GUI_STYLE, 1), (0x200,))

    def test_whole_map_ground_is_loaded_with_the_track(self):
        # Two faces, a 2 x 1 grid: the first cell lists both, the second is empty.
        mesh = (pack("<2I", 2, 0) + bytes(0x80) + pack("<4f", 1, 2, 32, 32) + pack("<2I", 2, 1)
                + pack("<2HI", 2, 0, 0) + bytes(8) + pack("<2H", 0, 1))
        fixed, entry = tr.ground_mesh(mesh, 0x1000)
        self.assertEqual(unpack("<I", fixed[4:8]), (0x1008,))
        self.assertEqual(unpack("<2HI", fixed[0xA0:0xA8]), (2, 0, 0x10B0))
        self.assertEqual(unpack("<7I", entry), (0x1088, 0x1090, 0x1098, 0x1000, 0x10A0, 0, 1))
        with self.assertRaises(ValueError):
            tr.ground_mesh(mesh[:-2], 0x1000)
        name = b"mesh.sim\0"
        start = 16 + 8 + len(name)
        viv = b"BIGF" + pack(">III", start + len(mesh), 1, start) + pack(">II", start, len(mesh)) + name + mesh
        g = Game(0)
        game, paths, level, track, data, page = (0x2100_0000 + i * 0x10000 for i in range(6))
        put_text = lambda address, text: g.mem.write_data(None, address, text.ljust(260, b"\0"))
        g.mem.put(BASE + tr.GAME_STATE_POINTER, game)
        g.mem.put(game + 4, paths)
        g.mem.put(game + 0x28, level)
        put_text(paths + 0x20C, b"Tracks\\")
        put_text(level + 0x8C, b"Parkland")
        g.mem.put(track + 4, 2)
        g.mem.put(track + 0xA8, 3)
        g.mem.put(track + 0xA8 + 0x150, 4)
        g.mem.write_data(None, BASE + tr.GROUND_MISS, tr.GROUND_MISS_CODE)

        def read_process(handle, address, buffer, size, _):
            ctypes.memmove(buffer, bytes(g.mem.bytes[address + i] for i in range(size)), size)
            return 1

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(tr, "read_words", g.mem.read_words), \
                mock.patch.object(tr, "read_process", read_process), \
                mock.patch.object(tr, "_write_data", g.mem.write_data), \
                mock.patch.object(tr, "flush_instruction_cache", lambda *a: 1), \
                mock.patch.object(tr, "virtual_alloc", mock.Mock(side_effect=[data, page])):
            folder = Path(d) / "Tracks" / "Parkland"
            folder.mkdir(parents=True)
            (folder / "comp03.viv").write_bytes(viv)
            t = tr.RaceSetupTrace(Path(d) / "r.jsonl", lan_be_the_cop_menu=True, game_dir=Path(d))
            result = t._load_whole_ground(None, BASE, track)
            self.assertEqual((result["status"], result["compartments"], result["missing"]), ("loaded", 1, [4]))
            self.assertEqual(g.mem.read_words(None, page, 1), (1,))
            self.assertEqual(g.mem.read_words(None, page + 0x10, 7), unpack("<7I", tr.ground_mesh(mesh, data)[1]))
            jump = bytes(g.mem.bytes[BASE + tr.GROUND_MISS + i] for i in range(7))
            self.assertEqual(jump, b"\xe9" + pack("<i", page + 0x800 - (BASE + tr.GROUND_MISS + 5)) + b"\x90\x90")
            put_text(level + 0x8C, b"Nowhere")                    # unknown track: never the old ground
            self.assertEqual(t._load_whole_ground(None, BASE, track)["status"], "no meshes")
            self.assertEqual(g.mem.read_words(None, page, 1), (0,))

    def test_arrested_racer_sees_busted(self):
        self.end_setup()
        armed = []
        self.t._arm = lambda h, b, offset: armed.append(offset)
        self.t.quota_local_racer = 1
        self.t.cop_notice_until = 0.0
        self.t._quota_busted_text(None, BASE, 10, "busted")        # an AI racer
        self.t._quota_busted_text(None, BASE, 1, "racing")         # not taken out
        self.assertEqual((armed, self.t.cop_notice_until), ([], 0.0))
        with mock.patch.object(tr, "monotonic", lambda: 50.0):
            self.t._quota_busted_text(None, BASE, 1, "busted")
        self.assertEqual((armed, self.t.cop_notice_until), ([tr.COP_BUSTED_HUD], 50.0 + tr.QUOTA_BUSTED_SECONDS))
        self.t.cop_notice_until = 0.0

    def test_support_is_shared_by_drivers_and_ai_cops(self):
        self.end_setup()
        self.t.quota_local_police = 0
        config, record = 0x1D10_0000, 0x1D20_0000
        self.game.mem.put(STATE + 0x48, config)
        for kind in tr.SUPPORT_TYPES:
            self.game.mem.put(config + tr.RACE_SUPPORT_COUNTS + 4 * kind, 10)
        self.game.mem.put(record + tr.SUPPORT_USED, *([0] * 10))
        self.game.mem.put(record + tr.SUPPORT_USED + 4 * 3, 2)    # two backups
        self.game.mem.put(record + tr.SUPPORT_USED + 4 * 7, 1)    # one helicopter
        with mock.patch.object(self.t, "_race_record", lambda *a: (RACE, record)):
            used = self.t._quota_support_used(None, BASE)
            self.assertEqual(used, (2, 1, 0))
            allowed = lambda: tuple(self.game.mem.read_words(None, config + tr.RACE_SUPPORT_COUNTS + 4 * kind, 1)[0]
                                    for kind in tr.SUPPORT_TYPES)
            self.t.sync = None
            self.assertEqual(self.t._quota_share_support(None, BASE, used), (8, 9, 10))
            self.assertEqual(allowed(), (10, 10, 10))
            self.t.quota_ai_used = {(2, "backup"): 2, (3, "backup"): 1, (2, "roadblock"): 1}
            self.t.sync = mock.Mock(calls=lambda: (4, 1, 9))
            self.assertEqual(self.t._quota_share_support(None, BASE, used), (1, 8, 0))
            self.assertEqual(allowed(), (3, 9, 0))         # the icons show it less his own calls: 1, 8, 0
            self.assertEqual(self.t.sync.own_calls, (5, 1, 1))
            self.t.quota_local_police = None               # a racer's PC with an AI cop
            self.assertIsNone(self.t._quota_support_used(None, BASE))
            self.assertEqual(self.t._quota_share_support(None, BASE, None), (3, 9, 0))

    def test_stars_count_support_called_in_the_pursuit(self):
        full = (0, 0, 0)                               # backup, helicopter, roadblock or spikes
        self.assertEqual(tr.quota_stars(full, full), 0)
        self.assertEqual(tr.quota_stars(full, (1, 0, 0)), 1)
        self.assertEqual(tr.quota_stars(full, (2, 0, 0)), 1)     # the same kind again adds nothing
        self.assertEqual(tr.quota_stars(full, (1, 1, 0)), 3)
        self.assertEqual(tr.quota_stars(full, (0, 0, 1)), 2)
        self.assertEqual(tr.quota_stars(full, (1, 1, 1)), 5)
        self.assertEqual(tr.quota_stars(None, full), 0)

    def test_cop_units_code_is_installed_only_on_the_known_game(self):
        code, jumps = tr.cop_units_code(0x2000_0100, BASE, 0x2000_0000)
        self.assertEqual({rva: len(patch) for rva, patch in jumps.items()},
                         {rva: len(original) for rva, original in tr.COP_UNITS_CODE.items()})
        self.assertLess(len(code), 0xF00)
        read = lambda h, a, b, n, _: ctypes.memmove(b, bytes(self.game.mem.bytes[a + i] for i in range(n)), n) or 1
        with mock.patch.object(tr, "read_process", read), \
                mock.patch.object(tr, "flush_instruction_cache", lambda *a: 1), \
                mock.patch.object(tr, "virtual_alloc", lambda *a: 0x2000_0000):
            for rva, original in tr.COP_UNITS_CODE.items():
                self.game.mem.write_data(None, BASE + rva, original)
            self.game.mem.write_data(None, BASE + tr.COP_VOICE, bytes(25))
            self.assertEqual(self.t._set_cop_units(None, BASE, (5, 2, 3, 4, 1, 0)), "code differs")
            self.game.mem.write_data(None, BASE + tr.COP_VOICE, tr.COP_VOICE_CODE)
            self.assertEqual(self.t._set_cop_units(None, BASE, (5, 2, 3, 4, 1, 0)), "set")
        self.assertEqual(self.game.mem.read_words(None, 0x2000_0000, 5), (5, 2, 3, 4, 1))

    def test_an_arrested_racer_is_not_chased_again(self):
        """The game's siren key takes the closest car ahead, arrested or not: the patched code gets the list."""
        page = 0x2000_0000
        self.game.mem.put(page, *([0] * (tr.COP_UNITS_DATA // 4)))
        self.t.cop_units_page, self.t.cop_units = page, {"patrol_cars": 5}
        self.t.quota_speeder_slots, self.t.quota_busted, self.t.quota_finished = frozenset({8, 9, 10}), {8}, {10}
        closed = lambda: [word for word in self.game.mem.read_words(None, page + tr.CLOSED_CASES,
                                                                    tr.CLOSED_CASES_MOST) if word]
        with mock.patch.object(tr.RaceSetupTrace, "_controller_of", lambda s, h, w, slot: (0x1000 + slot, None)):
            self.t._quota_closed_cases(None, WORLD)
            self.assertEqual(closed(), [0x1008, 0x100A])
            self.t.quota_busted = {8, 9}
            self.t._quota_closed_cases(None, WORLD)
            self.assertEqual(closed(), [0x1008, 0x1009, 0x100A])
            self.t.quota_busted, self.t.quota_finished = set(), set()
            self.t._quota_closed_cases(None, WORLD)
            self.assertEqual(closed(), [])

    def test_sirens_and_map_cars_of_the_other_pc(self):
        self.t.quota_all_police = self.t.quota_police_slots = frozenset({0, 1})
        self.t.quota_local_police = 0
        page = 0x2000_0000
        self.game.mem.put(page, *([0] * 16))
        self.t.radar_page, self.t.siren_page = page, 0x2000_1000
        siren = lambda slot: self.game.mem.bytes[ACTORS[slot] + tr.COP_SIREN_FLAG]
        for slot in (0, 1):
            self.game.mem.put(ACTORS[slot] + tr.COP_SIREN_FLAG, 0)
        self.game.mem.write_data(None, ACTORS[0] + tr.COP_SIREN_FLAG, b"\1")
        self.t.sync = mock.Mock(sirens=lambda now: 1 << 1)
        self.t._quota_sirens(None, BASE, WORLD, 1.0)
        self.assertEqual((self.t.sync.own_sirens, siren(0), siren(1)), (1, 1, 1))
        self.assertEqual(self.game.mem.read_words(None, page, 3), (1, 1, ACTORS[1]))
        self.t.sync = mock.Mock(sirens=lambda now: 0)
        self.t._quota_sirens(None, BASE, WORLD, 2.0)
        self.assertEqual((siren(0), siren(1)), (1, 0))             # only the other PC's car changes
        self.t._list_radar(None, (), False)
        self.assertEqual(self.game.mem.read_words(None, page, 2), (0, 0))
        self.t.sync = None

    def test_each_police_driver_starts_somewhere_else(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-100, 200)]
        self.t.quota_grid_config, world = 0x1E60_0000, 0x1E70_0000
        put = self.game.mem.put
        for slot in range(24):
            put(self.t.quota_grid_config + 0xF8 + slot * 0x54, *([0] * 6))
        for slot, grid in ((0, 8), (1, 9), (4, 0)):
            put(self.t.quota_grid_config + 0xF8 + slot * 0x54, 1, 0, 0, 0, 0, grid)
        self.game.mem.put_floats(world + tr.GRID_POSITION_OFFSET, 0.0, 12.0, 0.0)
        self.game.mem.put_floats(world + tr.GRID_MATRIX_OFFSET, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.t.quota_police_slots, self.t.quota_speeder_slots = frozenset({0, 1}), frozenset({4})
        self.t.quota_ai_police = frozenset({2, 3})
        x_of = lambda starts, grid: unpack("<3f", starts[grid][0])
        with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes):
            starts = self.t._quota_police_starts(None, BASE, world)
            self.assertAlmostEqual(x_of(starts, 8)[0], 300.0, places=1)
            self.assertAlmostEqual(x_of(starts, 9)[0], 800.0, places=1)
            self.assertAlmostEqual(x_of(starts, 9)[1], 12.0 + tr.QUOTA_POLICE_DROP, places=3)    # no ground data
            self.assertEqual([round(self.t.quota_patrol_targets[s][0]) for s in (2, 3)], [350, 850])
            # The road climbs 1 in 10; another one passes 60 m above it.
            self.t.ground_parts = [(1, "road"), (2, "bridge")]
            heights = lambda data, x, z: [12.0 + x / 10 + (60.0 if data == "bridge" else 0.0)]
            with mock.patch.object(tr, "ground_heights", heights):
                starts = self.t._quota_police_starts(None, BASE, world)
        self.assertAlmostEqual(x_of(starts, 9)[1], 92.0 + tr.QUOTA_CATCH_UP_CLEARANCE, places=1)

    def test_ai_cops_wait_ahead_when_nobody_drives_police(self):
        nodes = [(10.0 * i, 0.0, 0.0) for i in range(-100, 200)]
        self.t.quota_grid_config, world = 0x1E60_0000, 0x1E70_0000
        put = self.game.mem.put
        for slot in range(24):
            put(self.t.quota_grid_config + 0xF8 + slot * 0x54, *([0] * 6))
        put(self.t.quota_grid_config + 0xF8 + 4 * 0x54, 1, 0, 0, 0, 0, 0)
        self.game.mem.put_floats(world + tr.GRID_POSITION_OFFSET, 0.0, 12.0, 0.0)
        self.game.mem.put_floats(world + tr.GRID_MATRIX_OFFSET, 1, 0, 0, 0, 1, 0, 0, 0, 1)
        self.t.quota_police_slots, self.t.quota_speeder_slots = frozenset(), frozenset({4})
        self.t.quota_ai_police = frozenset({1, 2})
        self.t.ground_parts = [(1, "road")]
        patrol = 0x1C10_0000
        put(patrol, BASE + tr.POLICE_CAR_VTABLE)
        placed = []
        with mock.patch.object(type(self.t), "_spline_nodes", lambda s, h, b: nodes), \
                mock.patch.object(tr, "ground_heights", lambda data, x, z: [12.0 + x / 10]), \
                mock.patch.object(type(self.t), "_police_spawn_points", lambda *a: [(420.0, 54.0, 0.0)]), \
                mock.patch.object(type(self.t), "_owns_unit", lambda *a: True), \
                mock.patch.object(type(self.t), "_controller_of", lambda *a: (patrol, (16.0, 12.0, 0.0))):
            self.assertEqual(self.t._quota_police_starts(None, BASE, world), {})       # no driver to move
            self.assertEqual([round(self.t.quota_patrol_targets[s][0]) for s in (1, 2)], [350, 375])
            self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))            # not from the grid
            for _ in range(2):
                placed.append(self.t._quota_patrol_place_action(None, BASE, WORLD)[3][:3])
        # The first at the next spawn point of the track, the other on the road, not dropped from the air.
        self.assertEqual(placed[0], (420.0, 54.0 + tr.QUOTA_PATROL_CLEARANCE, 0.0))
        self.assertEqual(round(placed[1][0]), 375)
        self.assertAlmostEqual(placed[1][1], 42.0 + tr.QUOTA_CATCH_UP_CLEARANCE + tr.QUOTA_PATROL_CLEARANCE, places=1)

    def test_ai_cop_rests_after_an_arrest(self):
        self.t.quota_ai_police = frozenset({2})
        self.t.sync = None
        cop = 0x1D00_0000
        self.game.mem.put(cop, 0x1D02_0000)
        self.game.mem.put(0x1D02_0000 + 0xE4, BASE + tr.AI_REQUEST_PURSUIT)
        now = [100.0]
        with mock.patch.object(tr, "monotonic", lambda: now[0]), \
                mock.patch.object(type(self.t), "_free_racers", lambda *a: ([(10, 0x1D01_0000, (0, 0, 0))], 0)), \
                mock.patch.object(type(self.t), "_pursuit_of", lambda *a: 0), \
                mock.patch.object(type(self.t), "_controller_of", lambda *a: (cop, (1.0, 0, 0))):
            self.t.quota_rest = {2: 110.0}
            self.assertIsNone(self.t._quota_hunt_action(None, BASE, WORLD))
            now[0] = 110.5
            self.assertIsNotNone(self.t._quota_hunt_action(None, BASE, WORLD))

    def test_map_is_kept_around_the_car(self):
        track, count = 0x2200_0000, 24
        self.t.ground_track, self.t.ground_parts = track, [(index, index) for index in range(count)]
        self.game.mem.put(track + 4, count)
        self.game.mem.put(track + 8, 1)
        self.game.place(0, (0.0, 1.0, 0.0), (0.0, 0.0, 0.0))
        slot, road = [None], [2]
        loaded = lambda sector: self.game.mem.put(track + tr.TRACK_SECTOR, sector)
        move = lambda sector: (tr.TRACK_MOVE_PLAYER, track, (0, sector), None, None)
        with mock.patch.object(tr, "ground_heights", lambda data, x, z: [0.5] if data in road else []), \
                mock.patch.object(type(self.t), "_local_lan_slot", lambda *a: slot[0]):
            look = lambda now: self.t._quota_map_action(None, STATE, WORLD, now)
            loaded(0)
            self.assertIsNone(look(10.0))                       # not in the race yet: asked again
            slot[0] = 0
            self.assertEqual(look(10.1), move(2))
            self.assertEqual(self.game.mem.bytes[track + 8], 0)
            loaded(2)
            self.assertIsNone(look(14.0))
            # 25 December: right at the first look, the start line's again a moment later, and never seen.
            self.t.quota_map_since, self.t.quota_map_at, self.t.quota_map_loads = None, 0.0, 0
            self.assertIsNone(look(20.0))
            loaded(1)
            self.assertIsNone(look(20.6))                       # the game may be moving it itself
            self.assertIsNone(look(20.7))
            self.assertEqual(look(21.2), move(2))
            loaded(1)                                           # the neighbours are drawn too
            self.assertIsNone(look(40.0))
            self.assertIsNone(look(41.0))
            loaded(23)
            self.assertIsNone(look(42.0))
            self.assertEqual(look(43.0), move(2))
            road[:] = [0]                                       # over the end of the lap
            self.assertIsNone(look(50.0))
            self.assertIsNone(look(51.0))
            road[:] = [5, 22]                                   # a seam: the road is in both
            self.assertIsNone(look(52.0))
            self.assertIsNone(look(53.0))
            road[:] = [5]
            self.t.quota_busted = {0}                           # the camera is on somebody else's car
            self.assertIsNone(look(54.0))
            self.assertIsNone(look(55.0))
        self.assertEqual(self.t.report.read_text().count("lan_quota_map_load"), 3)

    def test_ai_racers_have_the_same_paint_on_every_pc(self):
        tables = []
        for page in (0x2000_0000, 0x2001_0000):
            self.game.mem.put(page, *([0] * 20))
            self.t.racer_paint_page = page
            self.t.racer_spikes_page = self.t.roadblock_call_page = 0x2002_0000
            self.t._racer_rules(None, BASE, (0, 5))
            tables.append(self.game.mem.read_words(None, page, 17))
        self.assertEqual(tables[0], tables[1])
        self.assertEqual(tables[0][0], 1)
        self.assertGreater(len(set(tables[0][1:])), 12)
        self.t._racer_rules(None, BASE, None)
        self.assertEqual(self.game.mem.read_words(None, 0x2001_0000, 1) + self.game.mem.read_words(None, 0x2002_0000, 1), (0, 0))

    def test_no_arrest_scene_without_a_sync(self):
        patches = []
        self.t.sync = None
        self.t.racer_spikes_page = self.t.racer_paint_page = self.t.roadblock_call_page = None
        with mock.patch.object(type(self.t), "_patch", lambda s, h, b, patch, on: patches.append((patch, on))):
            self.t._racer_rules(None, BASE, (0, 5))
            self.t._racer_rules(None, BASE, None)
        # Nor the 5 seconds of "busted" that put a lone player back in the race.
        rules = (tr.ARREST_SCENE, tr.ALONE_BUSTED_ON, tr.ALONE_BUSTED_OFF)
        self.assertEqual(patches, [(rule, on) for on in (True, False) for rule in rules])

    def test_an_arrest_without_a_cop_names_one(self):
        stack = 0x2003_0000
        self.t.quota_race, self.t.quota_all_police = True, frozenset({1, 2, 3, 4})
        self.t.quota_local_police, self.t.quota_police_slots = None, frozenset()
        for sync, cop in ((None, 1), (mock.Mock(), 2)):
            self.t.sync, self.t.paired_pursuit, self.t.local_patrol_slots = sync, bool(sync), {2, 4}   # with two PCs one of this PC's
            self.game.mem.put(stack, 0xFFFFFFFF, 0, 0)
            args = self.t._bust_with_a_cop(None, stack, (0xFFFFFFFF, 0, 0))
            self.assertEqual((args, self.game.mem.read_words(None, stack, 1)), ((cop, 0, 0), (cop,)))
        self.assertEqual(self.t._bust_with_a_cop(None, stack, (3, 0, 0)), (3, 0, 0))
        self.t.sync, self.t.paired_pursuit = None, False

    def test_two_pcs_each_run_their_own_ai_cop(self):
        self.t.quota_ai_police = frozenset({2, 3})
        self.t.quota_police_slots = frozenset({0, 1})
        self.t.quota_local_police = 1                       # the host sits in the second lobby slot
        self.t.paired_pursuit = True
        self.t.local_patrol_slots = {2, 4, 6, 8}
        self.assertEqual([self.t._owns_unit(slot) for slot in (2, 3, 4, 5)], [True, False, True, False])
        self.t.quota_patrol_targets = {2: (0,) * 12, 3: (0,) * 12}
        self.t.quota_patrols_placed = {2}                   # the other PC places its own patrol
        asked, cop, racer = [], 0x1D00_0000, 0x1D01_0000
        self.game.mem.put(cop, 0x1D02_0000)
        self.game.mem.put(0x1D02_0000 + 0xE4, BASE + tr.AI_REQUEST_PURSUIT)
        with mock.patch.object(type(self.t), "_free_racers", lambda *a: ([(10, racer, (0, 0, 0))], 0)), \
                mock.patch.object(type(self.t), "_pursuit_of", lambda *a: 0), \
                mock.patch.object(type(self.t), "_controller_of",
                                  lambda s, h, w, slot: asked.append(slot) or (cop, (1.0, 0, 0))):
            action = self.t._quota_hunt_action(None, BASE, WORLD)
        self.assertEqual((asked, action[0], action[1]), ([2], tr.AI_REQUEST_PURSUIT, cop))
        # A racer the other driver is chasing over there is not repaired here.
        places = {0: (100.0, 0, 0), 1: (900.0, 0, 0), 2: (900.0, 0, 0), 3: (900.0, 0, 0)}
        with mock.patch.object(type(self.t), "_controller_of", lambda s, h, w, slot: (1, places[slot])):
            self.assertTrue(self.t._cop_elsewhere_near(None, WORLD, (0, 0, 0)))
            places[0] = (900.0, 0, 0)
            places[1] = (0.0, 0, 0)                         # the local driver's pursuits are known here
            self.assertFalse(self.t._cop_elsewhere_near(None, WORLD, (0, 0, 0)))

    def test_ai_cop_calls_its_own_support(self):
        self.end_setup()
        controller, entry, game, speech = 0x1D00_0000, 0x1D10_0000, 0x1D20_0000, 0x1D30_0000
        manager, cars, helis = BASE + tr.POLICE_MANAGER_OBJECT, [0x1D40_0000 + i * 0x1000 for i in range(2)], \
            [0x1D50_0000, 0x1D51_0000]
        put = self.game.mem.put
        put(entry, *([0] * (tr.SUSPECT_ENTRY // 4)))
        put(entry + 0x1C, controller)
        put(entry + 0x28, 1)
        put(entry + 0x2C, 0x1234)
        put(entry + tr.SUSPECT_STATE, 2)
        put(entry + 0x60, 0xFFFFFFFF)
        put(controller + tr.COP_PATROL_INDEX, 0)
        put(manager + 0x50, 2 << 16 | 5)
        put(manager + 0x20, *cars)
        for car in cars:
            put(car + 0x23C, 0)
        put(manager + 0x88, 0x1D60_0000, 0x1D61_0000)
        for strip in (0x1D60_0000, 0x1D61_0000):
            put(strip + 0xE8, 0)
        put(BASE + tr.HELICOPTER_POOL, *helis, 2)
        for heli in helis:
            put(heli + 0x15C, 0)
        put(BASE + tr.GAME_STATE_POINTER, game)
        put(game + 0x54, speech)
        self.t.sync = None
        self.t.quota_ai_police = frozenset({1})
        self.t.cop_units = {"patrol_cars": 5, "backup": (2, 3, 4), "drivers": 1}
        now = [100.0]
        with mock.patch.object(tr, "monotonic", lambda: now[0]), \
                mock.patch.object(type(self.t), "_controller_of", lambda *a: (controller, (0, 0, 0))), \
                mock.patch.object(type(self.t), "_pursuit_of", lambda *a: entry):
            call = lambda: self.t._quota_ai_call_action(None, BASE, WORLD)
            self.assertIsNone(call())
            now[0] = 109.0
            self.t.quota_support_left = (0, 5, 5)      # the shared backups are used up
            self.assertIsNone(call())
            self.t.quota_support_left = (1, 5, 5)
            routine, this, args, _, done = call()
            self.assertEqual((routine, this, args, done[3]), (tr.PURSUIT_ADD_BACKUP, entry, (), ("backup", controller)))
            routine, this, words, _, _ = self.t._quota_ai_called(None, BASE, 1, entry, "backup", controller)
            self.assertEqual((routine, this, words[1]), (tr.SPEECH_EVENT, speech, 1))   # not the driver's 0
            now[0] = 119.0
            put(cars[0] + 0x23C, 3)                    # the driver's roadblock is out: wait
            self.assertIsNone(call())
            put(cars[0] + 0x23C, 0)
            now[0] = 122.0
            routine, this, args, _, _ = call()
            self.assertEqual((routine, this, args), (tr.PURSUIT_ROADBLOCK, manager, (entry,)))
            self.assertEqual(self.game.mem.read_words(None, entry + 0x10, 1), (2,))     # two cars and a strip
            self.t._quota_ai_called(None, BASE, 1, entry, "roadblock", controller)
            now[0] = 131.0
            put(BASE + tr.HELICOPTER_POOL, helis[0], 0, 1)    # one on the track, and somebody has it
            put(helis[0] + 0x15C, 1)
            self.assertIsNone(call())
            put(helis[0] + 0x15C, 0)
            now[0] = 134.0
            self.assertEqual(call()[2][:2], (tr.QUOTA_CALL_SPEECH["helicopter"], 1))
            self.assertEqual(self.game.mem.bytes[entry + 0x14], 1)
            now[0] = 200.0
            self.assertIsNone(call())                  # each once per pursuit
            # It expires for whoever holds it, so another cop can call it.
            put(entry + 0x30, helis[0])
            with mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)):
                expire = lambda: self.t._quota_helicopter_action(None, BASE)
                self.assertIsNone(expire())
                now[0] += tr.QUOTA_HELICOPTER_SECONDS - 1
                self.assertIsNone(expire())
                now[0] += 1
                self.assertEqual(expire()[:3], (tr.PURSUIT_HELICOPTER_LEAVE, entry, ()))
                put(entry + 0x30, 0)
                self.assertIsNone(expire())
                self.assertEqual(self.t.quota_helicopter_held, {})
        self.assertIn("lan_quota_backup_place", self.t.report.read_text())

    def test_one_roadblock_goes_after_a_minute(self):
        self.end_setup()
        put, table, entry, pending = self.game.mem.put, 0x1E90_0000, 0x1E91_0000, 0x1E92_0000
        put(BASE + tr.POLICE_MANAGER + 0x80, 3, table)
        put(table + 0x40 + 0x20, 2, 0, 0, 0x1D60_0000)
        put(entry, *([0] * (tr.SUSPECT_ENTRY // 4)))
        put(entry + tr.SUSPECT_STATE, 2)
        put(entry + 0x40, 7)
        put(entry + 0x60, 1)
        self.t.quota_roadblock_slots = frozenset({8, 9})
        self.t.quota_speeder_slots = frozenset({1})
        places, now = {8: (0.0, 0, 0), 9: (5.0, 0, 0), 1: (900.0, 0, 0)}, [100.0]
        with mock.patch.object(tr, "monotonic", lambda: now[0]), \
                mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)), \
                mock.patch.object(type(self.t), "_pursuer_voice", lambda *a: 0), \
                mock.patch.object(type(self.t), "_controller_of", lambda s, h, w, slot: (pending, places.get(slot))):
            leave = lambda: self.t._quota_roadblock_action(None, BASE, WORLD)
            self.assertIsNone(leave())
            now[0] += tr.QUOTA_ROADBLOCK_SECONDS - 1
            self.assertIsNone(leave())
            now[0] += 1
            places[1] = (100.0, 0, 0)                  # not under the nose of a racer that is about to reach it
            self.assertIsNone(leave())
            now[0] = 100.0 + tr.QUOTA_ROADBLOCK_MOST
            self.assertEqual(leave()[:3], (tr.ROADBLOCK_REMOVE, table + 0x40, ()))
            places[1] = (900.0, 0, 0)
            now[0] = 100.0 + tr.QUOTA_ROADBLOCK_SECONDS
            self.assertEqual(leave()[4], ("quota_roadblock_leave", 0, entry, None))
            put(entry + 0x60, 0xFFFFFFFF)
            self.assertIsNone(leave())
            self.assertEqual(self.t.quota_roadblock_held, {})
            self.t.quota_local_police = 0              # the driver's call is built a moment later
            put(pending + tr.ROADBLOCK_PENDING, 1234)
            self.assertTrue(self.t._driver_calls_roadblock(None, WORLD))
            put(pending + tr.ROADBLOCK_PENDING, 0)
            self.assertFalse(self.t._driver_calls_roadblock(None, WORLD))
        report = self.t.report.read_text()
        self.assertIn('"status": "taken", "cars": 2, "strip": true', report)
        self.assertIn('"status": "left"', report)

    def test_the_roadblock_cars_go_to_the_pc_that_calls(self):
        put, units = self.game.mem.put, {8: 0x1E93_0000, 9: 0x1E94_0000}
        for unit in units.values():
            put(unit + 0x23C, 0)
        cars, pose = frozenset({8, 9}), (0.0,) * 12
        there = [(3, tr.POLICE, 1, pose), (8, tr.ROADBLOCK_POLICE, 1, pose), (9, tr.ROADBLOCK_POLICE, 1, pose)]
        for hosting in (True, False):
            self.t.quota_race, self.t.quota_roadblock_slots = True, cars
            self.t.local_patrol_slots, self.t.remote_patrols = {2, 4} | (cars if hosting else set()), {}
            buffer = lvs.PoseBuffer()
            self.t.sync = mock.Mock(hosting=hosting, guest_pursuit_buffer=buffer, pose_buffer=buffer)
            share = lambda now: self.t._share_roadblock(None, units, now) or cars <= self.t.local_patrol_slots
            self.assertTrue(share(1.0))                         # nobody has one: both may call
            buffer.push(2.0, 2.0, there, 1)
            self.assertFalse(share(2.1))                        # the other PC's stands on the road
            self.assertEqual(self.t.local_patrol_slots, {2, 4})
            self.t.remote_patrols = {8: units[8]}
            self.assertFalse(share(9.0))                        # connection lost, its copy still stands here
            self.t.remote_patrols = {}
            self.assertTrue(share(9.0))
            put(units[8] + 0x23C, 3)                            # called here
            self.assertTrue(share(9.1))
            self.assertFalse(self.t.quota_roadblock_yield)
            buffer.push(9.2, 9.2, there, 1)                     # and there in the same moment: the host's stays
            self.assertEqual(share(9.2), hosting)
            self.assertEqual(self.t.quota_roadblock_yield, not hosting)
            if not hosting:
                with mock.patch.object(type(self.t), "_controller_of", lambda s, h, w, slot: (units[slot], None)), \
                        mock.patch.object(type(self.t), "_suspect_entries", lambda *a: ()):
                    self.assertIsNone(self.t._quota_roadblock_action(None, BASE, WORLD))
                self.assertEqual(self.game.mem.read_words(None, units[8] + 0x23C, 1), (0,))
                share(9.3)
                self.assertFalse(self.t.quota_roadblock_yield)
            put(units[8] + 0x23C, 0)

    def test_turn_matrix_follows_the_road(self):
        # Car axes as rows, forward along +x; the road turns to +z.
        m = (1.0, 0.0, 0.0,  0.0, 1.0, 0.0,  0.0, 0.0, 1.0)
        turned = tr.turn_matrix(m, 0.0, 1.0, (1.0, 0.0))
        self.assertEqual(tuple(round(v, 6) + 0.0 for v in turned[0:3]), (0.0, 0.0, 1.0))
        # A yaw-only matrix stored by columns: the forward column is turned, not the row.
        c, s_ = 0.6, 0.8                       # forward column (0.6, 0, 0.8)
        m = (c, 0.0, -s_,  0.0, 1.0, 0.0,  s_, 0.0, c)
        turned = tr.turn_matrix(m, 0.0, 1.0, (c, s_))
        forward = (turned[0], turned[3], turned[6])
        self.assertAlmostEqual(forward[0], -s_)
        self.assertAlmostEqual(forward[2], c)

    def test_cuffometer_follows_the_chased_racer(self):
        self.end_setup()
        self.t.quota_local_police = 0
        police, bases, pursuit, target = 0x1E00_0000, 0x1E10_0000, 0x1E20_0000, 0x1E30_0000
        self.game.mem.put(ACTORS[0] + tr.ACTOR_CONTROLLER, police)
        self.game.mem.put(police + 4, bases)
        self.game.mem.put(bases + 0x10, 0x200)
        self.game.mem.put(police + 0x200 + 0xC, pursuit)
        self.game.mem.put(pursuit + 0x2C, target)
        self.game.mem.put(target + 0x170, ACTORS[1])
        self.assertEqual(self.t._quota_chased_actor(None, WORLD), ACTORS[1])
        self.t.quota_busted.add(1)                 # an arrested racer has no meter to show
        self.assertEqual(self.t._quota_chased_actor(None, WORLD), 0)
        self.t.quota_busted.clear()
        self.game.mem.put(pursuit + 0x2C, 0)       # no pursuit
        self.assertEqual(self.t._quota_chased_actor(None, WORLD), 0)

    def bar_page(self):
        page = 0x2000_0000
        self.game.mem.put(page, *([0] * 16))
        self.t.cuffo_page = page
        return lambda: self.game.mem.read_words(None, page, 3) + self.game.mem.read_words(None, page + 0x20, 2)

    def test_chased_human_racer_sees_the_bar(self):
        self.end_setup()
        shown = self.bar_page()
        self.t.quota_speeder_humans = frozenset({1})
        self.t.quota_local_police = None
        others = {}
        self.t.sync = mock.Mock(chases=lambda now: others)
        with mock.patch.object(type(self.t), "_local_lan_slot", lambda *a: 1), \
                mock.patch.object(type(self.t), "_suspect_entries", lambda *a: ()):
            tick = lambda now: self.t._quota_bar(None, BASE, STATE, WORLD, 0, 0, now)
            self.t.quota_damage = {0: 35.4}
            tick(1.0)
            self.assertEqual(shown()[0], 0)                        # nobody chases him
            self.assertEqual(self.t.sync.own_chases, {1: (lvs.NOT_CHASED, 35)})
            others[1] = (3, 0)                                     # the other PC's driver does
            tick(2.0)
            self.assertEqual(shown(), (ACTORS[1], 3, 1, 100, 35))
            others.clear()
            tick(3.0)
            self.assertEqual(shown()[0], 0)
            others[1] = (5, 0)
            self.t.quota_damage = {0: 120.0}                       # busted
            tick(4.0)
            self.assertEqual(shown()[0], 0)
        self.t.sync = None

    def test_police_driver_sees_the_damage_of_a_human_racer(self):
        self.end_setup()
        shown = self.bar_page()
        self.t.quota_speeder_humans = frozenset({1})
        entry, suspect, driver = 0x1E40_0000, 0x1E41_0000, 0x1E42_0000
        put = self.game.mem.put
        put(entry, *([0] * (tr.SUSPECT_ENTRY // 4)))
        put(entry + 0x1C, driver)
        put(entry + 0x28, 1)
        put(entry + 0x2C, suspect)
        put(entry + tr.SUSPECT_STATE, 2)
        put(suspect + 0x170, ACTORS[1])
        self.t.quota_cuffo_actor, self.t.quota_stars = ACTORS[1], 2
        self.t.sync = mock.Mock(chases=lambda now: {1: (lvs.NOT_CHASED, 60)})
        with mock.patch.object(type(self.t), "_local_lan_slot", lambda *a: 0), \
                mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)):
            self.t._quota_bar(None, BASE, STATE, WORLD, ACTORS[1], 2, 1.0)
            self.assertEqual(self.t.sync.own_chases, {1: (2, 0)})
            self.assertEqual(shown(), (ACTORS[1], 2, 1, 100, 60))
            self.t.other_units = (driver, 0, 0, 0, 0, 0)           # led by the other PC: that one tells it
            self.assertEqual(self.t._quota_own_chases(None, BASE), {})
            self.t.other_units = None
            self.t.quota_ai_calls = {2: {"chase": (entry, suspect, 1), "done": {"helicopter", "backup"}}}
            self.assertEqual(self.t._quota_own_chases(None, BASE), {1: 3})     # an AI cop's own calls
            self.t._quota_bar(None, BASE, STATE, WORLD, 0x1234_0000, 1, 1.05)  # a computer racer: his own meter
            self.assertEqual(shown()[:3], (0x1234_0000, 1, 0))
        self.t.sync = None

    def test_helicopter_is_found_and_sent_until_it_is_gone(self):
        heli, body, visual = 0x1E50_0000, 0x1E51_0000, 0x1E52_0000
        put = self.game.mem.put
        put(BASE + tr.HELICOPTER_POOL, heli, 0, 1)
        put(heli, BASE + 0x262918)                                 # what the constructor leaves there
        put(heli + 0xD4, 0)
        put(heli + 0x144, body)
        put(heli + 0x15C, 0)
        put(heli + 0x170, visual)
        put(visual + 0x50, body)
        sent = lambda: [row for row in self.t._capture_hazards(None, BASE, 0, 0)]
        with mock.patch.object(type(self.t), "_spike_pool", lambda *a: ()), \
                mock.patch.object(type(self.t), "_projectile_pool", lambda *a: ()):
            self.assertEqual([slot for slot, _ in self.t._helicopter_pool(None, BASE)], [26])
            self.assertEqual(sent(), [])
            put(heli + 0x15C, 0x0101)
            put(heli + 0xD4, 1)
            self.assertEqual(sent(), [(26, (lvs.HELICOPTER_OBJECT, 0), body)])
            put(heli + 0x15C, 0x0001)                              # flying off
            self.assertEqual(len(sent()), 1)
            self.t.remote_helicopters = {26: heli}                 # the other PC's: not sent back
            self.assertEqual(sent(), [])
            routine, this, args = self.t._release_hazard(None, 26, {}, {26: (heli, body, visual, 1)}, set(), 0, 0)[:3]
            self.assertEqual((routine, this, args), (tr.HELICOPTER_ENABLE, heli, (0,)))
            self.t.remote_helicopters = {}

    def test_breakpoints_of_every_frame_are_stepped_over(self):
        client, tick = 0x1E60_0000, BASE + tr.LAN_CLIENT_TICK
        self.t.armed = {tick: (b"\x0f", "lan_observer_tick")}
        written = []
        with mock.patch.object(tr, "_write_byte", lambda h, a, v: written.append((a, v))):
            for state, eax in ((5, 5), (0xFFFE, 0xFFFFFFFE)):
                self.game.mem.put(client + 0x17C, 0x1234 << 16 | state)
                context = tr.Wow64Context()
                context.ebx, context.eip = client, tick
                self.t._step_over(None, BASE, tick, context)
                self.assertEqual((context.eax, context.eip), (eax, BASE + tr.LAN_CLIENT_TICK_NEXT))
            self.assertEqual(written, [])                          # it stays
            context.eip = BASE + 0x1000                            # a call of the mod's own goes first
            self.t._step_over(None, BASE, tick, context)
            self.assertEqual(context.eip, BASE + 0x1000)
            (call, after), = tr.VEHICLE_RENDER_CALLS.items()
            self.t.armed[BASE + call] = (b"\x84", "replica_vehicle_render")
            for ebx, zero_sign_parity in ((0xFF00, 0x44), (1, 0), (0x83, 0x80), (3, 0x04)):
                context.ebx, context.eip, context.eflags = ebx, BASE + call, 0x202 | 0x8D5
                self.t._step_over(None, BASE, BASE + call, context)
                self.assertEqual((context.eip, context.eflags), (BASE + after, 0x202 | zero_sign_parity))
            self.assertEqual(written, [(BASE + call, b"\x84")])    # nothing to place: taken out
            self.assertNotIn(BASE + call, self.t.armed)
            self.t.quota_race, sync, self.t.sync = False, self.t.sync, None
            context.ebx, context.eip = client, tick
            self.t._step_over(None, BASE, tick, context)
            self.assertEqual(self.t.armed, {})
            self.t.quota_race, self.t.sync = True, sync

    def test_spike_strip_is_placed_once_though_the_game_lays_it_on_the_road(self):
        strip, body, entry = 0x1E80_0000, 0x1E81_0000, 0x1E82_0000
        put = self.game.mem.put
        put(entry + 0x2C, strip)
        put(strip + 0x11C, entry)
        self.t.remote_spikes = {24: (strip, entry)}
        pose = (10.0, 5.0, 20.0, 1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0)
        place = lambda at: self.t._prepare_spike(None, 24, (strip, body, 1), entry, at)
        self.assertEqual(place(pose)[0], tr.PLACE_SPIKE)
        self.game.mem.put_floats(body + 0x2A8, 10.0, 4.7, 20.0, *pose[3:])       # lower, on the road
        self.assertIsNone(place(pose))                              # the cars of the roadblock get their turn
        self.assertEqual(place((11.0, *pose[1:]))[0], tr.PLACE_SPIKE)            # really moved
        self.t.remote_spikes, self.t.placed_spikes = {}, {}

    def test_cars_run_by_another_pc(self):
        self.t.quota_police_slots = frozenset({0, 1})
        self.t.quota_all_police = frozenset({0, 1, 2, 3, 4, 5, 6, 7})
        self.t.quota_local_police = 1
        self.t.paired_pursuit = True
        self.t.local_patrol_slots = {2, 4, 6, 8}
        self.assertEqual([slot for slot in range(12) if self.t._foreign_cop(slot)], [0, 3, 5, 7])
        self.assertFalse(self.t._foreign_cop(0xFFFFFFFF))
        sync, self.t.sync = self.t.sync, None
        self.assertFalse(self.t._foreign_cop(0))
        self.t.sync = sync

    def test_enable_routine_is_stepped_into_with_one_stop(self):
        address, stack = BASE + tr.SET_ACTOR_ENABLED, 0x1E90_0100
        self.t.armed = {address: (b"\x55", "police_replica_enable")}
        context = tr.Wow64Context()
        context.eip, context.esp, context.ebp = address, stack, 0x1234_5678
        self.t._step_over(None, BASE, address, context)
        self.assertEqual((context.eip, context.esp), (address + 1, stack - 4))
        self.assertEqual(self.game.mem.read_words(None, stack - 4, 1), (0x1234_5678,))
        self.assertIn(address, self.t.armed)
        self.t.armed = {}

    def test_player_arrested_on_his_pc_is_out_on_the_police_pc(self):
        self.end_setup()
        self.t.quota_speeder_humans = frozenset({1})
        self.t.quota_speeder_slots = frozenset({1, 10})
        self.t.quota_local_police = 0
        entry, suspect = 0x1E70_0000, 0x1E71_0000
        put = self.game.mem.put
        put(entry, *([0] * (tr.SUSPECT_ENTRY // 4)))
        put(entry + 0x2C, suspect)
        put(entry + tr.SUSPECT_STATE, 2)
        put(suspect + 0x170, ACTORS[1])
        event = (9, lvs.QUOTA_ARREST, lvs.quota_target(0, 1), 0)
        with mock.patch.object(type(self.t), "_suspect_entries", lambda *a: (entry,)):
            self.t._accept_quota_event(None, BASE, STATE, event, 200.0)
            self.assertIn(1, self.t.quota_busted)                  # nobody starts on him again
            finish = lambda now: self.t._quota_finish_action(None, BASE, now)
            self.assertEqual(finish(200.0)[:3], (tr.SUSPECT_RESULT, entry, (1,)))   # the driver's own arrest
            self.assertIsNone(finish(200.1))                       # once
            put(entry + tr.SUSPECT_STATE, 3)
            self.assertIsNone(finish(201.0))
            put(entry + 0x2C, 0)                                   # the pursuit is over
            self.assertIsNone(finish(202.0))
            self.assertEqual(list(self.t.quota_eliminate), [(0, 1)])
            self.assertEqual(self.t.quota_finish, {})
            # The other kind of message for the same racer changes nothing any more.
            self.t._accept_quota_event(None, BASE, STATE, (10, lvs.QUOTA_BUST, lvs.quota_target(0, 1), 0), 203.0)
            self.assertFalse(self.t.quota_bust_queue)
            # Arrested by another cop: this pursuit ends without an arrest.
            self.t.quota_busted.clear()
            self.t.quota_applied.clear()
            put(entry + 0x2C, suspect)
            put(entry + tr.SUSPECT_STATE, 2)
            self.t._accept_quota_event(None, BASE, STATE, (11, lvs.QUOTA_ARREST, lvs.quota_target(3, 1), 0), 210.0)
            action = finish(210.0)
            self.assertEqual((action[2], action[4][0]), ((tr.SUSPECT_GOT_AWAY,), "quota_drop"))
            self.t.quota_eliminate.clear()

    def test_slow_rules_leave_the_game_its_time(self):
        """26 December, a friend's PC: the rules took 8 to 12 ms of every frame there, 1 ms on others."""
        for cost, share in ((0.003, 0.08), (0.025, 0.15), (0.2, 0.7)):
            clock, spent, done, longest = [0.0], [0.0], {"upkeep": 0, "decide": 0}, 0.0

            def work(name):
                def run(*_):
                    clock[0] += cost / 2
                    spent[0] += cost / 2
                    done[name] += 1
                return run
            self.t.quota_slow_at, self.t.quota_slow_gap = float("-inf"), tr.QUOTA_SLOW_SECONDS
            self.t.quota_slow_cost, self.t.quota_slow_turn = 0.0, False
            with mock.patch.object(tr, "monotonic", lambda: clock[0]), \
                    mock.patch.object(type(self.t), "_quota_upkeep", lambda s, *a: work("upkeep")()), \
                    mock.patch.object(type(self.t), "_quota_decide", lambda s, *a: work("decide")()):
                for frame in range(1800):
                    now = clock[0]
                    if frame == 600:
                        begun, spent[0] = now, 0.0
                    if not 0 <= now - self.t.quota_slow_at < self.t.quota_slow_gap:
                        self.t._quota_paced_tick(None, BASE, STATE, WORLD, now)
                        longest = max(longest, clock[0] - now) if frame > 600 else 0.0
                    clock[0] += 1 / 60
            self.assertLess(spent[0] / (clock[0] - begun), share)
            self.assertAlmostEqual(done["upkeep"], done["decide"], delta=1)
            self.assertAlmostEqual(longest, cost if cost < tr.QUOTA_SLOW_WHOLE else cost / 2, places=4)

    def test_frame_cost_is_logged(self):
        self.t.quota_race = True
        for i in range(700):
            self.t.frame_costs["lan_observer_tick"] = [i, i / 1000]
            self.t._log_frame_cost(i / 60 + (0.2 if i > 300 else 0))
        line = next(json.loads(l) for l in self.t.report.read_text().splitlines() if "lan_frame_cost" in l)
        self.assertAlmostEqual(line["frames_per_second"], 60, delta=2)
        self.assertTrue({"rules", "read_us", "write_us", "cpu_percent"} <= set(line))
        self.assertEqual(line["over_50_ms"], 1)
        self.assertAlmostEqual(line["longest_ms"], 216.7, delta=1)
        self.t.quota_race = False

    def test_ai_racer_reset_is_held(self):
        self.end_setup()
        controller = 0x1C00_0000
        self.game.mem.put(ACTORS[1] + tr.ACTOR_CONTROLLER, controller)
        self.game.mem.put(controller + 0x170, ACTORS[1])
        self.game.mem.put(BASE + tr.RACE_CLOCK, 1234)
        writes = {}
        with mock.patch.object(tr, "_write_data", lambda h, a, data: writes.__setitem__(a, data)):
            self.t._quota_hold_resets(None, BASE, WORLD)
        self.assertEqual(writes.get(controller + tr.AI_LAST_RESET), (1234).to_bytes(4, "little"))

    def test_far_speeder_is_lost(self):
        self.end_setup()
        self.game.mem.put(STATE + 0x44, WORLD)
        self.t.quota_local_police = 0
        entry, wrapper = BASE + tr.PURSUIT_SUSPECTS[0], 0x1D00_0000
        self.game.mem.put(entry + 0x2C, wrapper)
        self.game.mem.put(entry + 0x60, 0xFFFFFFFF)                    # no roadblock was called
        self.game.mem.put(entry + 0x58, 2)
        self.game.mem.put(entry + 0x1C, 0x1D01_0000)
        self.game.mem.put(entry + 0x28, 1)
        self.game.mem.put(0x1D01_0000 + 0x170, ACTORS[0])
        self.game.mem.put(wrapper + 0x170, ACTORS[1])
        self.game.place(1, (400.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        self.assertIsNone(self.t._quota_escape_action(None, BASE))      # far, timer starts
        self.t.quota_far[entry] -= tr.QUOTA_LOSE_SECONDS
        routine, native, args, _, completion = self.t._quota_escape_action(None, BASE)
        # Single-player path: the racer got away (VA 0x4A8C20 with 2; 1 would be an arrest).
        self.assertEqual((routine, native, args), (tr.SUSPECT_RESULT, entry, (tr.SUSPECT_GOT_AWAY,)))
        self.assertEqual(completion[:2], ("quota_escape", 1))
        # Once escaped the game finishes it: no second call while the state is 3.
        self.game.mem.put(entry + 0x58, 3)
        self.t.quota_far[entry] = 0.0
        self.game.place(1, (400.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        self.assertIsNone(self.t._quota_escape_action(None, BASE))
        self.game.mem.put(entry + 0x58, 2)
        # Close again: the timer resets.
        self.game.place(1, (10.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.assertIsNone(self.t._quota_escape_action(None, BASE))
        self.assertNotIn(entry, self.t.quota_far)
        # No pursuit: nothing to lose.
        self.game.mem.put(entry + 0x58, 0)
        self.game.place(1, (400.0, 0.0, 0.0), (30.0, 0.0, 0.0))
        self.assertIsNone(self.t._quota_escape_action(None, BASE))
        self.assertNotIn(entry, self.t.quota_far)

    def test_busted_ai_racer_leaves_the_race(self):
        self.t.quota_eliminate.append((0, 1))
        routine, native, args, _, completion = self.tick()
        self.assertEqual((routine, native, args), (tr.LAN_PLAYER_BUSTED, RACE, (0, 1, 0)))
        self.assertEqual(completion[0], "quota_arrest")
        self.assertFalse(self.t.quota_eliminate)

    def test_arrest_of_the_local_speeder_is_applied(self):
        self.game.mem.put(CLIENT + 0x178, 1 << 16, 9)   # this PC drives the speeder in slot 1
        event = (1, lvs.QUOTA_ARREST, lvs.quota_target(0, 1))
        self.t._accept_quota_event(None, BASE, STATE, event, 200.0)
        routine, native, args, _, completion = self.tick()
        self.assertEqual((routine, native, args), (tr.LAN_PLAYER_BUSTED, RACE, (0, 1, 0)))
        self.assertEqual(completion[0], "quota_arrest")


if __name__ == "__main__":
    unittest.main()
