"""Run the mod's code patches on the game's own code in an x86 emulator, without starting the game.

    pip install unicorn pefile
    python tools/emulate_patches.py Joc/HP2RampTest.exe

Stock and patched behaviour of: backup car pick (VA 0x4AB6C0), radio number of an AI cop (VA 0x524BE0,
0x5261F0), units and drivers of the other PC (VA 0x4ABF14, 0x4ABF74, 0x4AAC3F), wanted speed of a damaged AI racer (VA 0x4A5140), spike test (VA 0x4C2FC0),
arrest bar (VA 0x453A55, 0x453B0C), helicopter flown by another PC (VA 0x4B4370, 0x4B1A60, 0x4B2550, 0x4B1C60),
map icons (VA 0x4742EC, 0x4742FC, 0x47430F), siren of a remote police driver (VA 0x51B29F),
spikes for AI racers (VA 0x4A5075), paint of the AI racers (VA 0x4C9ED7),
a driver's roadblock call (VA 0x4C24BF).
"""
import hashlib
import struct
import sys
from pathlib import Path

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc
from unicorn.x86_const import (UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDI,
                               UC_X86_REG_EDX, UC_X86_REG_EFLAGS, UC_X86_REG_EIP, UC_X86_REG_ESI, UC_X86_REG_ESP)

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "Mod")]
try:
    import test_be_the_cop as host         # stands in for the Windows API elsewhere
    tr = host.tr
except ImportError:
    import trace_hp2_race_setup as tr

BASE = 0x400000
END, STUB = 0x10180000, 0x10180100
PAGE, MANAGER, ENTRY, STACK, GAME, SPEECH, PLAYERS, VTABLE = (0x10000000 + i * 0x10000 for i in range(8))
DRIVE, CONTROLLER, ACTOR, TYPE, STRIP = 0x10190000, 0x10110000, 0x10120000, 0x10130000, 0x10150000


def unit(index: int) -> int:
    return 0x10100000 + index * 0x1000


