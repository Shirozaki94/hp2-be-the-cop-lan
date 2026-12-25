"""Authenticated, non-blocking snapshots for one private HP2 LAN session."""

from collections import deque
from configparser import ConfigParser, Error as ConfigError
from hashlib import sha256
from hmac import compare_digest, digest
from ipaddress import IPv4Address, IPv4Network
from itertools import islice
from math import dist, hypot, isfinite
from pathlib import Path
from secrets import randbits
from socket import AF_INET, SO_BROADCAST, SOCK_DGRAM, SOL_SOCKET, gethostbyname_ex, gethostname, socket
from struct import Struct
from time import perf_counter as monotonic, time_ns  # monotonic() moves in steps of 15.6 ms on Windows: half a metre at speed


PORT = 47852
MAGIC = b"HP38"
HELLO = 1
SNAPSHOT = 2
GUEST_BUSTED = 3
CLOCK_REPLY = 4
WHEEL_EFFECTS = 5
SKID_HISTORY = 6
RACE_EVENTS = 7
GUEST_RADIO = 8
GUEST_RADIO_ACK = 9
GUEST_PURSUIT = 10
GUEST_COP_EVENT = 11
CHASES = 12           # sirens, flat tyres and support calls (CAR_STATE), then who is chased: rows of (human slot, stars or
                      # NOT_CHASED, damage in %), both ways
BEACON = 13           # the host without a peer: here I am, answered with a HELLO
RADIO_LEAD = 0.085
PURSUIT = 1
BUSTED = 2
BACKUP = 3
ROADBLOCK = 4
SPIKES = 5
HELICOPTER = 6
PROJECTILE_LAUNCH = 7
PROJECTILE_IMPACT = 8
POLICE_RADIO = 10
TIRE_PUNCTURE = 11
COP_SIREN_ON = 12
COP_SIREN_OFF = 13
COP_ARREST = 14
COP_EVENTS = (COP_SIREN_ON, COP_SIREN_OFF, COP_ARREST)
# Be the Cop race type. The target byte carries (police slot + 1) * 16 + suspect slot; a race has 16 cars.
QUOTA_BUST = 15       # a police car busted an AI speeder (native Quota handler)
QUOTA_ARREST = 16     # a police driver arrested a human speeder (held F8)
QUOTA_EVENTS = (QUOTA_BUST, QUOTA_ARREST)
RADIO_BANK_COUNT = 450
RADIO_MAX_AGE_MS = 700
PROJECTILE_EVENTS = (PROJECTILE_LAUNCH, PROJECTILE_IMPACT)
EVENT_LABELS = {
    PURSUIT: "Police pursuit",
    BUSTED: "Busted",
    BACKUP: "Police backup",
    ROADBLOCK: "Roadblock",
    SPIKES: "Spike strip",
    HELICOPTER: "Helicopter",
    PROJECTILE_LAUNCH: "Helicopter drop",
    PROJECTILE_IMPACT: "Helicopter impact",
    TIRE_PUNCTURE: "Tire puncture",
    POLICE_RADIO: "Police radio",
    COP_SIREN_ON: "Siren on",
    COP_SIREN_OFF: "Siren off",
    COP_ARREST: "Busted",
    QUOTA_BUST: "Busted",
    QUOTA_ARREST: "Busted",
}


def quota_target(police: int, suspect: int) -> int | None:
    """Pack a police slot (-1 for none) and a suspect slot into an event target byte."""
    if not -1 <= police < 14 or not 0 <= suspect < 16:
        return None
    return (police + 1) * 16 + suspect


def quota_slots(target: int) -> tuple[int, int]:
    police, suspect = divmod(target, 16)
    return police - 1, suspect
RACER = 1
POLICE = 2
TRAFFIC = 3
SPIKE_OBJECT = 4
HELICOPTER_OBJECT = 5
ROADBLOCK_POLICE = 6
PROJECTILE_OBJECT = 7
PURSUIT_ACTORS = (POLICE, ROADBLOCK_POLICE, SPIKE_OBJECT, HELICOPTER_OBJECT)
VEHICLE_SLOT_COUNT = 24
SPIKE_SLOTS = range(24, 26)
HELICOPTER_SLOTS = range(26, 28)
PROJECTILE_SLOTS = range(28, 33)
UNKNOWN_PLAYER = 255
HEADER = Struct("<4sBQQQ")
ACTOR = Struct("<BBB3f9h")
ROTATION_SCALE = 16384
EVENT = Struct("<IBB")
EFFECT = Struct("<3fdH")
RADIO = Struct("<HIIdH")
RADIO_SAMPLE = Struct("<HII")
IMPACT = Struct("<6fBdH")
PUNCTURE = Struct("<BdH")
TIMED_EVENTS = {
    PROJECTILE_LAUNCH: EFFECT,
    PROJECTILE_IMPACT: IMPACT,
    POLICE_RADIO: RADIO,
    TIRE_PUNCTURE: PUNCTURE,
}
CLOCK = Struct("<d")
EVENT_ACK = Struct("<QIBBI")
TIRE_BYTES = VEHICLE_SLOT_COUNT // 2
WHEEL_EFFECT = Struct("<BB3fh")
MAX_WHEEL_PACKET = 80
NO_SKID_HEIGHT = 32767
SKID_RECORD = Struct("<BB")
SKID_POINT = Struct("<3f")
MAX_SKID_POINTS = 4
MAX_SKID_HISTORY = 128
MAX_SKID_BATCH = 20
SKID_IDLE = 0.30
WHEEL_FX_MAX_AGE = 0.18
MAX_WHEEL_EFFECTS = VEHICLE_SLOT_COUNT * 4
STREAM_ID = Struct("<Q")
CHASE_ROW = Struct("<3B")
CAR_STATE = Struct("<IQ3B")    # sirens on, one bit a slot; flat tyres, four bits a slot; backups, helicopters
                               # and roadblocks called in this race
NOT_CHASED = 255
CHASE_INTERVAL = 0.1
CHASE_TIMEOUT = 0.6
TAG_SIZE = 16
MAX_PACKET = 1400
MAX_ACTORS = PROJECTILE_SLOTS.stop
MAX_EVENTS = 24
EVENT_RETRY_INTERVAL = 0.045
LIVE_EFFECT_MS = 600
EVENT_HISTORY = 256
SESSION_TIMEOUT = 4.0
PING_INTERVAL = 0.5
SNAPSHOT_INTERVAL = 0.05
PURSUIT_INTERVAL = SNAPSHOT_INTERVAL
EXTRAPOLATION_TIME = 0.10
PLAYBACK_DELAY = 0.18
PLAYBACK_DELAY_MOST = 0.30    # over the internet: as late as the poses really come, see PoseBuffer
MAX_POSE_AGE = 0.50
PLAYBACK_INTERVAL = 1 / 250  # every drawn frame: 1 / 60 skips some at 60 fps


