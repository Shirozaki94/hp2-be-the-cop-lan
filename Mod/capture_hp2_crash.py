"""Launch the isolated HP2 test and record access violations locally."""

import argparse
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime
import json
from pathlib import Path
from struct import unpack, unpack_from
import subprocess
from time import perf_counter


EXCEPTION = 1
CREATE_PROCESS = 3
EXIT_PROCESS = 5
LOAD_DLL = 6
CRASH_EXCEPTIONS = {0xC0000005, 0xC0000094}  # Access violation and integer division by zero.
BREAKPOINTS = {0x80000003, 0x4000001F}  # Native and WOW64 breakpoints.
DBG_CONTINUE = 0x10002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001


class ExceptionRecord(C.Structure):
    _fields_ = [
        ("code", W.DWORD), ("flags", W.DWORD), ("next", C.c_void_p),
        ("address", C.c_void_p), ("parameter_count", W.DWORD),
        ("parameters", C.c_size_t * 15),
    ]


class ExceptionEvent(C.Structure):
    _fields_ = [("record", ExceptionRecord), ("first_chance", W.DWORD)]


class EventData(C.Union):
    _fields_ = [("exception", ExceptionEvent), ("handles", W.HANDLE * 4)]


class DebugEvent(C.Structure):
    _fields_ = [("code", W.DWORD), ("pid", W.DWORD), ("tid", W.DWORD), ("data", EventData)]


class Wow64Context(C.Structure):
    _fields_ = (
        [("flags", W.DWORD), ("debug_registers", W.DWORD * 6), ("float_save", C.c_byte * 112)]
        + [(name, W.DWORD) for name in
           ("gs", "fs", "es", "ds", "edi", "esi", "ebx", "edx", "ecx", "eax",
            "ebp", "eip", "cs", "eflags", "esp", "ss")]
        + [("extended_registers", C.c_byte * 512)]
    )


def _api(name, result, *parameters):
    function = getattr(C.WinDLL("kernel32", use_last_error=True), name)
    function.argtypes = parameters
    function.restype = result
    return function


