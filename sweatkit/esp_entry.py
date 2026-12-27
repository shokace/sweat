"""Direct encoding and instruction ownership for the two ESP RAM launch ABIs.

The first instruction is 32 bytes past a word-aligned literal table. DRAM
holds the arguments and an SWR1 response followed by the shared window.
Each link uses the console that is already active in the boot ROM. The shim
leaves the clocks, watchdog, flash, radio and pin configuration alone.
"""

from dataclasses import dataclass
from enum import Enum, IntEnum
from functools import lru_cache
from typing import Callable

from .machine import signed
from .model import check


class Table(IntEnum):
    """Word locations relative to the start of the preceding literal table."""

    STACK = 0
    CONTROL = 4
    TARGET = 8
    TX = 12
    DELAY = 16
    BASIS = 20
    PRIME = 24
    RESERVED = 28


class Control(IntEnum):
    """Offsets from the DRAM pointer in Table.CONTROL."""

    A = 0
    B = 4
    LENGTH = 8
    SEND_BYTES = 12
    USB = 16
    START_TICKS = 20
    REPEAT_MARKER = 24
    REPLY = 40
    RESULT = 52
    CYCLES = 56
    DIGEST = 60
    WINDOW = 64


class _Label(Enum):
    RESTART = "setup.stack"
    CYCLE = "cycle.control"
    HASH = "checksum.read"
    HASHED = "checksum.save"
    WAIT = "delay.count"
    USB = "usb.budget"
    POLL = "usb.order"
    READY = "send.byte"
    DONE = "idle.order"
    REPEAT = "repeat.order"


@dataclass(frozen=True)
class _Reference:
    target: _Label
    encode: Callable[[int], int]