RADMIN_NETWORK = IPv4Network("26.0.0.0/8")


def allowed_peer(address: IPv4Address) -> bool:
    return ((address.is_private or address in RADMIN_NETWORK)
            and not address.is_multicast and not address.is_unspecified)


def link_name(address: str) -> str:
    """The kind of connection, for the log, which must not hold addresses."""
    address = IPv4Address(address)
    return "this pc" if address.is_loopback else "radmin" if address in RADMIN_NETWORK else "lan"


def hosts_of(value: str) -> tuple[str, ...]:
    """`host =` holds one address, or the LAN and the Radmin address of the same PC with a comma between."""
    return tuple(dict.fromkeys(private_host(part) for part in value.split(",")))


def own_addresses() -> tuple[str, ...]:
    try:
        return tuple(gethostbyname_ex(gethostname())[2])
    except OSError:
        return ()


def broadcasts(addresses) -> tuple[str, ...]:
    """Where the other PC can hear this one without knowing it: its own networks, and Radmin's."""
    found = {}
    for address in map(IPv4Address, addresses):
        if address in RADMIN_NETWORK:
            found["26.255.255.255"] = None
        elif address.is_private and not address.is_loopback:
            found[str(IPv4Network((address, 24), strict=False).broadcast_address)] = None
    return (*found, "255.255.255.255")


def private_host(value: str) -> str:
    host = IPv4Address(value.strip())
    if not allowed_peer(host):
        raise ValueError("LAN sync requires a private or Radmin VPN IPv4 address")
    return str(host)


def settings_file(root: Path) -> Path:
    """Chat programs turn the spaces of the name into something else on the way to the other PC."""
    path = root / "HP2 LAN Sync.ini"
    others = (root / f"HP2{space}LAN{space}Sync.ini" for space in "_.-")
    return path if path.is_file() else next((other for other in others if other.is_file()), path)


def key_mark(key: bytes) -> str:
    """Four characters to compare over the phone; they do not give the key away."""
    return digest(key, b"HP2 LAN key mark", "sha256")[:2].hex().upper()


def mod_version() -> str:
    """As actualizeaza-mod.bat prints it."""
    return sha256(Path(__file__).with_name("trace_hp2_race_setup.py").read_bytes()).hexdigest()[:8].upper()


def load_settings(path: Path) -> tuple[str, bytes] | None:
    if not path.is_file():
        return None
    settings = ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8-sig") as file:
            settings.read_file(file)
        host = ", ".join(hosts_of(settings["LAN"]["host"]))
        key = bytes.fromhex(settings["LAN"]["key"])
    except (ConfigError, KeyError, ValueError) as error:
        raise ValueError(f"invalid HP2 LAN Sync.ini: {error}") from error
    if len(key) != 32:
        raise ValueError("LAN sync key must contain 32 bytes")
    return host, key


def roster_signature(cars: tuple[int, ...], track: bytes) -> int:
    return int.from_bytes(sha256(track + bytes(cars)).digest()[:8], "little")


def valid_pose(pose: tuple[float, ...]) -> bool:
    return (len(pose) == 12 and all(isfinite(x) for x in pose)
            and all(abs(x) <= 100_000 for x in pose[:3])
            and all(abs(x) <= 1.1 for x in pose[3:])
            and all(0.7 <= sum(x*x for x in pose[i:i+3]) <= 1.3 for i in (3, 6, 9)))


def _valid_actor(slot: int, kind: int, model: int) -> bool:
    if slot in SPIKE_SLOTS:
        return kind == SPIKE_OBJECT and model < 255
    if slot in HELICOPTER_SLOTS:
        return kind == HELICOPTER_OBJECT and model == 0
    if slot in PROJECTILE_SLOTS:
        return kind == PROJECTILE_OBJECT and model == 0
    return slot < VEHICLE_SLOT_COUNT and kind in (RACER, POLICE, TRAFFIC, ROADBLOCK_POLICE) and model < 38


def _encode_snapshot(actors, events, now: float) -> bytes:
    body = bytearray((len(actors), len(events)))
    for slot, kind, model, pose in actors:
        rotation = (round(value * ROTATION_SCALE) for value in pose[3:])
        body.extend(ACTOR.pack(slot, kind, model, *pose[:3], *rotation))
    for number, kind, target, *extra in events:
        body.extend(EVENT.pack(number, kind, target))
        if extra:
            age = min(65535, max(0, round((now - extra[-1]) * 1000)))
            body.extend(TIMED_EVENTS[kind].pack(*extra, age))
    return bytes(body)


def _decode_snapshot(body: bytes) -> tuple[list, list] | None:
    if len(body) < 2:
        return None
    actors, events = body[:2]
    split = 2 + actors * ACTOR.size
    if actors > MAX_ACTORS or events > MAX_EVENTS or len(body) < split + events * EVENT.size:
        return None
    frames = []
    seen = set()
    for slot, kind, model, *components in ACTOR.iter_unpack(body[2:split]):
        pose = (*components[:3], *(value / ROTATION_SCALE for value in components[3:]))
        if slot in seen or not _valid_actor(slot, kind, model) or not valid_pose(pose):
            return None
        seen.add(slot)
        frames.append((slot, kind, model, pose))
    notices = []
    for _ in range(events):
        if len(body) - split < EVENT.size:
            return None
        number, kind, player = EVENT.unpack_from(body, split)
        split += EVENT.size
        if not number or kind not in EVENT_LABELS or (notices and number != notices[-1][0] + 1):
            return None
        if kind == POLICE_RADIO:
            if player != UNKNOWN_PLAYER or len(body) - split < RADIO.size:
                return None
            bank, offset, clip, starts_at, age = RADIO.unpack_from(body, split)
            split += RADIO.size
            if bank >= RADIO_BANK_COUNT or not isfinite(starts_at) or starts_at < 0:
                return None
            notices.append((number, kind, player, bank, offset, clip, starts_at, age))
        elif kind in (PROJECTILE_LAUNCH, PROJECTILE_IMPACT, TIRE_PUNCTURE):
            encoding = TIMED_EVENTS[kind]
            if len(body) - split < encoding.size:
                return None
            values = encoding.unpack_from(body, split)
            split += encoding.size
            if kind == TIRE_PUNCTURE:
                if player >= VEHICLE_SLOT_COUNT or not 1 <= values[0] <= 15:
                    return None
            else:
                if any(not isfinite(v) or abs(v) > 100_000 for v in values[:3]):
                    return None
                if kind == PROJECTILE_IMPACT:
                    dx, dy, dz, effects = values[3:7]
                    delta = (dx, dy, dz)
                    if (effects not in (0, 1)
                            or any(not isfinite(v) or abs(v) > 2.01 for v in delta)
                            or (player == UNKNOWN_PLAYER and (any(delta) or not effects))
                            or (player != UNKNOWN_PLAYER and player >= VEHICLE_SLOT_COUNT)):
                        return None
                elif player != UNKNOWN_PLAYER:
                    return None
            if not isfinite(values[-2]) or values[-2] < 0:
                return None
            notices.append((number, kind, player, *values))
        elif kind in QUOTA_EVENTS:
            if quota_target(*quota_slots(player)) != player:
                return None
            notices.append((number, kind, player))
        else:
            if player not in (*range(8), UNKNOWN_PLAYER):
                return None
            notices.append((number, kind, player))
    return (frames, notices) if len(body) == split else None