wait = _api("WaitForDebugEventEx", W.BOOL, C.POINTER(DebugEvent), W.DWORD)
resume = _api("ContinueDebugEvent", W.BOOL, W.DWORD, W.DWORD, W.DWORD)
detach = _api("DebugActiveProcessStop", W.BOOL, W.DWORD)
kill_on_exit = _api("DebugSetProcessKillOnExit", W.BOOL, W.BOOL)
close = _api("CloseHandle", W.BOOL, W.HANDLE)
open_thread = _api("OpenThread", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
get_context = _api("Wow64GetThreadContext", W.BOOL, W.HANDLE, C.POINTER(Wow64Context))
read_process = _api("ReadProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, C.c_void_p,
                    C.c_size_t, C.POINTER(C.c_size_t))


class PowerThrottling(C.Structure):
    _fields_ = [("version", W.DWORD), ("control", W.DWORD), ("state", W.DWORD)]


def full_speed() -> str:
    """Windows 11 may put a program behind a full-screen game on the slow cores, and the game waits for this one at
    every stop. Ask for the opposite. The mod only runs while the game stands still, so it takes nothing from it."""
    try:
        this = _api("GetCurrentProcess", W.HANDLE)()
        throttling = PowerThrottling(1, 1 | 4, 0)          # execution speed and timer resolution: not reduced
        fast = _api("SetProcessInformation", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD)(
            this, 4, C.byref(throttling), C.sizeof(throttling))
        first = _api("SetPriorityClass", W.BOOL, W.HANDLE, W.DWORD)(this, 0x80)
        return f"{'full speed' if fast else 'speed not set'}, {'high priority' if first else 'priority not set'}"
    except (AttributeError, OSError) as error:             # before Windows 10 1709
        return f"not set: {error}"


def require(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


class PageCache:
    """The game's memory during one stop. Its threads stand still then, so a page has to be read only once."""

    def __init__(self):
        self.on = False
        self.pages = {}
        self.reads = 0
        self.read_seconds = self.write_seconds = 0.0
        self.writes = 0

    def start(self) -> None:
        self.pages.clear()
        self.on = True

    def stop(self) -> None:
        self.on = False
        self.pages.clear()

    def page(self, process_handle: int, start: int):
        """The page as a bytearray, None where it cannot be read whole."""
        if start not in self.pages:
            self.reads += 1
            data = C.create_string_buffer(PAGE)
            begun = perf_counter()
            whole = read_process(process_handle, start, data, PAGE, None)
            self.read_seconds += perf_counter() - begun
            self.pages[start] = bytearray(data.raw) if whole else None
        return self.pages[start]

    def wrote(self, address: int, data: bytes) -> None:
        """Keep the pages true after a write of the mod's own."""
        start = address & -PAGE
        if address + len(data) <= start + PAGE:
            page = self.pages.get(start)
            if page is not None:
                page[address - start:address - start + len(data)] = data
        else:
            for start in range(start, address + len(data), PAGE):
                self.pages.pop(start, None)


PAGE = 0x1000
memory = PageCache()


def read_words(process_handle: int, address: int, count: int) -> tuple[int, ...] | None:
    if not address:
        return None
    if memory.on:
        start = address & -PAGE
        if address + 4 * count <= start + PAGE:
            page = memory.page(process_handle, start)
            if page is not None:
                return unpack_from(f"<{count}I", page, address - start)
    data = C.create_string_buffer(4 * count)
    begun = perf_counter()
    done = read_process(process_handle, address, data, len(data), None)
    memory.reads += 1
    memory.read_seconds += perf_counter() - begun
    if not done:
        return None
    return unpack(f"<{count}I", data.raw)


def describe_exception(event: DebugEvent, process_handle: int,
                              image_base: int, image_size: int) -> dict:
    exception = event.data.exception
    record = exception.record
    info = {
        "exception": f"0x{record.code:08X}",
        "address": f"0x{record.address or 0:08X}",
        "image_base": f"0x{image_base:08X}",
        "first_chance": bool(exception.first_chance),
        "parameters": [f"0x{value:08X}" for value in record.parameters[:record.parameter_count]],
    }
    context = Wow64Context()
    context.flags = 0x10003  # WOW64_CONTEXT_CONTROL | WOW64_CONTEXT_INTEGER
    handle = require(open_thread(0x0008, False, event.tid))
    try:
        require(get_context(handle, C.byref(context)))
    finally:
        close(handle)
    info["registers"] = {name: f"0x{getattr(context, name):08X}" for name in
                         ("eip", "esp", "ebp", "eax", "ebx", "ecx", "edx", "esi", "edi")}
    frame = context.ebp
    callers = []
    for _ in range(12):
        if not context.esp <= frame <= context.esp + 0x10000:
            break
        words = read_words(process_handle, frame, 2)
        if words is None:
            break
        following, caller = words
        if image_base <= caller < image_base + image_size:
            callers.append(f"0x{caller:08X}")
        if following <= frame:
            break
        frame = following
    info["return_addresses_in_game"] = callers
    if record.address == image_base + 0x1C469F and callers[:1] == [
        f"0x{image_base + 0x14F78F:08X}"
    ]:
        # The comparator's frame preserves the property iterator in ESI and the
        # model pointer in EBP from its caller in version 242.
        saved = read_words(process_handle, context.ebp - 8, 4)
        if saved is not None:
            entry, _, model, _ = saved
            descriptor = read_words(process_handle, model, 2)
            fields = read_words(process_handle, entry, 4)
            if descriptor is not None and fields is not None:
                table, count = descriptor
                first_names = []
                if 0 < count <= 32:
                    for index in range(count):
                        name, = read_words(process_handle, table + index * 16, 1) or (0,)
                        first_names.append(f"0x{name:08X}")
                info["track_property_search"] = {
                    "model_pointer": f"0x{model:08X}", "table_pointer": f"0x{table:08X}",
                    "entry_pointer": f"0x{entry:08X}", "property_count": count,
                    "entry_words": [f"0x{value:08X}" for value in fields],
                    "name_pointers": first_names,
                    "parent_return_address": f"0x{(read_words(process_handle, context.ebp + 36, 1) or (0,))[0]:08X}",
                }
    return info


def capture(exe: Path, arguments: tuple[str, ...], report: Path, observer=None) -> int:
    # PE32 SizeOfImage at optional-header offset 0x38.
    with exe.open("rb") as file:
        file.seek(0x3C)
        pe_offset, = unpack("<I", file.read(4))
        file.seek(pe_offset + 24)
        if file.read(2) != b"\x0b\x01":
            raise ValueError("the diagnostic launcher expects a 32-bit Windows executable")
        file.seek(pe_offset + 24 + 0x38)
        image_size, = unpack("<I", file.read(4))
    process = subprocess.Popen([str(exe), *arguments], cwd=exe.parent, creationflags=0x2)
    live = True
    image_base = process_handle = 0
    seen = set()
    try:
        require(kill_on_exit(False))
        event = DebugEvent()
        while True:
            require(wait(C.byref(event), 0xFFFFFFFF))
            code = event.code
            status = DBG_CONTINUE
            is_crash = False
            if code == EXCEPTION:
                status_code = event.data.exception.record.code
                is_crash = status_code in CRASH_EXCEPTIONS
                if status_code not in BREAKPOINTS:
                    status = DBG_EXCEPTION_NOT_HANDLED
            try:
                if code in (CREATE_PROCESS, LOAD_DLL) and event.data.handles[0]:
                    close(event.data.handles[0])
                if code == CREATE_PROCESS:
                    process_handle = event.data.handles[1]
                    image_base = event.data.handles[3]
                if observer is not None:
                    observer.observe(event, process_handle, image_base)
                # HP2 has an access violation that its own handler recovers from at
                # startup. Keep listening for the later route-loading exception.
                exception = event.data.exception
                key = (exception.record.address, exception.first_chance)
                if is_crash and key not in seen:
                    seen.add(key)
                    try:
                        info = describe_exception(event, process_handle, image_base, image_size)
                    except OSError as error:
                        fault = event.data.exception.record
                        info = {"exception": f"0x{fault.code:08X}",
                                "address": f"0x{fault.address or 0:08X}",
                                "register_error": str(error)}
                    with report.open("a", encoding="utf-8") as file:
                        json.dump(info, file)
                        file.write("\n")
                    print(f"Raport salvat: {report}", flush=True)
            finally:
                require(resume(event.pid, event.tid, status))
            if code == EXIT_PROCESS:
                live = False
                return process.wait()
    finally:
        if live:
            try:
                if observer is not None:
                    observer.restore(process_handle)
            finally:
                detach(process.pid)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, help="path to HP2RampTest.exe inside the test copy")
    args = parser.parse_args()
    game = args.game.resolve()
    if game.name.casefold() != "hp2ramptest.exe":
        parser.error("select the HP2RampTest.exe test executable")
    report = game.with_name(f"hp2-crash-{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl")
    print(f"Urmaresc proba de joc. Raport: {report}", flush=True)
    try:
        raise SystemExit(capture(game, ("+nomovie",), report))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