class Emulator:
    def __init__(self, path: Path):
        image = pefile.PE(str(path), fast_load=True)
        self.uc = Uc(UC_ARCH_X86, UC_MODE_32)
        self.uc.mem_map(BASE, (image.OPTIONAL_HEADER.SizeOfImage + 0xFFFF) & ~0xFFF)
        for section in image.sections:
            data = section.get_data()[:max(section.Misc_VirtualSize, 1)]
            self.uc.mem_write(BASE + section.VirtualAddress, data or b"\0")
        self.uc.mem_map(0x10000000, 0x200000)
        self.uc.mem_map(0, 0x1000)                 # fs:[0], the exception chain
        self.write(STUB, b"\xc2\x04\x00")
        self.put(VTABLE, *([STUB] * 64))
        self.code, self.jumps = tr.cop_units_code(PAGE + 0x100, BASE, PAGE)

    def write(self, address, data):
        self.uc.mem_write(address, bytes(data))
        self.uc.ctl_flush_tb()

    def put(self, address, *words):
        self.write(address, struct.pack(f"<{len(words)}I", *(w & 0xFFFFFFFF for w in words)))

    def get(self, address):
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def expect(self, rva, original):
        assert bytes(self.uc.mem_read(BASE + rva, len(original))) == original, f"other code at RVA {rva:#x}"

    def call(self, rva, this, *args):
        """thiscall that has to give back the stack and the saved registers."""
        self.put(STACK + 0x8000, END, *args)
        saved = {UC_X86_REG_EBX: 1, UC_X86_REG_ESI: 2, UC_X86_REG_EDI: 3, UC_X86_REG_EBP: 4}
        for register, value in saved.items():
            self.uc.reg_write(register, value)
        self.uc.reg_write(UC_X86_REG_ESP, STACK + 0x8000)
        self.uc.reg_write(UC_X86_REG_ECX, this)
        self.uc.emu_start(BASE + rva, END, count=20000)
        assert self.uc.reg_read(UC_X86_REG_EIP) == END
        assert self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8004 + 4 * len(args)
        assert all(self.uc.reg_read(register) == value for register, value in saved.items())
        return self.uc.reg_read(UC_X86_REG_EAX)

    # Units 0 and 1 are the AI cops, 2 to 4 the backup cars, 9 the police driver.
    def scene(self, leader, busy=()):
        self.put(MANAGER, *(unit(i) for i in range(5)))
        self.write(MANAGER + 0x50, struct.pack("<HH", 5, 4))
        for i in range(10):
            car = unit(i)
            self.write(car, bytes(0x400))
            self.put(car, VTABLE, car + 0x300)
            self.put(car + 0x304, 0x20, 0x20, 0x20, 0x20)
            self.put(car + 0x24, VTABLE)
            self.put(car + 0x234, i)
            self.put(car + 0x23C, 3 if i in busy else 0)
        self.write(ENTRY, bytes(0x80))
        self.put(ENTRY + 0x1C, leader)
        self.put(ENTRY + 0x28, 1)

    def backup(self, leader, busy=()):
        self.scene(leader, busy)
        taken = self.call(tr.COP_BACKUP, MANAGER, ENTRY, 7) & 0xFF
        return (self.get(ENTRY + 0x20) - unit(0)) // 0x1000 if taken else None

    def voice(self, leader):
        self.scene(leader)
        value = self.call(0x1261F0, SPEECH, ENTRY)
        return value - (1 << 32) if value >> 31 else value

    def channel(self, index):
        self.put(SPEECH + 0x40, -1, -1, -1)
        self.call(tr.COP_CHANNEL, SPEECH, 1, index)
        return self.get(SPEECH + 0x44)

    def wanted_speed(self, controller, speed, table):
        self.put(DRIVE, len(table))
        for i, (owner, share) in enumerate(table):
            self.write(DRIVE + 0x10 + 8 * i, struct.pack("<If", owner, share))
        self.uc.reg_write(UC_X86_REG_EBP, STACK)
        self.uc.reg_write(UC_X86_REG_ESI, controller)
        self.write(STACK + 8, struct.pack("<f", speed))
        self.uc.emu_start(DRIVE + 0x800, BASE + tr.AI_DRIVE_NEXT, count=200)
        return round(struct.unpack("<f", struct.pack("<I", self.uc.reg_read(UC_X86_REG_EDX)))[0], 2)

    def site(self, rva, size, **registers):
        """Run one patched instruction in place."""
        names = {"eax": UC_X86_REG_EAX, "ecx": UC_X86_REG_ECX, "esi": UC_X86_REG_ESI, "edi": UC_X86_REG_EDI}
        self.uc.reg_write(UC_X86_REG_ESP, STACK + 0x8000)
        for name, value in registers.items():
            self.uc.reg_write(names[name], value)
        self.uc.emu_start(BASE + rva, BASE + rva + size, count=100)
        assert self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8000
        return self.uc

    def idle(self, rva, car):
        """Whether the pick at rva takes this car; ecx is the game's loop counter."""
        uc = self.site(rva, 7, esi=car, ecx=0x77)
        assert uc.reg_read(UC_X86_REG_ECX) == 0x77
        return bool(uc.reg_read(UC_X86_REG_EFLAGS) & 0x40)

    def state(self, rva, car):
        uc = self.site(rva, 6, edi=car, ecx=0x77)
        assert uc.reg_read(UC_X86_REG_ECX) == 0x77
        return uc.reg_read(UC_X86_REG_EDX)

    def refused(self, suspect):
        return self.site(tr.PURSUIT_REFUSE, 6, eax=suspect, esi=suspect).reg_read(UC_X86_REG_ECX) & 0xFF

    def flat_tyres(self, pursuit, everyone):
        self.write(BASE + tr.SPIKE_IMMUNE, tr.SPIKE_ALL_CODE if everyone else tr.SPIKE_IMMUNE_CODE)
        self.write(CONTROLLER, bytes(0x400))
        self.write(ACTOR, bytes(0x2000))
        self.put(CONTROLLER + 4, TYPE)
        self.put(TYPE, 0, 0x20, 0x20, 0x20, 0x20)
        self.put(CONTROLLER + 0x24, VTABLE + 0x200)
        self.put(CONTROLLER + 0x2C, pursuit)
        self.put(CONTROLLER + 0xD4, 1)
        self.put(CONTROLLER + 0x170, ACTOR)
        self.put(ACTOR + 0x6E8, ACTOR + 0x100)
        self.put(STRIP + 0xD4, 1)
        self.put(CONTROLLER + 0xC, STRIP)
        self.call(0x0C2FC0, CONTROLLER)
        return self.get(ACTOR + tr.FLAT_TYRES) & 0x0F


    def strip(self, x, z, *, linked=1, step=None):
        """Wheels (one bit each) of a car at (x, z) that a spike strip at the origin bursts: the game's own test."""
        actor, body, strip, strip_body, info, table, control = (0x101A0000 + i * 0x4000 for i in range(7))
        level = (1, 0, 0, 0, 1, 0, 0, 0, 1)

        def floats(address, *values):
            self.write(address, struct.pack(f"<{len(values)}f", *values))
        self.write(actor, bytes(0x1C000))
        self.put(strip + 4, info)
        self.put(info, 0, 0x20, 0x20, 0x20, 0x20)
        self.put(strip + 0x24, table)
        self.write(table + 0x100, b"\xb8" + struct.pack("<I", strip_body) + b"\xc3")
        self.write(table + 0x110, b"\xb8\x08\x00\x00\x00\xc3")            # kind 8: a strip
        self.write(table + 0x120, b"\x33\xc0\xc3")                         # kind 0: an AI racer
        self.put(table, *([table + 0x110] + [table + 0x100] * 2))
        self.put(table + 0x40, table + 0x120)
        self.write(strip + 0xD4, b"\1")
        self.write(strip + 0xE8, b"\1")
        self.put(strip + 0x11C, linked)
        floats(strip_body + 0x78, 3.0, 0.1, 0.4, 3.1)
        self.write(control + 0xD4, b"\1")
        self.put(control + 0x170, actor)
        self.put(actor + 0x6E8, body)
        floats(body + 0x2A8, x, 0, z)
        for matrix in (strip_body + 0x48, strip_body + 0x2B4, body + 0x48, body + 0x2B4, actor + 0x178):
            floats(matrix, *level)
        floats(actor + 0xC58, 0.25, 0.6, 0.6)
        for index, (side, along) in enumerate(((-0.8, 1.3), (0.8, 1.3), (-0.8, -1.3), (0.8, -1.3))):
            self.write(actor + 0x89C + 0x128 * index, b"\1")
            floats(actor + 0x8B0 + 0x128 * index, side, -0.3, along)
        if step is None:
            return self.call(0x0C7430, strip, control)
        # The think call (VA 0x4A5075) of a controller of this class with the strip in its nearby list.
        self.put(control, step, info)
        self.put(control + 8, 1, strip)
        self.put(control + 0x24, table + 0x40)
        self.write(0x519020, b"\xc3")                       # sound
        self.write(0x4C3990, b"\xc2\x04\x00")              # the racer's own step
        self.put(STACK + 0x8000, 0x1234)
        for register, value in ((UC_X86_REG_ESP, STACK + 0x8000), (UC_X86_REG_ECX, control), (UC_X86_REG_EDX, step),
                                (UC_X86_REG_ESI, 0x77)):
            self.uc.reg_write(register, value)
        self.uc.emu_start(0x4A5075, 0x4A507B, count=20000)
        assert self.uc.reg_read(UC_X86_REG_EIP) == 0x4A507B and self.uc.reg_read(UC_X86_REG_ESI) == 0x77
        assert self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8004
        return self.get(actor + tr.FLAT_TYRES) & 0x0F

    def roadblock_call(self, kind):
        """The kind of roadblock a driver's call gives when the game drew this one (VA 0x4C24BF)."""
        cop = 0x101A0000
        self.uc.reg_write(UC_X86_REG_ESP, STACK + 0x8000)
        self.uc.reg_write(UC_X86_REG_EDI, cop)
        self.uc.reg_write(UC_X86_REG_EDX, kind)
        self.uc.emu_start(0x4C24BF, 0x4C24C5, count=60)
        assert self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8000 and self.uc.reg_read(UC_X86_REG_EIP) == 0x4C24C5
        assert self.uc.reg_read(UC_X86_REG_EDX) == self.get(cop + 0x24C)          # the radio line follows it
        return self.get(cop + 0x24C)

    def race_type(self, track, *picks):
        """(type shown, can be changed, laps) after the options dialog's paint, for each type picked in turn."""
        dialog, tracks, types, laps, most = (0x101A0000 + i * 0x200 for i in range(5))
        for rva, code in ((tr.TOGGLE_VALUE, "8b4118c3"), (tr.TOGGLE_SET_VALUE, "8b442404894118c20400"),
                          (tr.GUI_ENABLE, "8b44240489411cc20400")):
            self.write(BASE + rva, bytes.fromhex(code))
        self.put(dialog + 0x148, most)
        self.put(tracks + 0x18, track)
        self.put(laps + 0x18, 3)
        self.put(most + 0x18, 6)
        shown = []
        for pick in picks:
            self.put(types + 0x18, pick)
            for register, value in ((UC_X86_REG_ESP, STACK + 0x8000), (UC_X86_REG_ESI, dialog), (UC_X86_REG_ECX, tracks),
                                    (UC_X86_REG_EDI, types), (UC_X86_REG_EBX, laps)):
                self.uc.reg_write(register, value)
            self.uc.emu_start(0x48495B, 0x4849EB, count=2000)
            assert self.uc.reg_read(UC_X86_REG_EIP) == 0x4849EB and self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8000
            assert (self.uc.reg_read(UC_X86_REG_ESI), self.uc.reg_read(UC_X86_REG_EDI),
                    self.uc.reg_read(UC_X86_REG_EBX)) == (dialog, types, laps)
            shown.append((self.get(types + 0x18), self.get(types + 0x1C), self.get(laps + 0x18)))
        return shown

    def host_type(self, track, kind):
        """(race type, laps) the host sets for this pick: VA 0x4F35C0 to where the type goes into the config."""
        server, config, frame = 0x101A0000, 0x101A1000, STACK + 0x9000
        self.write(BASE + tr.SET_RACE_OPTION, bytes.fromhex("8b442408a300f01a10c20800"))      # [0x101AF000] = value
        self.put(server + 0x38, kind)
        self.put(server + 0x48, 4)
        self.put(frame - 0x10, track)
        for register, value in ((UC_X86_REG_ESP, STACK + 0x8000), (UC_X86_REG_EBP, frame), (UC_X86_REG_EBX, server),
                                (UC_X86_REG_ESI, config), (UC_X86_REG_EDI, 0)):
            self.uc.reg_write(register, value)
        self.uc.emu_start(0x4F35C0, 0x4F3619, count=2000)
        assert self.uc.reg_read(UC_X86_REG_EIP) == 0x4F3619 and self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8000
        assert (self.uc.reg_read(UC_X86_REG_EBX), self.uc.reg_read(UC_X86_REG_ESI)) == (server, config)
        return self.get(server + 0x38), self.get(0x101AF000)

    def paint(self, slot, count):
        """The paint number the AI spawn takes for this slot's car with so many paints; no paint of its own (type 77)."""
        record, frame = 0x101A0000, STACK + 0x9000
        self.write(record, bytes(0x500))
        self.put(record + 0x3C, count)
        self.put(frame + 8, slot)
        self.write(0x5FFED0, b"\xb8\x05\x00\x00\x00\xc3")      # the game's random number: 5
        self.put(STACK + 0x8000, 77)
        for register, value in ((UC_X86_REG_ESP, STACK + 0x8000), (UC_X86_REG_EBP, frame), (UC_X86_REG_ECX, record)):
            self.uc.reg_write(register, value)
        self.uc.emu_start(0x4C9ED7, 0x4C9EDC, count=20000)
        assert self.uc.reg_read(UC_X86_REG_ESP) == STACK + 0x8004 and self.uc.reg_read(UC_X86_REG_EBP) == frame
        return self.uc.reg_read(UC_X86_REG_EAX)

    def bar(self, actor, stars=0, damage=None, own=(2, 40, 80)):
        """(stars, share of the bar) the widget at VA 0x453A40 draws, None when it hides; own: the racer's own meter."""
        widget, meter, viewer = 0x101A0000, 0x101B0000, 0x101B1000
        drawn, hidden = [], []
        self.put(meter, own[0], 0, 0, 0, own[2], own[1], 0, 0, 0)
        self.write(0x474E70, b"\xb8" + struct.pack("<I", viewer) + b"\xc3")             # the viewer's actor
        self.write(0x414100, b"\xb8" + struct.pack("<I", meter) + b"\xc3")
        self.write(0x592FE0, b"\xc2\x04\x00")
        self.write(0x4536C0, b"\xc2\x08\x00")
        self.write(actor + 0x718 if actor else viewer + 0x718, b"\0")
        self.put(GAME + 0x48, PLAYERS + 0x8000)
        self.put(PLAYERS + 0x8000 + 0x98, 10)
        self.write(widget, bytes(0x200))
        self.put(widget + 0x118, *([widget + 0x180] * 5))
        page = 0x101C0000
        self.put(page, actor, stars, damage is not None, 0, stars, 0, 0, 0, 100, damage or 0, 0, 0, 0)

        def watch(uc, address, size, user):
            stack = struct.unpack("<3I", uc.mem_read(uc.reg_read(UC_X86_REG_ESP), 12))
            if address == 0x4536C0:
                drawn.append(struct.unpack("<f", struct.pack("<I", stack[2]))[0])
            elif address == 0x592FE0 and uc.reg_read(UC_X86_REG_ECX) == widget + 0x180:
                hidden.append(stack[1])
        hook = self.uc.hook_add(UC_HOOK_CODE, watch)
        self.call(0x053A40, widget)
        self.uc.hook_del(hook)
        return (sum(hidden), round(drawn[0], 2)) if drawn else None

    def helicopter(self, copied):
        """One tick of the pool (VA 0x4B4370) and both thinking steps on a helicopter built by the game's constructor."""
        heli, body, visual, rotor, blade = 0x101D0000, 0x101E0000, 0x101E1000, 0x101E2000, 0x101E3000
        self.write(0x101D0000, bytes(0x20000))
        self.write(0x5C476A, b"\xc3")                      # atexit
        self.write(0x4BE170, b"\xc2\x08\x00")              # the road under it: none here
        self.put(STACK + 0x8000, END, 0x101F0000, 1)                # car data: empty
        self.uc.reg_write(UC_X86_REG_ESP, STACK + 0x8000)
        self.uc.reg_write(UC_X86_REG_ECX, heli)
        self.uc.emu_start(0x4B12A0, END, count=200000)
        assert self.get(heli) == BASE + tr.HELICOPTER_VTABLE, hex(self.get(heli))
        for picture, shape in ((visual, body), (rotor, rotor + 0x800), (blade, blade + 0x800)):
            self.put(picture + 0x50, shape)
        self.put(heli + 0x144, body)
        self.put(heli + 0x170, visual, rotor, blade)
        self.call(tr.HELICOPTER_ENABLE, heli, 1)
        shown = [self.uc.mem_read(shape + 0x2D8, 2)[:] for shape in (body, rotor + 0x800, blade + 0x800)]
        place = (120.0, 40.0, -300.0, 1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0)
        self.write(body + 0x2A8, struct.pack("<12f", *place))
        self.write(body + 8, struct.pack("<3f", 30.0, 0, 0))         # an old speed
        self.write(rotor + 0x800 + 0x2D9, b"\0")
        page = 0x101C1000
        self.put(page, heli if copied else 0, 0)
        pool = 0x101C2000
        self.put(pool, heli, 0, 1)
        self.call(0x0B4370, pool)
        after = struct.unpack("<3f", self.uc.mem_read(body + 0x2A8, 12))
        near = [max(abs(a - b) for a, b in zip(after, struct.unpack("<3f", self.uc.mem_read(shape + 0x2A8, 12)))) < 15
                for shape in (rotor + 0x800, blade + 0x800)]
        picture = struct.unpack("<3f", self.uc.mem_read(visual + 0x1C, 12))
        if copied:
            self.call(0x0B1A60, heli)
            self.call(0x0B2550, heli, 0)
        return {"built shown, no physics": [bytes(row) for row in shown] == [b"\0\1"] * 3, "still": after == place[:3],
                "rotors at it": all(near), "rotor shown": self.uc.mem_read(rotor + 0x800 + 0x2D9, 1)[0] == 1,
                "picture": picture == (120.0, 40.0, 300.0),
                "turns": struct.unpack("<f", self.uc.mem_read(heli + 0x678, 4))[0] > 0}


    def icon(self, kind, siren, *, clock=0, remote=()):
        """(colour, shape) the map (VA 0x474250) draws for one car of this controller kind, None when not shown."""
        widget, control, actor, info, table, shape = (0x101A0000 + i * 0x4000 for i in range(6))
        self.write(widget, bytes(0x18000))
        self.put(control, 0, info)                        # +4: offsets of its parts
        self.put(info, 0, 0x20, 0x20)
        for name, code in (("null", b"\x33\xc0\xc3"), ("self", b"\x8d\x41\xdc\xc3"),
                           ("kind", b"\xb8" + struct.pack("<I", kind) + b"\xc3")):
            self.write(table + 0x100 + 0x10 * ("null", "self", "kind").index(name), code)
        # Part at control+0x24: vtable +0 its kind, +4 the controller, +8..+0x10 no pursuit part.
        self.put(table, table + 0x120, table + 0x110, table + 0x100, table + 0x100, table + 0x100)
        self.put(control + 0x24, table)
        self.write(control + 0xD4, b"\1")
        self.put(control + 0x170, actor)
        self.put(actor + 0x1F34, control)
        self.write(actor + tr.COP_SIREN_FLAG, bytes((siren,)))
        self.put(BASE + tr.RADAR_CLOCK, clock)
        self.put(self.radar, 1, len(remote), *(actor if r else 0x999 for r in remote))
        self.write(0x4B08B0, b"\xc2\x04\x00")              # the list of controllers: this one
        for rva, code in ((0x4B08F0, b"\xb8" + struct.pack("<I", control) + b"\xc3"), (0x4B0900, b"\x33\xc0\xc3")):
            self.write(rva, code)
        self.write(0x4B0920, b"\xa1" + struct.pack("<I", table + 0x200) + b"\xff\x05"
                   + struct.pack("<I", table + 0x200) + b"\xc3")        # al: 0 the first time, then 1
        self.write(0x473E30, b"\xc2\x10\x00")
        drawn = []

        def watch(uc, address, size, user):
            if address == 0x473E30:
                stack = struct.unpack("<5I", uc.mem_read(uc.reg_read(UC_X86_REG_ESP), 20))
                drawn.append((stack[3], stack[4] - widget))
        hook = self.uc.hook_add(UC_HOOK_CODE, watch)
        self.call(0x074250, widget, shape, kind, widget + (0x1D8 if kind == 3 else 0x188))
        self.uc.hook_del(hook)
        return drawn[0] if drawn else None

    def siren(self, kind, on):
        """Which way the sound code goes for a nearby car: 'siren', 'silent' or 'horn'."""
        car, actor = 0x101A0000, 0x101A1000
        self.write(car, bytes(0x2000))
        self.put(car + 0xC, 7)
        self.put(car + 0x18, kind)
        self.write(actor + tr.COP_SIREN_FLAG, bytes((on,)))
        self.uc.reg_write(UC_X86_REG_EDI, car)
        self.uc.reg_write(UC_X86_REG_EDX, actor)
        ends = {0x51B2BA: "siren", 0x51B3B6: "silent", 0x51B3C7: "horn"}
        found = []

        def watch(uc, address, size, user):
            if address in ends:
                found.append(ends[address])
                uc.emu_stop()
        hook = self.uc.hook_add(UC_HOOK_CODE, watch)
        self.uc.emu_start(0x51B29F, END, count=60)
        self.uc.hook_del(hook)
        return found[0] if self.uc.reg_read(UC_X86_REG_EBX) == 7 else "channel lost"