def _decode_wheel_effects(body: bytes, stream: int):
    length = len(body) - STREAM_ID.size
    if not stream or not 0 < length <= MAX_WHEEL_PACKET * WHEEL_EFFECT.size:
        return ()
    if length % WHEEL_EFFECT.size or STREAM_ID.unpack_from(body)[0] != stream:
        return ()
    rows = tuple(WHEEL_EFFECT.iter_unpack(body[STREAM_ID.size:]))
    if (len({row[0] for row in rows}) != len(rows)
            or any(key >= MAX_WHEEL_EFFECTS or not 1 <= strength <= 100
                   or (height != NO_SKID_HEIGHT and not -1500 <= height <= 1500)
                   or any(not isfinite(p) or abs(p) > 100_000 for p in (x, y, z))
                   for key, strength, x, y, z, height in rows)):
        return ()
    return rows


def _decode_skid_batch(body: bytes, stream: int):
    if not stream or len(body) <= STREAM_ID.size or STREAM_ID.unpack_from(body)[0] != stream:
        return ()
    cursor = STREAM_ID.size
    rows = []
    while cursor < len(body):
        if len(rows) == MAX_SKID_BATCH or len(body) - cursor < SKID_RECORD.size:
            return ()
        key, count = SKID_RECORD.unpack_from(body, cursor)
        cursor += SKID_RECORD.size
        end = cursor + count * SKID_POINT.size
        if key >= MAX_WHEEL_EFFECTS or not 2 <= count <= MAX_SKID_POINTS or end > len(body):
            return ()
        points = tuple(SKID_POINT.iter_unpack(body[cursor:end]))
        if (any(not isfinite(v) or abs(v) > 100_002 for point in points for v in point)
                or any(not 0.45 <= dist(a, b) <= 14.001 for a, b in zip(points, points[1:]))):
            return ()
        rows.append((key, points))
        cursor = end
    return rows


def _interpolate_pose(first: tuple, second: tuple, fraction: float) -> tuple:
    blended = tuple(a + (b - a) * fraction for a, b in zip(first, second))
    right, up, forward = blended[3:6], blended[6:9], blended[9:12]
    length = hypot(*right)
    if length < 0.2:
        return blended[:3] + (first[3:] if fraction < 0.5 else second[3:])
    x, y, z = (component / length for component in right)
    along = x * up[0] + y * up[1] + z * up[2]
    up = (up[0] - x * along, up[1] - y * along, up[2] - z * along)
    length = hypot(*up)
    if length < 0.2:
        return blended[:3] + (first[3:] if fraction < 0.5 else second[3:])
    a, b, c = (component / length for component in up)
    cross = (y * c - z * b, z * a - x * c, x * b - y * a)
    direction = sum(component * axis for component, axis in zip(cross, forward))
    if abs(direction) < 0.2:
        return blended[:3] + (first[3:] if fraction < 0.5 else second[3:])
    if direction < 0:
        cross = tuple(-component for component in cross)
    return blended[:3] + (x, y, z, a, b, c, *cross)


class PoseBuffer:
    """Interpolate recent host poses without extrapolating through a dropout."""

    def __init__(self):
        self.samples = deque(maxlen=8)
        self.jitter = 0.0
        self.last_arrival = None
        self.last_playback = float("-inf")
        self.last_target = float("-inf")
        self.velocities = {}        # slot -> metres a second, of the poses that playback() gave last
        self.delay = PLAYBACK_DELAY
        self.lateness = 0.0         # how old the newest pose gets before the next one comes

    def push(self, captured: float, arrived: float, actors: list, sequence_steps: int) -> None:
        if self.samples:
            source_gap = captured - self.samples[-1][0]
            arrival_gap = arrived - self.last_arrival
            if source_gap > MAX_POSE_AGE:
                self.samples.clear()
                self.jitter = 0.0
                self.last_target = float("-inf")
            elif sequence_steps == 1:
                variation = abs(arrival_gap - source_gap)
                self.jitter += (variation - self.jitter) * 0.125
        self.last_arrival = arrived
        self.samples.append((captured, actors))

    def _measure(self, older, newer, gap: float) -> None:
        for slot, kind, model, first in older:
            second = newer.get((slot, kind, model))
            if second and dist(first[:3], second[:3]) <= 115.0 * gap:
                self.velocities[slot] = tuple((b - a) / gap for a, b in zip(first[:3], second[:3]))

    def playback(self, now: float, host_now: float) -> list:
        if not self.samples or now - self.last_playback < PLAYBACK_INTERVAL:
            return []
        if (now - self.last_arrival > MAX_POSE_AGE
                or host_now - self.samples[-1][0] > MAX_POSE_AGE):
            return []
        # A slow or uneven link: play a little later, so there is always a next pose to move towards.
        elapsed = min(0.1, max(0.0, now - self.last_playback))
        self.lateness = max(host_now - self.samples[-1][0], self.lateness - 0.02 * elapsed)
        wanted = min(PLAYBACK_DELAY_MOST, max(PLAYBACK_DELAY, self.lateness + 0.01))
        self.delay += min(0.1 * elapsed, max(-0.02 * elapsed, wanted - self.delay))
        self.last_playback = now
        self.velocities = {}
        target = max(self.last_target, host_now - self.delay)
        self.last_target = target
        older_time, older = self.samples[0]
        for newer_time, newer in self.samples:
            if newer_time >= target and newer_time > older_time:
                fraction = max(0.0, (target - older_time) / (newer_time - older_time))
                gap = newer_time - older_time
                newer_slots = {row[:3]: row[3] for row in newer}
                self._measure(older, newer_slots, gap)
                if fraction == 1:
                    return newer
                frames = []
                for slot, kind, model, first in older:
                    second = newer_slots.get((slot, kind, model))
                    pose = first
                    if kind not in (SPIKE_OBJECT, ROADBLOCK_POLICE) and second and dist(first[:3], second[:3]) <= max(8.0, 115.0 * gap):
                        pose = _interpolate_pose(first, second, fraction)
                    frames.append((slot, kind, model, pose))
                return frames
            older_time, older = newer_time, newer
        if len(self.samples) < 2:
            return older
        previous_time, previous = self.samples[-2]
        gap = older_time - previous_time
        elapsed = min(EXTRAPOLATION_TIME, max(0.0, target - older_time))
        if not 0 < gap <= MAX_POSE_AGE or not elapsed:
            return older
        preceding = {row[:3]: row[3] for row in previous}
        self._measure(previous, {row[:3]: row[3] for row in older}, gap)
        frames = []
        for slot, kind, model, pose in older:
            earlier = preceding.get((slot, kind, model))
            if (kind in (RACER, TRAFFIC) and earlier
                    and dist(earlier[:3], pose[:3]) <= 115.0 * gap):
                position = tuple(value + (value - last) * elapsed / gap
                                 for value, last in zip(pose[:3], earlier[:3]))
                pose = (*position, *pose[3:])
            frames.append((slot, kind, model, pose))
        return frames


