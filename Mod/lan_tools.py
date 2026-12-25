"""Local settings and report utilities for the portable HP2 LAN package."""

from configparser import ConfigParser, Error as ConfigError
import json
from pathlib import Path
import sys
from subprocess import Popen
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from zipfile import ZIP_DEFLATED, ZipFile

from lan_vehicle_sync import (BUSTED, PORT, PURSUIT, UNKNOWN_PLAYER, LanVehicleSync, hosts_of, key_mark, link_name,
                              load_settings, mod_version, own_addresses, settings_file)


PROBE_TRACK = b"HP2 portable connection check v1" + mod_version().encode()     # two versions do not pass
PROBE_PLAYER = 0


def latest_report(root: Path) -> Path | None:
    reports = (path for path in root.glob("lan-five-four-*.jsonl")
               if path.is_file() and not path.name.endswith(".crash.jsonl"))
    return max(reports, key=lambda path: (path.stat().st_mtime_ns, path.name), default=None)


def update_host(settings_path: Path, text: str) -> str:
    address = ", ".join(hosts_of(text))
    if not settings_path.is_file():
        raise ValueError("Lipsește HP2 LAN Sync.ini. Ia fișierul din același pachet ca gazda.")
    settings = ConfigParser(interpolation=None)
    with settings_path.open(encoding="utf-8-sig") as file:
        settings.read_file(file)
    if not settings.has_section("LAN"):
        raise ValueError("Lipsește secțiunea LAN din HP2 LAN Sync.ini.")
    settings["LAN"]["host"] = address
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=settings_path.parent,
                            prefix="hp2-lan-", suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
        settings.write(file)
    try:
        load_settings(temporary)
        temporary.replace(settings_path)
    finally:
        temporary.unlink(missing_ok=True)
    return address


