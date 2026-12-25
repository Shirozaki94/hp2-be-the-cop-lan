"""Send the race logs of the second PC to the host over the LAN (upload-log.bat, download-log.bat).

No account and nothing on the internet: the PCs prove to each other that they have the key of
"HP2 LAN Sync.ini". The order in which the two are started does not matter.
"""

from hashlib import sha256
from hmac import compare_digest, digest
from io import BytesIO
from ipaddress import IPv4Address
from itertools import cycle
from pathlib import Path
import re
from secrets import token_bytes
from socket import AF_INET, SOCK_DGRAM, SOCK_STREAM, create_connection, socket
from struct import Struct
import sys
from time import monotonic, sleep, time
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from lan_vehicle_sync import PORT, allowed_peer, hosts_of, load_settings, settings_file

HELLO = b"HP2LOG1\n"
SIZE = Struct(">Q")
MAC = sha256().digest_size
NAME = re.compile(r"lan-five-four-[0-9-]{10,40}(\.crash)?\.jsonl")
MOST_BYTES = 200 * 1024 * 1024
NEWEST, DAYS = 40, 14
WAIT_SECONDS = 600


def sign(key: bytes, *parts: bytes) -> bytes:
    return digest(key, b"".join(parts), "sha256")


def receive(link, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        part = link.recv(min(size - len(data), 1 << 16))
        if not part:
            raise ConnectionError("legatura s-a intrerupt")
        data += part
    return bytes(data)


def recent_logs(folder: Path) -> list[Path]:
    limit = time() - DAYS * 86400
    logs = [path for path in folder.glob("lan-five-four-*.jsonl")
            if NAME.fullmatch(path.name) and path.is_file() and path.stat().st_mtime >= limit]
    return sorted(logs, key=lambda path: path.stat().st_mtime)[-NEWEST:]


def pack_logs(logs: list[Path]) -> bytes:
    memory = BytesIO()
    with ZipFile(memory, "w", ZIP_DEFLATED, strict_timestamps=False) as archive:
        for path in logs:
            archive.write(path, path.name)
    return memory.getvalue()


def unpack_logs(blob: bytes, folder: Path) -> list[str]:
    """Only files named like a log, only into this folder."""
    folder.mkdir(parents=True, exist_ok=True)
    names, total = [], 0
    with ZipFile(BytesIO(blob)) as archive:
        for entry in archive.infolist():
            total += entry.file_size
            if not NAME.fullmatch(entry.filename) or total > MOST_BYTES:
                raise ValueError("continut neasteptat")
        for entry in archive.infolist():
            (folder / entry.filename).write_bytes(archive.read(entry))
            names.append(entry.filename)
    return names


def give(link, key: bytes, blob: bytes) -> bool:
    if receive(link, len(HELLO)) != HELLO:
        raise ConnectionError("raspuns necunoscut")
    theirs, ours = receive(link, 32), token_bytes(32)
    link.sendall(ours + sign(key, b"give", theirs, ours))
    if not compare_digest(receive(link, MAC), sign(key, b"take", theirs, ours)):
        raise PermissionError
    size = SIZE.pack(len(blob))
    link.sendall(size + sign(key, b"logs", theirs, ours, size, blob) + blob)
    return compare_digest(receive(link, MAC), sign(key, b"done", theirs, ours))


def take(link, key: bytes, folder: Path) -> list[str]:
    ours = token_bytes(32)
    link.sendall(HELLO + ours)
    theirs = receive(link, 32)
    if not compare_digest(receive(link, MAC), sign(key, b"give", ours, theirs)):
        raise PermissionError
    link.sendall(sign(key, b"take", ours, theirs))
    size = receive(link, SIZE.size)
    count, = SIZE.unpack(size)
    if count > MOST_BYTES:
        raise ValueError("prea mare")
    mac = receive(link, MAC)
    blob = receive(link, count)
    if not compare_digest(mac, sign(key, b"logs", ours, theirs, size, blob)):
        raise PermissionError
    names = unpack_logs(blob, folder)
    link.sendall(sign(key, b"done", ours, theirs))
    return names


def this_pc(host: str) -> bool:
    with socket(AF_INET, SOCK_DGRAM) as probe:
        try:
            probe.connect((host, 1))
            return probe.getsockname()[0] == host
        except OSError:
            return False


OTHER_KEY = 'Cheia difera: copiaza "HP2 LAN Sync.ini" de pe PC pe laptop.'


def upload(root: Path, settings, port: int = PORT, wait: float = WAIT_SECONDS) -> int:
    host, key = settings
    logs = recent_logs(root / "logs")
    if not logs:
        print("Nu am gasit loguri in folderul logs. Joaca intai o cursa.")
        return 1
    blob = pack_logs(logs)
    print(f"Trimit {len(logs)} fisiere ({len(blob) / 1024:.0f} KB) la {host}.")
    print("Pe PC porneste download-log.bat. Astept...", flush=True)
    deadline = monotonic() + wait
    addresses = cycle(hosts_of(host))
    while monotonic() < deadline:
        try:
            with create_connection((next(addresses), port), timeout=5) as link:
                link.settimeout(60)
                if give(link, key, blob):
                    print("Gata. Logurile sunt pe PC.")
                    return 0
        except PermissionError:
            print(OTHER_KEY)
            return 1
        except OSError:
            pass
        sleep(min(2.0, max(0.0, deadline - monotonic())))
    print("PC-ul nu a raspuns. Verifica sa ruleze download-log.bat si ca Windows Firewall permite Python "
          "pe retele private.")
    return 1


def download(root: Path, settings, port: int = PORT, wait: float = WAIT_SECONDS) -> int:
    _, key = settings
    folder = root / "logs" / "laptop"
    with socket(AF_INET, SOCK_STREAM) as server:
        server.bind(("", port))                    # over the router or over Radmin
        server.listen(1)
        print("Pe laptop porneste upload-log.bat. Astept...", flush=True)
        deadline = monotonic() + wait
        while (left := deadline - monotonic()) > 0:
            server.settimeout(left)
            try:
                link, address = server.accept()
            except TimeoutError:
                break
            with link:
                if not allowed_peer(IPv4Address(address[0])):
                    continue
                link.settimeout(60)
                try:
                    names = take(link, key, folder)
                except PermissionError:
                    print(OTHER_KEY)
                    continue
                except (OSError, ValueError, BadZipFile) as error:
                    print(f"Nu a mers: {error}. Mai astept.")
                    continue
            print(f"Gata: {len(names)} fisiere in {folder}")
            print(f"Cel mai nou: {max(names)}")
            return 0
    print("Nu a venit nimic de la laptop.")
    return 1


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    try:
        settings = load_settings(settings_file(root))
    except ValueError as error:
        print(error)
        return 1
    if settings is None:
        print('Lipseste "HP2 LAN Sync.ini". Pe PC ruleaza setup-lan-host.bat si copiaza fisierul pe laptop.')
        return 1
    here = any(this_pc(host) for host in hosts_of(settings[0]))
    if sys.argv[1:] == ["upload"]:
        if here:
            print("Acesta e PC-ul gazda: aici se ruleaza download-log.bat, iar upload-log.bat pe laptop.")
            return 1
        return upload(root, settings)
    if not here:
        print(f"Aici nu e gazda ({settings[0]}): download-log.bat se ruleaza pe PC, iar aici upload-log.bat.")
        return 1
    try:
        return download(root, settings)
    except OSError as error:
        print(f"Nu pot asculta pe {settings[0]}: {error}")
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(1)