class _Xtensa:
    """Fixed-width 24-bit base instructions, including non-density loads."""

    width = 3
    sp, control, target = 1, 8, 9
    a, b, ptr, n = 2, 3, 4, 5
    start, end, saved = 10, 10, 9
    digest, prime, byte = 2, 3, 6
    tx, count, flush, retries, status = 9, 10, 11, 4, 3
    counter = "CCOUNT"
    fence = 0x0020C0  # MEMW

    @staticmethod
    def reg(r):
        return "a%d" % r

    @staticmethod
    def table(pc, dst, slot):
        # L32R indexes backwards from the PC rounded up to a word.
        delta = slot - 32 - ((pc + 3) & ~3)
        check(delta < 0 and not delta % 4, "bad Xtensa literal")
        return (signed(delta // 4, 16) << 8) | (dst << 4) | 1

    @staticmethod
    def mem(reg, base, offset=0, *, store=False, byte=False):
        check(byte or offset % 4 == 0, "unaligned Xtensa access")
        scale = 1 if byte else 4
        form = 0 if byte else 6 if store else 2
        return ((offset // scale) << 16) | (form << 12) | (base << 8) | (reg << 4) | 2

    @staticmethod
    def add(dst, src, delta):
        return (signed(delta, 8) << 16) | 0xC002 | (src << 8) | (dst << 4)

    @staticmethod
    def op(name, dst, lhs, rhs):
        fn = {"sub": 0xC0, "xor": 0x30, "mul": 0x82}[name]
        return (fn << 16) | (dst << 12) | (lhs << 8) | (rhs << 4)

    @staticmethod
    def ticks(dst):
        return (3 << 16) | (0xEA << 8) | (dst << 4)  # RSR.CCOUNT

    @staticmethod
    def call(reg):
        return (reg << 8) | 0xC0  # CALLX0

    @staticmethod
    def branch(reg, target, *, nonzero=True):
        base = (reg << 8) | (int(nonzero) << 6) | 0x16
        return _Reference(target, lambda distance: (signed(distance - 4, 12) << 12) | base)

    @staticmethod
    def ready(reg):
        # BBSI tests the USB endpoint's DATA_FREE bit (bit 1) directly.
        base = 0xE007 | (reg << 8) | (1 << 4)
        return _Reference(_Label.READY, lambda distance: (signed(distance - 4, 8) << 16) | base)

    @staticmethod
    def jump(target):
        return _Reference(target, lambda distance: (signed(distance - 4, 18) << 6) | 6)


class _RV32:
    """RV32IM with Zicsr for reading the low 32 bits of mcycle."""

    width = 4
    sp, anchor, control, target = 2, 8, 9, 5
    a, b, ptr, n = 10, 11, 12, 13
    start, end, saved = 18, 5, 18
    digest, prime, byte = 5, 6, 10
    tx, count, flush, retries, status = 5, 6, 7, 28, 29
    counter = "mcycle"
    fence = 0x0FF0000F  # FENCE iorw,iorw

    @staticmethod
    def reg(r):
        return {
            2: "sp",
            5: "t0",
            6: "t1",
            7: "t2",
            8: "s0",
            9: "s1",
            10: "a0",
            11: "a1",
            12: "a2",
            13: "a3",
            18: "s2",
            28: "t3",
            29: "t4",
        }[r]

    @classmethod
    def table(cls, pc, dst, slot):
        # AUIPC recorded the address of the very first instruction in s0.
        return cls.mem(dst, cls.anchor, slot - 32)

    @staticmethod
    def mem(reg, base, offset=0, *, store=False, byte=False):
        imm = signed(offset, 12)
        args = (base << 15) | ((4 if byte else 2) << 12)
        if store:
            return ((imm >> 5) << 25) | (reg << 20) | args | ((imm & 31) << 7) | 0x23
        return (imm << 20) | args | (reg << 7) | 3

    @staticmethod
    def add(dst, src, delta):
        return (signed(delta, 12) << 20) | (src << 15) | (dst << 7) | 0x13

    @staticmethod
    def op(name, dst, lhs, rhs):
        high, low = {"sub": (32, 0), "xor": (0, 4), "mul": (1, 0)}[name]
        return (high << 25) | (rhs << 20) | (lhs << 15) | (low << 12) | (dst << 7) | 0x33

    @staticmethod
    def ticks(dst):
        return (0xB00 << 20) | (2 << 12) | (dst << 7) | 0x73  # CSRRS rd,mcycle,x0

    @staticmethod
    def call(reg):
        return (reg << 15) | (1 << 7) | 0x67  # JALR ra,reg,0

    @staticmethod
    def mask_ready(reg):
        return (2 << 20) | (reg << 15) | (7 << 12) | (reg << 7) | 0x13

    @staticmethod
    def branch(reg, target, *, nonzero=True):
        def encode(distance):
            d = signed(distance, 13)
            return (
                ((d >> 12) << 31)
                | (((d >> 5) & 63) << 25)
                | (reg << 15)
                | (int(nonzero) << 12)
                | (((d >> 1) & 15) << 8)
                | (((d >> 11) & 1) << 7)
                | 0x63
            )

        return _Reference(target, encode)

    @staticmethod
    def jump(target):
        def encode(distance):
            d = signed(distance, 21)
            return (
                ((d >> 20) << 31)
                | (((d >> 1) & 1023) << 21)
                | (((d >> 11) & 1) << 20)
                | (d & 0xFF000)
                | 0x6F
            )

        return _Reference(target, encode)


def _program(isa, link, repeat):
    check(type(isa) is str and isa in ("xtensa", "rv32im"), "choose xtensa or rv32im")
    check(type(link) is str and link in ("uart", "usb"), "choose uart or usb")
    check(
        type(repeat) is bool and (not repeat or (isa == "xtensa" and link == "uart")),
        "repeat requires the Xtensa UART launcher",
    )
    return _assemble(isa, link, repeat)


@lru_cache(maxsize=5)
def _assemble(isa, link, repeat):
    """Lower the same typed operations and resolve all labels after layout."""
    xt = isa == "xtensa"
    cpu = _Xtensa if xt else _RV32
    r = cpu.reg
    rows = []
    labels = {}

    def emit(path, word, purpose):
        check(path not in labels, "duplicate ESP entry label")
        labels[path] = len(rows) * cpu.width
        rows.append(("entry." + path, word, purpose))

    def literal(path, dst, slot, what):
        word = cpu.table(len(rows) * cpu.width, dst, slot)
        emit(path, word, f"Load {what} into {r(dst)} from table+{int(slot)}")

    def read(path, dst, field, what):
        word = cpu.mem(dst, cpu.control, field)
        emit(path, word, f"Load {what} into {r(dst)} from DRAM+{int(field)}")

    def write(path, src, field, what):
        word = cpu.mem(src, cpu.control, field, store=True)
        emit(path, word, f"Save {what} from {r(src)} to DRAM+{int(field)}")

    def adjust(path, reg, amount, purpose):
        emit(path, cpu.add(reg, reg, amount), purpose + " in " + r(reg))

    def window(path):
        emit(
            path,
            cpu.add(cpu.ptr, cpu.control, Control.WINDOW),
            f"Point {r(cpu.ptr)} at the shared byte window at DRAM+64",
        )

    def count(path, reg):
        emit(path, cpu.ticks(reg), f"Sample {cpu.counter} into {r(reg)} for the call interval")

    def arguments(phase):
        read(phase + ".a", cpu.a, Control.A, "argument A")
        read(phase + ".b", cpu.b, Control.B, "argument B")
        window(phase + ".window")
        read(phase + ".length", cpu.n, Control.LENGTH, "the window byte count")
        literal(phase + ".target", cpu.target, Table.TARGET, "the application entry address")

    if not xt:
        emit("setup.anchor", (cpu.anchor << 7) | 0x17, "Capture the entry PC in s0 for table loads")
    literal("setup.stack", cpu.sp, Table.STACK, "the aligned stack top")
    literal("setup.control", cpu.control, Table.CONTROL, "the DRAM control pointer")
    arguments("call")
    count("clock.start", cpu.start)
    if xt:
        write("clock.preserve", cpu.start, Control.START_TICKS, "the caller-saved start count")
    emit(
        "call.invoke",
        cpu.call(cpu.target),
        f"Call the generated SWT function at {r(cpu.target)} and return the result in {r(cpu.a)}",
    )
    count("clock.end", cpu.end)
    if xt:
        literal("setup.restore", cpu.control, Table.CONTROL, "the DRAM pointer after CALL0")
        read("clock.recover", cpu.saved, Control.START_TICKS, "the initial cycle count")
    emit(
        "clock.elapsed",
        cpu.op("sub", cpu.end, cpu.end, cpu.saved),
        f"Subtract {r(cpu.saved)} from {r(cpu.end)} modulo 2^32, including call overhead",
    )
    write("reply.result", cpu.a, Control.RESULT, "the function return value")
    write("reply.cycles", cpu.end, Control.CYCLES, "elapsed cycles")

    h, prime, byte = cpu.digest, cpu.prime, cpu.byte
    literal("checksum.basis", h, Table.BASIS, "the FNV-1a initial value")
    literal("checksum.prime", prime, Table.PRIME, "the FNV-1a multiplier")
    window("checksum.window")
    read("checksum.length", cpu.n, Control.LENGTH, "the full window size")
    emit(
        "checksum.empty",
        cpu.branch(cpu.n, _Label.HASHED, nonzero=False),
        f"Skip to the checksum store if {r(cpu.n)} is zero",
    )
    emit(
        "checksum.read",
        cpu.mem(byte, cpu.ptr, byte=True),
        f"Read one unsigned byte from the address in {r(cpu.ptr)} into {r(byte)}",
    )
    emit("checksum.mix", cpu.op("xor", h, h, byte), f"XOR {r(byte)} into {r(h)}")
    emit(
        "checksum.multiply",
        cpu.op("mul", h, h, prime),
        f"Multiply {r(h)} by {r(prime)} and keep the low 32 bits",
    )
    adjust("checksum.advance", cpu.ptr, 1, "Advance the byte pointer")
    adjust("checksum.count", cpu.n, -1, "Decrement the remaining byte count")
    emit(
        "checksum.loop",
        cpu.branch(cpu.n, _Label.HASH),
        f"Read the next window byte while {r(cpu.n)} is nonzero",
    )
    write("checksum.save", h, Control.DIGEST, "the final FNV-1a checksum")

    tx, left, flush = cpu.tx, cpu.count, cpu.flush
    literal("delay.load", tx, Table.DELAY, "the post-download delay count")
    adjust("delay.count", tx, -1, "Decrement the delay counter")
    emit(
        "delay.loop",
        cpu.branch(tx, _Label.WAIT),
        f"Wait until {r(tx)} is zero to separate the ROM acknowledgement from SWR1",
    )
    literal("send.port", tx, Table.TX, "the USB IN endpoint" if link == "usb" else "the UART0 FIFO")
    read("send.length", left, Control.SEND_BYTES, "the SWR1 frame length including its sample")
    read("send.flush", flush, Control.USB, "the USB commit flag")
    emit(
        "send.frame",
        cpu.add(cpu.control, cpu.control, Control.REPLY),
        f"Move {r(cpu.control)} to the SWR1 marker at DRAM+40",
    )
    if link == "usb":
        tries, status = cpu.retries, cpu.status
        literal("usb.budget", tries, Table.DELAY, "the per-byte readiness poll limit")
        emit("usb.order", cpu.fence, "Order device accesses before checking USB endpoint space")
        emit(
            "usb.status", cpu.mem(status, tx, 4), f"Read USB EP1_CONF at {r(tx)}+4 into {r(status)}"
        )
        if not xt:
            emit("usb.mask", cpu.mask_ready(status), f"Keep only DATA_FREE bit 1 in {r(status)}")
        ready = cpu.ready(status) if xt else cpu.branch(status, _Label.READY)
        emit("usb.ready", ready, f"Send one byte if DATA_FREE bit 1 of {r(status)} is set")
        adjust("usb.count", tries, -1, "Decrement the USB readiness budget")
        emit(
            "usb.poll",
            cpu.branch(tries, _Label.POLL),
            f"Check USB space again while {r(tries)} is nonzero",
        )
        emit("usb.timeout", cpu.jump(_Label.DONE), "Enter the idle loop if USB never becomes ready")
        if xt:
            # Preserve the three unreachable fill bytes in the original USB image.
            emit("usb.padding", 0, "Unexecuted space between the timeout jump and send target")
    emit(
        "send.byte",
        cpu.mem(cpu.a, cpu.control, byte=True),
        f"Read a reply byte from the address in {r(cpu.control)} into {r(cpu.a)}",
    )
    emit("send.order", cpu.fence, "Order memory accesses before the console write")
    emit(
        "send.write",
        cpu.mem(cpu.a, tx, store=True),
        f"Write the byte in {r(cpu.a)} to the transmit register at {r(tx)}",
    )
    adjust("send.advance", cpu.control, 1, "Advance the reply pointer")
    adjust("send.count", left, -1, "Decrement the unsent byte count")
    again = _Label.USB if link == "usb" else _Label.READY
    emit("send.loop", cpu.branch(left, again), f"Repeat while {r(left)} bytes remain")
    emit(
        "send.finish",
        cpu.branch(flush, _Label.REPEAT if repeat else _Label.DONE, nonzero=False),
        f"Skip the USB commit if the link flag in {r(flush)} is zero",
    )
    emit("commit.order", cpu.fence, "Order all USB data writes before committing the packet")
    emit(
        "commit.write",
        cpu.mem(flush, tx, 4, store=True),
        f"Write USB WR_DONE bit 0 from {r(flush)} to EP1_CONF at {r(tx)}+4",
    )
    if repeat:
        emit(
            "repeat.order",
            cpu.fence,
            "Complete the tagged reply before deciding whether to send another",
        )
        literal("repeat.control", cpu.control, Table.CONTROL, "the DRAM control pointer")
        read("repeat.test", cpu.target, Control.REPEAT_MARKER, "the first-pass marker")
        emit(
            "repeat.select",
            cpu.branch(cpu.target, _Label.CYCLE),
            "If a9 is nonzero, both tagged cycles have run and silent cycles can begin",
        )
        write("repeat.mark", cpu.sp, Control.REPEAT_MARKER, "a nonzero first-pass marker")
        emit(
            "repeat.restart",
            cpu.jump(_Label.RESTART),
            "Restart the timed call for one more tagged reply",
        )
        literal(
            "cycle.control", cpu.control, Table.CONTROL, "the DRAM pointer for this silent cycle"
        )
        arguments("cycle")
        emit(
            "cycle.invoke",
            cpu.call(cpu.target),
            "Call the same generated SWT function at a9 without sending another reply",
        )
        emit("cycle.loop", cpu.jump(_Label.CYCLE), "Reload the arguments and repeat until reset")
    else:
        emit("idle.order", cpu.fence, "Complete console writes before waiting for a reset")
        emit("idle.loop", cpu.jump(_Label.DONE), "Remain in the idle loop awaiting reset")

    raw = bytearray()
    regions = []
    for path, word, purpose in rows:
        pc = len(raw)
        if isinstance(word, _Reference):
            where = labels[word.target.value]
            word = word.encode(where - pc)
        raw.extend(word.to_bytes(cpu.width, "little"))
        regions.append((pc, cpu.width, path, purpose))
    check(len(raw) <= 256 - 32, "entry exceeds the reserved RAM prefix")
    return bytes(raw), tuple(regions)


def encode(isa, link, repeat=False):
    """Return launcher instructions only. The literal table is separate."""
    return _program(isa, link, repeat)[0]


def regions(isa, link, repeat=False):
    """Return a fresh JSON-ready map of all bytes relative to the entry PC."""
    return [
        dict(offset=offset, size=size, name=name, purpose=purpose)
        for offset, size, name, purpose in _program(isa, link, repeat)[1]
    ]