def main() -> int:
    path = Path(sys.argv[1])
    if hashlib.sha256(path.read_bytes()).hexdigest() != tr.BUILD_SHA256:
        print("Not the PC 242 executable this mod knows")
        return 1
    e, driver, cops = Emulator(path), unit(9), (unit(0), unit(1))
    for rva, original in (*tr.COP_UNITS_CODE.items(), (tr.AI_DRIVE, tr.AI_DRIVE_CODE),
                          (tr.SPIKE_IMMUNE, tr.SPIKE_IMMUNE_CODE),
                          *((rule[0], rule[1]) for rule in (tr.ARREST_SCENE, tr.ALONE_BUSTED_ON, tr.ALONE_BUSTED_OFF)),
                          *tr.CUFFO_CODE.items(), *tr.HELICOPTER_CODE.items(),
                          *tr.RADAR_CODE.items(), *tr.SIREN_CODE.items(),
                          *tr.RACER_SPIKES_CODE.items(), *tr.RACER_PAINT_CODE.items(),
                          *tr.ROADBLOCK_CALL_CODE.items()):
        e.expect(rva, original)
    e.write(0x4AFDF0, b"\x33\xc0\xc3")                       # not needed here: is this unit an AI cop
    e.put(BASE + tr.GAME_STATE_POINTER, GAME)
    e.put(GAME + 0x4C, PLAYERS)
    e.put(GAME + 0x54, SPEECH)
    e.put(PLAYERS + 0x148C4, driver, 0)
    results = []

    def check(name, value, expected):
        results.append(value == expected)
        print("ok  " if value == expected else "FAIL", name, value, "" if value == expected else f"expected {expected}")

    check("stock: the driver's backup is AI cop", e.backup(driver), 0)
    check("stock: radio channel of the first AI cop (the driver's own)", e.channel(0), 0)
    check("stock: voice of an AI cop's pursuit", e.voice(cops[0]), -1)
    e.write(PAGE + 0x100, e.code)
    for rva, patch in e.jumps.items():
        e.write(BASE + rva, patch)
    e.put(PAGE, 5, 2, 3, 4, 1)
    check("backup cars of driver, AI cop 1, AI cop 2", [e.backup(c) for c in (driver, *cops)], [2, 3, 4])
    check("driver's backup while both AI cops chase", e.backup(driver, (0, 1)), 2)
    check("driver's backup while his own is out", e.backup(driver, (2,)), None)
    check("voices of driver, AI cop 1, AI cop 2", [e.voice(c) for c in (driver, *cops)], [0, 1, 2])
    check("channels of AI cops 1 and 2", [e.channel(i) for i in (0, 1)], [1, 2])
    # Two PCs: this driver is the second one; units 3 and 7 and the driver at unit 8 are the other PC's.
    e.scene(driver, busy=(4,))
    e.put(PAGE, 4, 2, 0xFF, 0xFF, 2, 1, unit(3), unit(7), 0, 0, 0, 0, unit(8), 0)
    check("own idle, other PC's, own busy car at each pick",
          [[e.idle(rva, unit(i)) for i in (2, 3, 4)] for rva in tr.UNIT_PICKS], [[True, False, False]] * 4)
    check("their states at the roadblock's second car",
          [[e.state(rva, unit(i)) for i in (2, 7, 4)] for rva in tr.UNIT_LOADS], [[0, 1, 3]] * 2)
    check("pursuit refused: the other driver, a racer", [e.refused(unit(8)), e.refused(unit(5))], [1, 0])
    e.put(PAGE + tr.CLOSED_CASES, unit(9), *[0] * (tr.CLOSED_CASES_MOST - 2), unit(10))
    check("pursuit refused: two arrested racers, another racer, the other driver",
          [e.refused(unit(i)) for i in (9, 10, 5, 8)], [1, 1, 0, 1])
    check("voices of driver 2 and the AI cops", [e.voice(c) for c in (driver, *cops)], [1, 2, 3])
    e.put(PAGE, *([0] * (tr.COP_UNITS_DATA // 4)))
    check("nobody listed: a pursuit of anyone", [e.refused(unit(i)) for i in (9, 10, 8)], [0, 0, 0])
    check("switched off: stock again", (e.backup(driver), e.voice(cops[0])), (0, -1))
    e.write(DRIVE + 0x800, tr.ai_drive_code(DRIVE + 0x800, BASE, DRIVE))
    table = [(0x111, 0.93), (0x222, 0.75)]
    check("wanted 40 m/s: damaged, badly damaged, healthy",
          [e.wanted_speed(c, 40, table) for c in (0x111, 0x222, 0x333)], [37.2, 30.0, 40.0])
    check("strip under the front axle, the left wheels, beside the car, 3 m ahead",
          [e.strip(0, -1.3), e.strip(3.7, -1.3), e.strip(5, 0), e.strip(0, -4.5)], [0b0011, 0b0001, 0, 0])
    racer, speeder = BASE + tr.AI_RACER_VTABLE, 0x663080
    check("stock: an AI racer on a strip", e.strip(0, -1.3, step=racer), 0)
    check("stock: paint is the game's random number", [e.paint(3, 7), e.paint(4, 4)], [5, 1])
    check("stock roadblock call: the kind drawn", [e.roadblock_call(k) for k in (0, 1, 2)], [0, 1, 2])
    rules, paints, calls = 0x101C5000, 0x101C6000, 0x101C7000
    for maker, page in ((tr.racer_spikes_code, rules), (tr.racer_paint_code, paints), (tr.roadblock_call_code, calls)):
        code, jumps = maker(page + 0x100, BASE, page)
        e.write(page + 0x100, code)
        for rva, patch in jumps.items():
            e.write(BASE + rva, patch)
    e.put(rules, 1)
    e.put(paints, 1, *(100 + slot for slot in range(16)))
    check("AI racer on a strip, beside it; a speeder bursts them once, in its own step",
          [e.strip(0, -1.3, step=racer), e.strip(5, 0, step=racer), e.strip(0, -1.3, step=speeder)], [0b0011, 0, 0b0011])
    check("paint from the table, a slot past the table",
          [e.paint(3, 7), e.paint(4, 4), e.paint(20, 7)], [103 % 7, 104 % 4, 5])
    e.put(calls, 1)
    check("roadblock call: always two cars and a strip", [e.roadblock_call(k) for k in (0, 1, 2)], [2, 2, 2])
    e.put(calls, 0)
    check("roadblock call switched off", [e.roadblock_call(k) for k in (0, 1, 2)], [0, 1, 2])
    e.put(rules, 0)
    e.put(paints, 0)
    check("switched off: stock again", (e.strip(0, -1.3, step=racer), e.paint(3, 7)), (0, 5))
    # A racer (kind 1) with one strip near it and two wheels on it; no sound.
    e.write(STUB + 0x10, b"\xb8\x01\x00\x00\x00\xc3")
    e.put(VTABLE + 0x200, *([STUB + 0x10] * 4))
    e.write(0x4AFF10, b"\xb8\x01\x00\x00\x00\xc3")
    e.write(0x4AFE70, b"\x8b\xc1\xc3")
    e.write(0x4C7430, b"\xb8\x03\x00\x00\x00\xc2\x04\x00")
    e.write(0x519020, b"\xc3")
    check("stock spikes: nobody chases him, chased", [e.flat_tyres(p, False) for p in (0, ENTRY)], [0, 3])
    check("mod spikes: nobody chases him, chased", [e.flat_tyres(p, True) for p in (0, ENTRY)], [3, 3])
    e.put(BASE + tr.GAME_STATE_POINTER, GAME)
    check("stock arrest bar in Be the Cop", e.bar(0), None)
    for maker, page in ((tr.cuffo_code, 0x101C0000), (tr.helicopter_code, 0x101C1000)):
        code, jumps = maker(page + 0x100, BASE, page)
        e.write(page + 0x100, code)
        for rva, patch in jumps.items():
            e.write(BASE + rva, patch)
    racer = ACTOR
    check("bar: nobody chased, a computer racer half caught with 3 stars, a player with 35 % damage and 1 star",
          [e.bar(0), e.bar(racer, 3), e.bar(racer, 1, 35)], [None, (3, 0.5), (1, 0.35)])
    copy = e.helicopter(True)
    check("helicopter of another PC", [name for name, right in copy.items() if not right], [])
    check("a helicopter of this PC still flies itself", e.helicopter(False)["still"], False)
    e.radar = 0x101C3000
    check("stock siren: AI police car on, off, remote driver on", [e.siren(3, 1), e.siren(3, 0), e.siren(1, 1)],
          ["siren", "silent", "horn"])
    check("stock map: AI cop of another chase, remote driver", [e.icon(3, 1), e.icon(6, 1)], [None, (0xFFFFFFFF, 0x188)])
    for maker, page in ((tr.radar_code, e.radar), (tr.siren_code, 0x101C4000)):
        code, jumps = maker(page + 0x100, BASE, page)
        e.write(page + 0x100, code)
        for rva, patch in jumps.items():
            e.write(BASE + rva, patch)
    check("siren: AI police car on, off, remote driver on, off",
          [e.siren(3, 1), e.siren(3, 0), e.siren(1, 1), e.siren(1, 0)], ["siren", "silent", "siren", "horn"])
    blue, dark, cop, racer_icon = tr.RADAR_CHASE, tr.RADAR_IDLE, tr.RADAR_COP_SHAPE, 0x188
    check("map: other PC's AI cop idle, chasing, half a second later",
          [e.icon(3, 0, remote=(0, 1)), e.icon(3, 1, remote=(0, 1)), e.icon(3, 1, clock=20, remote=(1, 0))],
          [None, (blue, cop), (0, cop)])
    check("map: remote police driver idle, chasing", [e.icon(6, 0, remote=(1,)), e.icon(6, 1, remote=(0, 0, 1))],
          [(dark, cop), (blue, cop)])
    check("map: remote racer, AI racer", [e.icon(6, 0, remote=(0, 0)), e.icon(0, 0)], [(0xFFFFFFFF, racer_icon)] * 2)
    saved = {rva: bytes(e.uc.mem_read(BASE + rva, 16)) for rva in (tr.TOGGLE_VALUE, tr.TOGGLE_SET_VALUE, tr.GUI_ENABLE,
                                                                    tr.SET_RACE_OPTION)}
    check("stock: Be the Cop on a point-to-point track", e.race_type(5, 10), [(0, 0, 1)])
    check("stock host: Be the Cop on a point-to-point track", e.host_type(5, 10), (0, 1))
    page = 0x101C8000
    code, jumps = tr.race_type_code(page + 0x100, BASE, page)
    e.write(page + 0x100, code)
    for rva, patch in jumps.items():
        e.expect(rva, tr.RACE_TYPE_SPRINT_CODE[rva])
        e.write(BASE + rva, patch)
    e.put(page, -1)
    check("the four point-to-point tracks: Be the Cop stays, one lap", [e.race_type(t, 10) for t in (2, 5, 8, 11)],
          [[(10, 1, 1)]] * 4)
    check("Single Race, next, next, back: Lap Knockout is passed over", e.race_type(5, 0, 1, 10, 1),
          [(0, 1, 1), (10, 1, 1), (10, 1, 1), (0, 1, 1)])
    check("a circuit: every type, laps free but in Lap Knockout", e.race_type(4, 10, 1, 0), [(10, 1, 3), (1, 1, 5), (0, 1, 5)])
    check("host: Be the Cop, Lap Knockout, Single Race point to point; Be the Cop on a circuit",
          [e.host_type(11, 10), e.host_type(8, 1), e.host_type(2, 0), e.host_type(4, 10)], [(10, 1), (0, 1), (0, 1), (10, 4)])
    check("Lap Knockout on a circuit, then a point-to-point track", e.race_type(5, 1), [(0, 1, 1)])
    for rva, stock in saved.items():
        e.write(BASE + rva, stock)
    print(f"{sum(results)} of {len(results)} as expected")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