def export_report(report: Path) -> Path:
    output = report.parent / "Rapoarte LAN"
    output.mkdir(exist_ok=True)
    archive = output / f"{report.stem}.zip"
    crash = report.with_suffix(".crash.jsonl")
    sources = (report, crash) if crash.is_file() else (report,)
    with NamedTemporaryFile(dir=output, prefix="hp2-raport-", suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
    try:
        with ZipFile(temporary, "w", ZIP_DEFLATED, strict_timestamps=False) as zipped:
            for source in sources:
                zipped.write(source, source.name)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    return archive


def reveal(path: Path) -> None:
    Popen(["explorer.exe", f"/select,{path}"])


def race_summary(path: Path) -> list[str]:
    revision = None
    races = 0
    current = []
    with path.open(encoding="utf-8-sig") as file:
        for line in file:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if "lan_mod_revision" in event:
                revision = event["lan_mod_revision"]
            if event.get("probe") == "vehicle_budget":
                races += 1
                current = []
            if races:
                current.append(event)
    lines = [f"Raport {path.name} (r{revision})" if revision else f"Raport {path.name}"]
    if not current:
        return lines + ["Sesiunea nu a înregistrat încă o cursă."]
    budget = current[0]
    client_state = budget.get("lan_client_state")
    client_slot = budget.get("lan_client_slot")
    if client_state == 8 and client_slot == -1:
        role = "Observer"
    elif isinstance(client_slot, int) and client_slot >= 0:
        role = f"pilot în slotul {client_slot + 1}"
    else:
        role = "rol neînregistrat"
    lines.append(f"Cursa {races}, {role}")
    grid = next((e for e in reversed(current) if e.get("probe") == "grid_complete"), None)
    if grid is None:
        return lines + ["Grila nu a fost finalizată în raport."]
    patrols = sum(e.get("probe") == "native_police_patrol_registered" for e in current)
    reserves = sum(e.get("probe") == "native_police_reserve_registered" for e in current)
    traffic = sum(e.get("probe") == "native_traffic_created" and e.get("traffic_entity_ready") is True
                  for e in current)
    bots = len(grid.get("netstats_bot_names") or ())
    lines.append(f"Boți {bots} · Patrule {patrols} · Rezerve {reserves} · Civile create {traffic}")
    status = next((e.get("status") for e in reversed(current) if e.get("probe") == "lan_sync_status"), None)
    if status:
        lines.append(f"Ultima stare afișată la Tab: {status}")
    quality = next((e for e in reversed(current) if e.get("probe") == "lan_sync_quality"), None)
    if quality:
        lines.append(
            f"Sincronizare · Eșantioane {quality['received_snapshots']}"
            f" · Secvențe sărite {quality['skipped_sequences']}"
            f" · Variație {quality['jitter_ms']} ms"
            f" · Întârziere de redare {quality['playback_delay_ms']} ms"
        )
        if "event_gaps" in quality:
            lines.append(f"Evenimente lipsă din istoricul primit {quality['event_gaps']}")
        if "event_seen" in quality:
            lines.append(f"Ultimul eveniment confirmat {quality['event_seen']}")
        if "event_duplicates" in quality:
            lines.append(f"Pachete de evenimente retransmise și ignorate {quality['event_duplicates']}")
    notices = [e.get("event") for e in current if e.get("probe") == "lan_sync_event" and e.get("event")]
    if notices:
        lines.append("Ultimele evenimente de poliție · " + " → ".join(notices[-6:]))
    if any(e.get("probe") == "lan_race_end_check" and e.get("deferred") for e in current):
        lines.append("Finalul a fost amânat pentru un pilot încă în cursă.")
    if any(e.get("probe") == "race_end_scheduled" for e in current):
        lines.append("Motorul a programat finalul cursei.")
    return lines


def connection_test(hosting: bool, settings: tuple[str, bytes], *,
                    timeout: float, port: int = PORT, found: dict | None = None) -> bool:
    # A distinct signature ensures the packets are ignored by real races.
    sync = LanVehicleSync(hosting, settings, (), PROBE_TRACK, port)
    try:
        deadline = monotonic() + timeout
        completed_at = None
        if hosting:
            sync.note(PURSUIT, UNKNOWN_PLAYER)
        while monotonic() < deadline:
            now = monotonic()
            _, events = sync.tick(now, tuple)
            if hosting:
                if completed_at is None and any(kind == BUSTED and player == PROBE_PLAYER
                                                for _, kind, player in events):
                    completed_at = now
                if completed_at is not None and now - completed_at >= 1.0:
                    return True
            else:
                for _, kind, player in events:
                    if kind == PURSUIT:
                        sync.note(BUSTED, PROBE_PLAYER)
                    if kind == BUSTED and player == PROBE_PLAYER:
                        return True
            sleep(0.025)
        return completed_at is not None
    finally:
        if found is not None:
            address = next(iter(sync.peers), None) if hosting else sync.host if sync.heard is not None else None
            found.update(problems=sync.problems, ping=sync.round_trip, over=address and link_name(address[0]))
        sync.close()


def test_link(root: Path, seconds: float = 60) -> int:
    """testeaza-conexiunea.bat: the same file on both PCs, each one knows from its own address what it is."""
    settings = load_settings(settings_file(root))
    if settings is None:
        print('Lipseste "HP2 LAN Sync.ini". Pe PC-ul gazda ruleaza setup-lan-host.bat si copiaza fisierul aici.')
        return 1
    print(f"Mod {mod_version()}   cheie {key_mark(settings[1])}   folder {root}")
    hosting = bool(set(hosts_of(settings[0])) & set(own_addresses()))
    print(f"Acesta e PC-ul {'gazda' if hosting else 'care intra la gazda'}. Porneste acelasi fisier si pe celalalt PC.")
    print(f"Caut celalalt PC, cel mult {seconds / 60:.0f} minute...", flush=True)
    found = {}
    if connection_test(hosting, settings, timeout=seconds, found=found):
        ping = "" if found["ping"] is None else f", ping {found['ping'] * 1000:.0f} ms"
        print(f"Gata: PC-urile se vad ({found['over']}{ping}).")
        print("Porneste jocul cu start-be-the-cop.bat din ACELASI folder. Mod si cheie trebuie sa fie la fel pe ambele PC-uri.")
        return 0
    if "other key" in found["problems"]:
        print('Pachetele ajung, dar cheia difera: copiaza "HP2 LAN Sync.ini" de pe gazda pe celalalt PC.')
    elif found["problems"]:
        print("Pachetele ajung, dar mod-ul difera: ruleaza actualizeaza-mod.bat pe ambele PC-uri.")
    else:
        print("Nu a ajuns nimic. Pe ambele PC-uri: Radmin pornit in aceeasi retea (sau acelasi router), jocul inchis,")
        print("permite-firewall.bat rulat o data, apoi incearca din nou.")
    return 1


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    if sys.argv[1:2] == ["test"]:
        try:
            raise SystemExit(test_link(root, *map(float, sys.argv[2:3])))
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from None
        except KeyboardInterrupt:
            raise SystemExit(1) from None
    settings_path = settings_file(root)
    actions = (
        "Schimbă adresa gazdei",
        "Arată ultimul raport în Explorer",
        "Pregătește ZIP cu ultimul raport",
        "Rezumatul ultimei curse",
        "Testează legătura LAN",
    )
    while True:
        print("\nNFS HP2 LAN")
        try:
            current = load_settings(settings_path)
            print(f"Gazdă {current[0]} pe UDP {PORT}" if current else "Sincronizare neconfigurată")
        except ValueError as error:
            print(error)
        for index, label in enumerate(actions, 1):
            print(f"{index}. {label}")
        print("0. Ieșire")
        try:
            choice = input("> ").strip()
            if choice == "0":
                return
            if choice == "1":
                address = input("Adresa IPv4 a gazdei (Enter pentru anulare) > ").strip()
                if address:
                    print(f"Gazdă salvată: {update_host(settings_path, address)}")
                continue
            if choice == "5":
                settings = load_settings(settings_path)
                if settings is None:
                    print("Lipsește HP2 LAN Sync.ini.")
                    continue
                role = input("1. Gazdă  2. Client  (Enter pentru anulare) > ").strip()
                if role not in ("1", "2"):
                    continue
                hosting = role == "1"
                seconds = 30 if hosting else 8
                print(f"Test UDP {PORT}, până la {seconds} secunde. Ctrl+C pentru oprire.", flush=True)
                if connection_test(hosting, settings, timeout=seconds):
                    print("Confirmat: pachetele au circulat în ambele direcții.")
                else:
                    print("Testul a expirat fără confirmare. Verifică dacă utilitarul rulează pe ambele PC-uri.")
                continue
            if choice not in ("2", "3", "4"):
                print("Alege o opțiune din listă.")
                continue
            report = latest_report(root)
            if report is None:
                print("Nu am găsit încă un raport. Apare după pornirea modului.")
                continue
            if choice == "4":
                print("\n".join(race_summary(report)))
                continue
            selected = report if choice == "2" else export_report(report)
            print(selected)
            reveal(selected)
        except (EOFError, KeyboardInterrupt):
            return
        except (OSError, ValueError, ConfigError) as error:
            print(error)


if __name__ == "__main__":
    main()