class LanVehicleSync:
    def __init__(self, hosting: bool, settings: tuple[str, bytes], cars: tuple[int, ...],
                 track: bytes, port: int = PORT):
        self.hosting = hosting
        named, self.key = settings
        self.named = [(host, port) for host in hosts_of(named)]
        self.host = self.named[0]        # guest: the host's address once it has answered
        self.heard = None                # guest: when the host last answered
        self.nearby = [(address, port) for address in broadcasts(own_addresses())]
        self.beacon_sent = float("-inf")
        self.problems = {}               # what came from this port and was not for this race: reason -> packets
        self.signature = roster_signature(cars, track)
        self.nonce = randbits(64)
        self.stream = (randbits(64) or 1) if hosting else 0
        self.sequence = time_ns()
        self.received = 0
        self.last_received = None
        self.skipped_sequences = 0
        self.stale_packets = 0
        self.snapshot_count = 0
        self.last_capture = None
        self.pose_buffer = PoseBuffer()
        self.last_send = float("-inf")
        self.peers = {}
        self.event_sent = {}
        self.guest_pursuit = None
        self.guest_pursuit_sent = float("-inf")
        self.guest_pursuit_number = 0
        self.guest_pursuit_buffer = PoseBuffer()
        self.guest_radio_seen = {}
        self.guest_radio_pending = deque(maxlen=32)
        self.guest_radio_number = 0
        self.guest_radio_sent = float("-inf")
        self.tire_masks = [0] * VEHICLE_SLOT_COUNT
        self.tire_slot = UNKNOWN_PLAYER
        self.pending_tires = 0
        self.peer_tire_slots = {}
        self.wheel_effects = {}
        self.outgoing_wheel_effects = {}
        self.wheel_fx_tx = 0
        self.wheel_fx_rx = {}
        self.skid_builders = {}
        self.skid_history = deque(maxlen=MAX_SKID_HISTORY)
        self.skid_tracks = deque(maxlen=MAX_SKID_HISTORY)
        self.skid_previous = {}
        self.skid_seen = 0
        self.skid_number = 0
        self.clock_pings = deque(maxlen=12)
        self.clock_samples = deque(maxlen=8)
        self.events = deque(maxlen=EVENT_HISTORY)
        self.event_number = 0
        self.event_seen = 0
        self.event_gaps = 0
        self.event_duplicates = 0
        self.pending_busted = None
        self.guest_reported = set()
        self.own_chases = {}             # slot: (stars or NOT_CHASED, damage), from this PC
        self.remote_chases = {}          # address: (number, received at, rows), from the others
        self.own_sirens = 0              # police cars this PC runs with the siren on, one bit a slot
        self.own_tyres = 0               # flat tyres of the racers this PC runs, four bits a slot
        self.remote_cars = {}            # address: (received at, siren bits, tyre bits)
        self.own_calls = (0, 0, 0)       # backups, helicopters, roadblocks the cops of this PC called
        self.remote_calls = {}           # address: the same, from the others; no timeout, a call stays used
        self.chases_sent = float("-inf")
        self.chases_number = 0
        self.pending_cop_events = set()   # guest: (kind, target) not yet seen from the host
        self.cop_events_seen = set()      # host: (kind, target) already announced
        self.socket = socket(AF_INET, SOCK_DGRAM)
        try:
            self.socket.setsockopt(SOL_SOCKET, SO_BROADCAST, 1)
            try:
                # Every address of this PC: the other one may come over the router or over Radmin. The guest
                # takes the same port, so that each side has already sent to where the other one sends from.
                self.socket.bind(("", port))
            except OSError:
                self.socket.bind(self.host if hosting else ("", 0))      # both on one PC
            self.socket.setblocking(False)
        except OSError:
            self.socket.close()
            raise

    def close(self) -> None:
        self.socket.close()

    def note(self, kind: int, player: int, *, send_at: float | None = None) -> None:
        if self.hosting:
            self.event_number += 1
            self.events.append((self.event_number, kind, player))
            if send_at is not None:
                self.event_sent.clear()
                self._send_race_events(send_at)
        elif kind == BUSTED and 0 <= player < 8:
            self.pending_busted = player
            self.last_send = float("-inf")

    def report_cop_event(self, kind: int, target: int, now: float):
        """Announce a Be the Cop event. The host returns the new event; a guest sends it to the host."""
        if kind not in QUOTA_EVENTS or not 0 <= target < UNKNOWN_PLAYER:
            return None
        if self.hosting:
            if (kind, target) in self.cop_events_seen:
                return None
            self.cop_events_seen.add((kind, target))
            self.note(kind, target, send_at=now)
            return self.events[-1]
        self.pending_cop_events.add((kind, target))
        self.last_send = float("-inf")
        return None

    def note_timed(self, kind: int, target: int, values, now: float) -> None:
        if self.hosting:
            self.event_number += 1
            self.events.append((self.event_number, kind, target, *values, now))

    def offer_guest_radio(self, sample, now):
        if self.hosting or not self.stream:
            return False
        self.guest_radio_number += 1
        self.guest_radio_pending.append((self.guest_radio_number, now, sample))
        return True

    def _accept_guest_radio(self, address, nonce, number, body, now):
        peer = self.peers.get(address)
        if (not peer or peer[0] != nonce or not number
                or len(body) != STREAM_ID.size + RADIO_SAMPLE.size
                or STREAM_ID.unpack_from(body)[0] != self.stream):
            return None
        sample = RADIO_SAMPLE.unpack_from(body, STREAM_ID.size)
        if sample[0] >= RADIO_BANK_COUNT:
            return None
        self._send(GUEST_RADIO_ACK, nonce, number, STREAM_ID.pack(self.stream), address)
        if number <= self.guest_radio_seen.get(address, 0):
            return None
        self.guest_radio_seen[address] = number
        self.note_timed(POLICE_RADIO, UNKNOWN_PLAYER, sample, now + RADIO_LEAD)
        return (*self.events[-1], 0)

    def _send_guest_radio(self, now):
        while self.guest_radio_pending and now - self.guest_radio_pending[0][1] > RADIO_MAX_AGE_MS / 1000:
            self.guest_radio_pending.popleft()
        if self.guest_radio_pending and now - self.guest_radio_sent >= EVENT_RETRY_INTERVAL:
            number, _, sample = self.guest_radio_pending[0]
            self._send(GUEST_RADIO, self.nonce, number,
                       STREAM_ID.pack(self.stream) + RADIO_SAMPLE.pack(*sample), self.host)
            self.guest_radio_sent = now

    @staticmethod
    def _merge_chases(tables) -> dict:
        """One row a slot: the most stars of those who chase it, and the highest damage."""
        merged = {}
        for rows in tables:
            for slot, (stars, damage) in rows.items():
                before, hurt = merged.get(slot, (NOT_CHASED, 0))
                known = [value for value in (before, stars) if value != NOT_CHASED]
                merged[slot] = max(known) if known else NOT_CHASED, max(hurt, damage)
        return merged

    def chases(self, now: float) -> dict:
        """The human racers' chases as the other PCs see them: {slot: (stars or NOT_CHASED, damage)}."""
        return self._merge_chases(rows for _, received, rows in self.remote_chases.values()
                                  if now - received <= CHASE_TIMEOUT)

    def sirens(self, now: float) -> int:
        """The police cars of the other PCs with the siren on, one bit a slot."""
        return self._car_state(self.remote_cars.values(), now)[0]

    def tyres(self, now: float) -> int | None:
        """The flat tyres of the racers the other PCs run, four bits a slot; None when nobody told lately."""
        if not any(now - received <= CHASE_TIMEOUT for received, *_ in self.remote_cars.values()):
            return None
        return self._car_state(self.remote_cars.values(), now)[1]

    @staticmethod
    def _car_state(rows, now: float) -> tuple[int, int]:
        sirens = tyres = 0
        for received, siren_bits, tyre_bits in rows:
            if now - received <= CHASE_TIMEOUT:
                sirens |= siren_bits
                tyres |= tyre_bits
        return sirens, tyres

    @staticmethod
    def _add_calls(rows) -> tuple:
        return tuple(min(255, sum(column)) for column in zip((0, 0, 0), *rows))

    def calls(self) -> tuple:
        """Backups, helicopters and roadblocks the cops of the other PCs called in this race."""
        return self._add_calls(self.remote_calls.values())

    def _send_chases(self, now: float) -> None:
        if not self.stream or now - self.chases_sent < CHASE_INTERVAL:
            return
        self.chases_sent = now
        self.chases_number += 1
        targets = (tuple((address, peer[0]) for address, peer in self.peers.items())
                   if self.hosting else ((self.host, self.nonce),))
        for address, nonce in targets:
            # The host passes on what the other guests told it.
            tables = [self.own_chases, *(rows for sender, (_, received, rows) in self.remote_chases.items()
                                         if self.hosting and sender != address
                                         and now - received <= CHASE_TIMEOUT)]
            rows = self._merge_chases(tables)
            sirens, tyres = self._car_state(
                ((now, self.own_sirens, self.own_tyres),
                 *(row for sender, row in self.remote_cars.items() if self.hosting and sender != address)), now)
            calls = self._add_calls((self.own_calls, *(row for sender, row in self.remote_calls.items()
                                                       if self.hosting and sender != address)))
            self._send(CHASES, nonce, self.chases_number,
                       STREAM_ID.pack(self.stream) + CAR_STATE.pack(sirens, tyres, *calls)
                       + b"".join(CHASE_ROW.pack(slot, *row) for slot, row in sorted(rows.items())), address)

    def _accept_chases(self, address, number: int, body: bytes, now: float) -> None:
        start = STREAM_ID.size + CAR_STATE.size
        size = len(body) - start
        if (not self.stream or size < 0 or size % CHASE_ROW.size or size > 8 * CHASE_ROW.size
                or STREAM_ID.unpack_from(body)[0] != self.stream
                or number <= self.remote_chases.get(address, (0,))[0]):
            return
        rows = {slot: (stars, damage) for slot, stars, damage in CHASE_ROW.iter_unpack(body[start:])
                if slot < 8 and (stars <= 5 or stars == NOT_CHASED) and damage <= 100}
        self.remote_chases[address] = number, now, rows
        sirens, tyres, *calls = CAR_STATE.unpack_from(body, STREAM_ID.size)
        self.remote_cars[address] = now, sirens, tyres
        self.remote_calls[address] = tuple(calls)

    def note_tires(self, slot: int, wheels: int, now: float | None = None) -> None:
        if not 0 <= slot < VEHICLE_SLOT_COUNT or not 1 <= wheels <= 15:
            return
        if self.hosting:
            new_wheels = wheels & ~self.tire_masks[slot]
            if new_wheels:
                self.tire_masks[slot] |= new_wheels
                self.note_timed(TIRE_PUNCTURE, slot, (new_wheels,), monotonic() if now is None else now)
        elif slot == self.tire_slot and wheels & ~self.pending_tires:
            self.pending_tires |= wheels
            self.last_send = float("-inf")

    def _accept_peer_tires(self, address, nonce, slot, wheels, validate_slot, now):
        registered = self.peer_tire_slots.get(address)
        if registered is None:
            if (not validate_slot or slot >= 8 or not validate_slot(slot)
                    or any(owner == slot for _, owner in self.peer_tire_slots.values())):
                return
            self.peer_tire_slots[address] = nonce, slot
        elif registered != (nonce, slot):
            return
        self.note_tires(slot, wheels, now)

    def note_wheel_effect(self, key: int, strength: int, position, now: float,
                          height: int = NO_SKID_HEIGHT) -> None:
        row = (key, strength, *position, height)
        self.outgoing_wheel_effects[key] = now, row
        if self.hosting:
            self._record_skid_point(row, now)

    def _record_skid_point(self, row, now: float) -> None:
        key, _, x, y, z, height = row
        slot, wheel = divmod(key, 4)
        if height == NO_SKID_HEIGHT or not self.tire_masks[slot] & (1 << wheel):
            self._finish_skid(key)
            return
        # The spark callback uses the visual sign of Z, while the skid manager
        # consumes the road geometry coordinates.
        point = SKID_POINT.unpack(SKID_POINT.pack(x, y + height / 1000, -z))
        current = self.skid_builders.get(key)
        if current:
            last_seen, points = current
            gap = dist(point, points[-1])
            if now - last_seen > SKID_IDLE or gap > 14:
                self._finish_skid(key)
            elif gap < 0.5:
                return
            else:
                points.append(point)
                self.skid_builders[key] = now, points
                if len(points) == MAX_SKID_POINTS:
                    self._finish_skid(key)
                    self.skid_builders[key] = now, [point]
                return
        self.skid_builders[key] = now, [point]

    def _finish_skid(self, key: int) -> None:
        current = self.skid_builders.pop(key, None)
        if current and len(current[1]) >= 2:
            points = tuple(current[1])
            self.skid_number += 1
            self.skid_history.append((self.skid_number, key, points))
            self.skid_tracks.append((key, points))

    def _send_skid_history(self, address, nonce, acknowledged):
        rows = tuple(islice((row for row in self.skid_history if row[0] > acknowledged), MAX_SKID_BATCH))
        if not rows:
            return
        body = bytearray(STREAM_ID.pack(self.stream))
        for _, key, points in rows:
            body.extend(SKID_RECORD.pack(key, len(points)))
            for point in points:
                body.extend(SKID_POINT.pack(*point))
        self._send(SKID_HISTORY, nonce, rows[0][0], body, address)

    def _read_skid_history(self, first, body):
        if not first:
            return
        for number, row in enumerate(_decode_skid_batch(body, self.stream), first):
            if number > self.skid_seen:
                self.skid_tracks.append(row)
                self.skid_seen = number
                self.last_send = float("-inf")

    def _read_wheel_effects(self, address, nonce, sequence, body, now):
        sender = address, nonce
        if sequence <= self.wheel_fx_rx.get(sender, 0):
            return
        if self.hosting:
            owner = self.peer_tire_slots.get(address)
            if not owner or owner[0] != nonce:
                return
        rows = _decode_wheel_effects(body, self.stream)
        if not rows:
            return
        self.wheel_fx_rx[sender] = sequence
        for key, strength, x, y, z, height in rows:
            slot, wheel = divmod(key, 4)
            if self.hosting and (slot != owner[1] or not self.tire_masks[slot] & (1 << wheel)):
                continue
            if not self.hosting and slot == self.tire_slot:
                continue
            row = (key, strength, x, y, z, height)
            self.wheel_effects[key] = now, row
            if self.hosting:
                self.outgoing_wheel_effects[key] = now, row
                self._record_skid_point(row, now)

    def _send_wheel_effects(self, now: float) -> None:
        if not self.stream or not self.outgoing_wheel_effects:
            return
        rows = [row for captured, row in self.outgoing_wheel_effects.values()
                if now - captured <= WHEEL_FX_MAX_AGE]
        self.outgoing_wheel_effects.clear()
        if not rows:
            return
        targets = (tuple((address, peer[0]) for address, peer in self.peers.items())
                   if self.hosting else ((self.host, self.nonce),))
        for start in range(0, len(rows), MAX_WHEEL_PACKET):
            self.wheel_fx_tx += 1
            data = STREAM_ID.pack(self.stream) + b"".join(
                WHEEL_EFFECT.pack(*row) for row in rows[start:start + MAX_WHEEL_PACKET])
            for address, nonce in targets:
                self._send(WHEEL_EFFECTS, nonce, self.wheel_fx_tx, data, address)

    def _clock_offset(self, now: float) -> float | None:
        recent = [row for row in self.clock_samples if 0 <= now - row[0] <= SESSION_TIMEOUT]
        return min(recent, key=lambda row: row[1])[2] if recent else None

    def pose_host_time(self, now: float) -> float:
        offset = self._clock_offset(now)
        if offset is not None:
            return now + offset
        if self.last_capture is None:
            return now
        return now + self.last_capture - self.last_received

    def radio_play_at(self, starts_at: float, now: float) -> float:
        offset = self._clock_offset(now)
        return now if offset is None else min(now + RADIO_LEAD * 2, starts_at - offset)

    def event_age_ms(self, occurred_at: float, reported_age: int, now: float) -> int:
        offset = self._clock_offset(now)
        if offset is None:
            return reported_age
        return max(reported_age, round((now + offset - occurred_at) * 1000))

    def _send(self, opcode: int, nonce: int, sequence: int, body: bytes, address) -> None:
        data = HEADER.pack(MAGIC, opcode, self.signature, nonce, sequence) + body
        tag = digest(self.key, data, "sha256")[:TAG_SIZE]
        try:
            self.socket.sendto(data + tag, address)
        except OSError:
            pass

    def _receive(self):
        for _ in range(32):
            try:
                packet, address = self.socket.recvfrom(MAX_PACKET + 1)
            except BlockingIOError:
                return
            except OSError:
                continue                 # Windows reports an address that nobody answers here; the queue goes on
            if not HEADER.size + TAG_SIZE <= len(packet) <= MAX_PACKET:
                continue
            if not allowed_peer(IPv4Address(address[0])):
                continue
            data, tag = packet[:-TAG_SIZE], packet[-TAG_SIZE:]
            magic, opcode, signature, nonce, sequence = HEADER.unpack_from(data)
            if not compare_digest(tag, digest(self.key, data, "sha256")[:TAG_SIZE]):
                if magic == MAGIC:
                    self._problem("other key")
                continue
            if magic != MAGIC or signature != self.signature:
                self._problem("other race or version")
                continue
            yield opcode, nonce, sequence, data[HEADER.size:], address

    def _problem(self, reason: str) -> None:
        self.problems[reason] = self.problems.get(reason, 0) + 1

    @property
    def round_trip(self) -> float | None:
        return min((row[1] for row in self.clock_samples), default=None)

    def _hello_targets(self, now: float) -> tuple:
        """The host that answers, else everywhere it can be."""
        if self.heard is not None and now - self.heard < SESSION_TIMEOUT:
            return (self.host,)
        return tuple(dict.fromkeys((self.host, *self.named, *self.nearby)))

    def _heard_host(self, address, opcode: int, nonce: int, now: float) -> bool:
        """Is this from the host of this guest? The first one that answers our own random number is."""
        if opcode == BEACON:
            if address not in self.named and len(self.named) < 8:
                self.named.append(address)
                self.last_send = float("-inf")
            return False
        if nonce != self.nonce:
            return False
        searching = self.heard is None or now - self.heard >= SESSION_TIMEOUT
        if searching and opcode in (CLOCK_REPLY, SNAPSHOT):
            self.host = address
        if address != self.host or opcode == HELLO:
            return False
        self.heard = now
        return True

    def _snapshot_for_peer(self, actor_payload, acknowledged, now, captured):
        masks = self.tire_masks.copy()
        for number, kind, slot, *data in reversed(self.events):
            if number <= acknowledged:
                break
            if kind == TIRE_PUNCTURE and now - data[-1] <= LIVE_EFFECT_MS / 1000:
                # The event delivers fresh damage and its pop together.
                masks[slot] &= ~data[0]
        tires = bytes(masks[i] | masks[i + 1] << 4 for i in range(0, VEHICLE_SLOT_COUNT, 2))
        return STREAM_ID.pack(self.stream) + CLOCK.pack(captured) + tires + actor_payload

    def send_events(self, now: float) -> None:
        """Send what happened at once, between two ticks (host)."""
        if self.hosting:
            self.event_sent.clear()
            self._send_race_events(now)

    def _send_race_events(self, now):
        for address, (nonce, _, acknowledged) in self.peers.items():
            previous = self.event_sent.get(address)
            if (acknowledged >= self.event_number
                    or (previous and previous[0] == acknowledged and now - previous[1] < EVENT_RETRY_INTERVAL)):
                continue
            events = tuple(islice((event for event in self.events if event[0] > acknowledged), MAX_EVENTS))
            payload = STREAM_ID.pack(self.stream) + _encode_snapshot((), events, now)
            self._send(RACE_EVENTS, nonce, events[-1][0], payload, address)
            self.event_sent[address] = acknowledged, now

    def _accept_race_events(self, body, sequence):
        if not self.stream or len(body) <= STREAM_ID.size or STREAM_ID.unpack_from(body)[0] != self.stream:
            return ()
        if sequence <= self.event_seen:
            # The prior ACK may have been lost. Prompt another ACK.
            self.event_duplicates += 1
            self.last_send = float("-inf")
            return ()
        decoded = _decode_snapshot(body[STREAM_ID.size:])
        if decoded is None:
            return ()
        actors, notices = decoded
        if actors or not notices or notices[-1][0] != sequence:
            return ()
        fresh = []
        for event in notices:
            number, kind, slot = event[:3]
            if number <= self.event_seen:
                continue
            self.event_gaps += number - self.event_seen - 1
            self.event_seen = number
            fresh.append(event)
            if kind == TIRE_PUNCTURE:
                self.tire_masks[slot] |= event[3]
            elif kind == BUSTED and slot == self.pending_busted:
                self.pending_busted = None
            elif kind in QUOTA_EVENTS:
                self.pending_cop_events.discard((kind, slot))
        self.last_send = float("-inf")
        return fresh

    def _accept_guest_pursuit(self, address, nonce, sequence, body, now):
        peer = self.peers.get(address)
        start = STREAM_ID.size + CLOCK.size
        if (not peer or peer[0] != nonce or len(body) <= start
                or STREAM_ID.unpack_from(body)[0] != self.stream):
            return
        captured, = CLOCK.unpack_from(body, STREAM_ID.size)
        if not isfinite(captured) or abs(now - captured) > 1.0:
            captured = now
        previous = self.guest_pursuit
        if previous is not None and now - previous[3] < SESSION_TIMEOUT:
            if previous[:2] != (address, nonce) or sequence <= previous[2]:
                return
        decoded = _decode_snapshot(body[start:])
        if decoded is None or decoded[1] or any(row[1] not in PURSUIT_ACTORS for row in decoded[0]):
            return
        same_sender = previous and previous[:2] == (address, nonce)
        if previous and not same_sender:
            self.guest_pursuit_buffer = PoseBuffer()
        steps = sequence - previous[2] if same_sender else 1
        self.guest_pursuit = address, nonce, sequence, now
        samples = self.guest_pursuit_buffer.samples
        if not samples or captured > samples[-1][0]:
            self.guest_pursuit_buffer.push(captured, now, decoded[0], steps)

    @staticmethod
    def _due(elapsed: float, settled: bool) -> bool:
        """A little early when the distant cars have just moved, else one frame later."""
        return elapsed >= SNAPSHOT_INTERVAL + (-0.006 if settled else 0.015)

    def _send_guest_pursuit(self, now, read_actors, captured, settled):
        if not self.stream or read_actors is None or not self._due(now - self.guest_pursuit_sent, settled):
            return
        poses = tuple(row for row in read_actors() if row[1] in PURSUIT_ACTORS)
        self.guest_pursuit_number += 1
        self.guest_pursuit_sent = now
        # In the host's time, as the host cannot know this PC's clock.
        payload = (STREAM_ID.pack(self.stream) + CLOCK.pack(max(0.0, self.pose_host_time(captured)))
                   + _encode_snapshot(poses, (), now))
        self._send(GUEST_PURSUIT, self.nonce, self.guest_pursuit_number, payload, self.host)

    def tick(self, now: float, read_actors=None, validate_tire_slot=None, guest_pursuit=False,
             captured: float | None = None, settled: bool = True) -> tuple[list, list]:
        """captured: the time of the world's last simulation step, for the poses read now.  settled: that step
        moved the distant cars too (the game does so in every other step)."""
        captured = now if captured is None else captured
        fresh = []
        latest = []
        if self.hosting:
            self.peers = {address: peer for address, peer in self.peers.items()
                          if now - peer[1] < SESSION_TIMEOUT}
            self.guest_radio_seen = {address: number for address, number in self.guest_radio_seen.items()
                                     if address in self.peers}
            self.event_sent = {address: sent for address, sent in self.event_sent.items()
                               if address in self.peers}
            self.peer_tire_slots = {address: owner for address, owner in self.peer_tire_slots.items()
                                    if address in self.peers}
            self.remote_chases = {address: row for address, row in self.remote_chases.items()
                                  if address in self.peers}
            self.skid_previous = {address: mark for address, mark in self.skid_previous.items()
                                  if address in self.peers}
            for key, (last_seen, _) in tuple(self.skid_builders.items()):
                if now - last_seen > SKID_IDLE:
                    self._finish_skid(key)
            self.wheel_fx_rx = {key: sequence for key, sequence in self.wheel_fx_rx.items()
                                if self.peers.get(key[0], (None,))[0] == key[1]}
            for opcode, nonce, ping, body, address in self._receive():
                if opcode == HELLO and len(body) == EVENT_ACK.size:
                    old = self.peers.get(address)
                    if any(peer[0] == nonce for other, peer in self.peers.items() if other != address):
                        continue                     # the same PC, over its other network too
                    if old is None and len(self.peers) >= 16:
                        continue
                    stream, acknowledged, tire_slot, wheels, skid_ack = EVENT_ACK.unpack(body)
                    if old is not None and old[0] != nonce:
                        self.peer_tire_slots.pop(address, None)
                        self.event_sent.pop(address, None)
                        self.guest_radio_seen.pop(address, None)
                        self.remote_chases.pop(address, None)
                        self.remote_calls.pop(address, None)
                        self.skid_previous.pop(address, None)
                    if stream == self.stream and skid_ack <= self.skid_number:
                        self.skid_previous[address] = max(skid_ack, self.skid_previous.get(address, 0))
                    previous = old[2] if old is not None and old[0] == nonce else 0
                    verified = acknowledged if stream == self.stream and acknowledged <= self.event_number else 0
                    self.peers[address] = nonce, now, max(verified, previous)
                    self._send(CLOCK_REPLY, nonce, ping, CLOCK.pack(now), address)
                    if stream == self.stream and wheels <= 15:
                        before = self.event_number
                        self._accept_peer_tires(address, nonce, tire_slot, wheels, validate_tire_slot, now)
                        if self.event_number > before:
                            fresh.append(self.events[-1])
                elif opcode == WHEEL_EFFECTS:
                    self._read_wheel_effects(address, nonce, ping, body, now)
                elif opcode == GUEST_PURSUIT and guest_pursuit:
                    self._accept_guest_pursuit(address, nonce, ping, body, now)
                elif opcode == GUEST_RADIO:
                    event = self._accept_guest_radio(address, nonce, ping, body, now)
                    if event is not None:
                        fresh.append(event)
                elif opcode == GUEST_COP_EVENT and len(body) == STREAM_ID.size + 2:
                    kind, target = body[-2:]
                    peer = self.peers.get(address)
                    if (peer and peer[0] == nonce and STREAM_ID.unpack_from(body)[0] == self.stream):
                        event = self.report_cop_event(kind, target, now)
                        if event is not None:
                            fresh.append(event)
                elif opcode == CHASES:
                    if self.peers.get(address, (None,))[0] == nonce:
                        self._accept_chases(address, ping, body, now)
                elif opcode == GUEST_BUSTED and len(body) == STREAM_ID.size + 1:
                    slot = body[-1]
                    peer = self.peers.get(address)
                    if (peer and peer[0] == nonce and STREAM_ID.unpack_from(body)[0] == self.stream
                            and slot < 8 and slot not in self.guest_reported):
                        self.guest_reported.add(slot)
                        self.note(BUSTED, slot)
                        fresh.append(self.events[-1])
            if not self.peers and now - self.beacon_sent >= PING_INTERVAL:
                self.beacon_sent = now
                for address in self.nearby:
                    self._send(BEACON, 0, 0, b"", address)
            if self.peers and self._due(now - self.last_send, settled):
                self.last_send = now
                self.sequence += 1
                actors = read_actors()[:MAX_ACTORS]
                actor_payload = _encode_snapshot(actors, (), now)
                for address, (nonce, _, acknowledged) in self.peers.items():
                    body = self._snapshot_for_peer(actor_payload, acknowledged, now, captured)
                    self._send(SNAPSHOT, nonce, self.sequence, body, address)
                    self._send_skid_history(address, nonce, self.skid_previous.get(address, 0))
            self._send_race_events(now)
            self._send_wheel_effects(now)
            self._send_chases(now)
            return latest, fresh

        for opcode, nonce, sequence, body, address in self._receive():
            if not self._heard_host(address, opcode, nonce, now):
                continue
            if opcode == CLOCK_REPLY and len(body) == CLOCK.size and sequence in self.clock_pings:
                self.clock_pings.remove(sequence)
                sent = sequence / 1_000_000_000
                round_trip = now - sent
                host_time, = CLOCK.unpack(body)
                if 0 <= round_trip <= 0.6 and isfinite(host_time):
                    self.clock_samples.append((now, round_trip, host_time - (sent + now) / 2))
                continue
            if opcode == WHEEL_EFFECTS:
                self._read_wheel_effects(address, nonce, sequence, body, now)
                continue
            if opcode == SKID_HISTORY:
                self._read_skid_history(sequence, body)
                continue
            if opcode == GUEST_RADIO_ACK:
                if (self.guest_radio_pending and sequence == self.guest_radio_pending[0][0]
                        and body == STREAM_ID.pack(self.stream)):
                    self.guest_radio_pending.popleft()
                    self.guest_radio_sent = float("-inf")
                continue
            if opcode == CHASES:
                self._accept_chases(address, sequence, body, now)
                continue
            if opcode == RACE_EVENTS:
                fresh.extend(self._accept_race_events(body, sequence))
                continue
            if opcode != SNAPSHOT:
                continue
            if sequence <= self.received:
                self.stale_packets += 1
                continue
            tires_start = STREAM_ID.size + CLOCK.size
            payload_start = tires_start + TIRE_BYTES
            if len(body) < payload_start:
                continue
            stream, = STREAM_ID.unpack_from(body)
            captured, = CLOCK.unpack_from(body, STREAM_ID.size)
            if not stream or not isfinite(captured) or captured < 0:
                continue
            if stream == self.stream and self.last_capture is not None and captured <= self.last_capture:
                continue
            decoded = _decode_snapshot(body[payload_start:])
            if decoded is None or decoded[1]:
                continue
            if self.stream != stream:
                if self.stream:
                    fresh.clear()
                    self.pending_tires = 0
                    self.pending_busted = None
                    self.pending_cop_events.clear()
                    self.clock_samples.clear()
                    self.guest_radio_pending.clear()
                self.stream = stream
                self.wheel_fx_rx.clear()
                self.remote_chases.clear()
                self.remote_cars.clear()
                self.remote_calls.clear()
                self.skid_seen = 0
                self.skid_tracks.clear()
                self.wheel_effects.clear()
                self.outgoing_wheel_effects.clear()
                self.event_seen = 0
                self.tire_masks = [0] * VEHICLE_SLOT_COUNT
                self.pose_buffer = PoseBuffer()
                self.last_send = float("-inf")
            for slot, mask in enumerate(mask for pair in body[tires_start:payload_start]
                                        for mask in (pair & 15, pair >> 4)):
                self.tire_masks[slot] |= mask
            steps = sequence - self.received if self.received else 1
            if steps <= 4096:
                self.skipped_sequences += steps - 1
            self.received = sequence
            self.snapshot_count += 1
            self.last_received = now
            self.last_capture = captured
            latest, _ = decoded
            self.pose_buffer.push(captured, now, latest, steps)
        if now - self.last_send >= PING_INTERVAL:
            self.last_send = now
            ping = round(now * 1_000_000_000)
            self.clock_pings.append(ping)
            hello = EVENT_ACK.pack(self.stream, self.event_seen, self.tire_slot, self.pending_tires, self.skid_seen)
            for address in self._hello_targets(now):
                self._send(HELLO, self.nonce, ping, hello, address)
            if self.stream and self.pending_busted is not None:
                payload = STREAM_ID.pack(self.stream) + bytes((self.pending_busted,))
                self._send(GUEST_BUSTED, self.nonce, 0, payload, self.host)
            if self.stream:
                for kind, target in sorted(self.pending_cop_events):
                    payload = STREAM_ID.pack(self.stream) + bytes((kind, target))
                    self._send(GUEST_COP_EVENT, self.nonce, 0, payload, self.host)
        self._send_guest_radio(now)
        if guest_pursuit:
            self._send_guest_pursuit(now, read_actors, captured, settled)
        self._send_wheel_effects(now)
        self._send_chases(now)
        return latest, fresh
