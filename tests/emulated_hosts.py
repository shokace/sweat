"""Optional cross-CPU smoke tests of locally composed fixtures. OS I/O is simulated."""

import io
import struct
import unittest

import pefile
from elftools.elf.elffile import ELFFile
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_INSN,
    UC_HOOK_INTR,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
)
from unicorn import arm64_const as arm
from unicorn import x86_const as x86

from sweatkit.images import PACKS, compose
from sweatkit.model import Graph, Node, create


def word(x):
    return struct.pack("<Q", x)


def check_fixture(target, graph, number):
    data = compose(create(graph), target, 0, False)
    windows = target.startswith("windows")
    a64 = target.endswith("arm64")
    vm = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if a64 else Uc(UC_ARCH_X86, UC_MODE_64)
    sp = arm.UC_ARM64_REG_SP if a64 else x86.UC_X86_REG_RSP
    retval = arm.UC_ARM64_REG_X0 if a64 else x86.UC_X86_REG_RAX
    stack = 0x9000000
    args = stack + 1024
    vm.mem_map(stack - 65536, 131072)
    vm.reg_write(sp, stack)
    result = bytearray()
    status = []

    def finish(rc):
        status.append(rc)
        vm.emu_stop()

    if windows:
        pe = pefile.PE(data=data)
        base = pe.OPTIONAL_HEADER.ImageBase
        vm.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
        vm.mem_write(base, pe.get_memory_mapped_image())
        entry = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        if not a64:
            vm.reg_write(sp, stack - 8)
        vm.mem_write(args, b'"C:\\Sweat Apps\\test.swt.exe" ' + str(number).encode() + b"\0")
        imports = {}
        for i, imp in enumerate(pe.DIRECTORY_ENTRY_IMPORT[0].imports):
            addr = stack + 4096 + i * 16
            vm.mem_write(imp.address, word(addr))
            imports[addr] = imp.name
            vm.mem_write(addr, bytes.fromhex("c0035fd6" if a64 else "c3"))

        def service(vm, addr, size, user):
            name = imports[addr]
            regs = (
                [arm.UC_ARM64_REG_X0 + i for i in range(4)]
                if a64
                else [x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8, x86.UC_X86_REG_R9]
            )
            first, buf, n, written = map(vm.reg_read, regs)
            if name == b"ExitProcess":
                finish(first)
            elif name == b"GetCommandLineA":
                vm.reg_write(retval, args)
            elif name == b"GetStdHandle":
                vm.reg_write(retval, 1)
            elif name == b"WriteFile":
                result.extend(vm.mem_read(buf, n))
                vm.mem_write(written, struct.pack("<I", n))
                vm.reg_write(retval, 1)
            else:
                raise AssertionError(name)

        vm.hook_add(UC_HOOK_CODE, service, begin=min(imports), end=max(imports))
    else:
        elf = ELFFile(io.BytesIO(data))
        entry = elf["e_entry"]
        for seg in elf.iter_segments():
            if seg["p_type"] != "PT_LOAD":
                continue
            ptr = seg["p_vaddr"]
            start = ptr & ~4095
            vm.mem_map(start, ((ptr - start + seg["p_memsz"] + 4095) // 4096) * 4096)
            vm.mem_write(ptr, seg.data())
        vm.mem_write(stack, word(2) + word(args) + word(args + 128) + word(0))
        vm.mem_write(args, b"test.swt\0")
        vm.mem_write(args + 128, str(number).encode() + b"\0")

        def console(vm, *unused):
            regs = (
                [arm.UC_ARM64_REG_X8, arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2]
                if a64
                else [
                    x86.UC_X86_REG_RAX,
                    x86.UC_X86_REG_RDI,
                    x86.UC_X86_REG_RSI,
                    x86.UC_X86_REG_RDX,
                ]
            )
            op, fd, buf, n = map(vm.reg_read, regs)
            if op == (93 if a64 else 60):
                finish(fd)
            elif op == (64 if a64 else 1) and fd == 1:
                result.extend(vm.mem_read(buf, n))
                vm.reg_write(retval, n)
            else:
                raise AssertionError(op)

        if a64:
            vm.hook_add(UC_HOOK_INTR, console)
        else:
            vm.hook_add(UC_HOOK_INSN, console, None, 1, 0, x86.UC_X86_INS_SYSCALL)
    vm.emu_start(entry, 0, timeout=5000000, count=2000000)
    if status != [0]:
        raise AssertionError((target, status))
    return bytes(result)


class CrossCPU(unittest.TestCase):
    def test_foreign_hosts(self):
        for osname in ("linux", "windows"):
            for arch in ("x86_64", "arm64"):
                target = osname + "-" + arch
                with self.subTest(target=target):
                    self.assertTrue((PACKS / target).is_file())
                    numeric = Graph(
                        {
                            1: Node(1, "input"),
                            2: Node(2, "constant", value=12),
                            3: Node(3, "add", (1, 2)),
                        },
                        3,
                    )
                    self.assertEqual(check_fixture(target, numeric, 30), b"42\n")
                    canvas = Graph({1: Node(1, "input"), 2: Node(2, "clear", (1,))}, 2, 8, 6)
                    self.assertEqual(
                        check_fixture(target, canvas, 0x12A4CC),
                        b"P6\n8 6\n255\n" + bytes.fromhex("12a4cc") * 48,
                    )
