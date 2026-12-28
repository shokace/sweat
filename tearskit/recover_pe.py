"""Describe PE layout and optional metadata from file-backed bytes."""

from itertools import islice
from typing import NamedTuple, Optional, Union

from .recover_file import Window, unpack_fields


_PE32 = {0x14C: "x86", 0x1C0: "arm", 0x1C2: "arm", 0x1C4: "arm"}
_PE64 = {0x8664: "x86_64", 0xAA64: "arm64", 0x200: "ia64", 0xA641: "arm64ec"}
_FILE_SYSTEM = 0x1000
_FILE_DLL = 0x2000
_EXECUTE = 0x20000000
_COM_DESCRIPTOR = 14
_MAX_CLI_STREAMS = 64
_SUBSYSTEMS = {
    1: "Native",
    2: "Windows GUI",
    3: "Windows console",
    5: "OS/2 console",
    7: "POSIX console",
    8: "Native Windows",
    9: "Windows CE GUI",
    10: "EFI application",
    11: "EFI boot service driver",
    12: "EFI runtime driver",
    13: "EFI ROM",
    14: "Xbox",
    16: "Windows boot application",
    17: "Xbox code catalog",
}
_APPLICATION_SUBSYSTEMS = (2, 3, 5, 7, 9, 10, 14, 16)
# Bound work and output separately for each optional symbol source.
_MAX_RECORDS = 65536
_MAX_SYMBOLS = 4096
_MAX_NAME = 256


class _Section(NamedTuple):
    rva: int
    offset: int
    backed: int
    flags: int


def _mapped(sections, rva, size=1, *, thumb=False):
    """Return the file offset, backing limit and flags for a whole RVA span."""
    for section in sections:
        # A Thumb code pointer can carry a mode bit. Data addresses do not.
        address = rva & ~1 if thumb and section.flags & _EXECUTE else rva
        delta = address - section.rva
        if 0 <= delta and delta + size <= section.backed:
            end = section.offset + section.backed
            return section.offset + delta, end, section.flags
    return None


def _name(raw):
    value = raw.partition(b"\0")[0]
    name = value.decode("ascii") if value.isascii() else ""
    return name if name.isprintable() and name.strip() else ""


def _string(data, offset, end):
    stop = data.find(b"\0", offset, min(end, offset + _MAX_NAME + 1))
    return _name(data[offset:stop]) if stop > offset else ""


def _row(name, offset, size, note, function=False):
    return {
        "name": name,
        "kind": "function" if function else "data",
        "offset": offset,
        "size": size,
        "note": note,
    }


def _libraries(data, sections, rva, size):
    table = _mapped(sections, rva, size)
    if not table:
        return
    for i in range(min(512, size // 20)):
        pos = table[0] + 20 * i
        name, = unpack_fields("<12xI", data, pos)
        if not name:
            break
        address = _mapped(sections, name)
        if address:
            label = _string(data, address[0], address[1])
            if label:
                yield _row(f"pe.import.{i}", pos, 20, "Imported library " + label)


def _exports(data, sections, rva, size, thumb):
    # A named export supplies an address, never a length. A forwarder points
    # back into the directory and names something in another image.
    directory = _mapped(sections, rva, size)
    if size < 40 or not directory:
        return
    base, count, named, addresses, names, ordinals = unpack_fields(
        "<16x6I", data, directory[0]
    )
    if not count or not named:
        return
    addresses = _mapped(sections, addresses, 4 * count)
    names = _mapped(sections, names, 4 * named)
    ordinals = _mapped(sections, ordinals, 2 * named)
    if not addresses or not names or not ordinals:
        return
    for i in range(min(named, _MAX_RECORDS)):
        (index,) = unpack_fields("<H", data, ordinals[0] + 2 * i)
        if index >= count:
            continue
        (target,) = unpack_fields("<I", data, addresses[0] + 4 * index)
        if not target or rva <= target < rva + size:
            continue
        (pointer,) = unpack_fields("<I", data, names[0] + 4 * i)
        label = _mapped(sections, pointer)
        dest = _mapped(sections, target, thumb=thumb)
        if not label or not dest:
            continue
        name = _string(data, label[0], label[1])
        if not name:
            continue
        offset, _, flags = dest
        executable = bool(flags & _EXECUTE)
        region = "executable" if executable else "non-executable"
        note = (
            f"PE export {name}, ordinal {base + index}, RVA {target:#x} "
            f"in {region} section, address only"
        )
        yield _row(name, offset, 1, note, executable)


def _coff(data, sections, start, count, raw_end):
    strings = start + count * 18
    if not count or start < raw_end or strings > len(data):
        return
    end = strings
    if strings + 4 <= len(data):
        (length,) = unpack_fields("<I", data, strings)
        if 4 <= length <= len(data) - strings:
            end += length
    i = 0
    while i < min(count, _MAX_RECORDS):
        pos = start + 18 * i
        raw, value, number, typ, storage, aux = unpack_fields(
            "<8sIhHBB", data, pos
        )
        i += 1 + aux
        if i > count:
            return
        # Only defined external and static symbols. Skip debugging records,
        # section definitions and all auxiliary records as independent names.
        if not 1 <= number <= len(sections) or storage not in (2, 3):
            continue
        section = sections[number - 1]
        function = typ & 0x30 == 0x20
        if value >= section.backed or (storage == 3 and aux and not function):
            continue
        if raw.startswith(b"\0" * 4):
            (index,) = unpack_fields("<I", raw, 4)
            if not 4 <= index < end - strings:
                continue
            name = _string(data, strings + index, end)
        else:
            name = _name(raw)
        if not name:
            continue
        # Only an external function definition has a reliable TotalSize here.
        size = 0
        if function and storage == 2 and aux == 1:
            (size,) = unpack_fields("<I", data, pos + 18 + 4)
            if value + size > section.backed:
                size = 0
        extent = "function definition size" if size else "address only"
        note = f"COFF symbol {name}, section {number} + {value:#x}, {extent}"
        yield _row(name, section.offset + value, size or 1, note, function)


def _overlaps(spans):
    ordered = sorted(spans)
    return any(a[1] > b[0] for a, b in zip(ordered, ordered[1:]))


def _has_cli_metadata(data, sections, directory):
    """Check the COR20 header and metadata root without decoding stream bodies."""
    rva, size = unpack_fields("<II", data, directory)
    if size != 72:  # IMAGE_COR20_HEADER
        return False
    cor = _mapped(sections, rva, size)
    if not cor:
        return False
    cb, metadata, length = unpack_fields("<I4xII", data, cor[0])
    root = _mapped(sections, metadata, length)
    if cb != size or not root or length < 20:
        return False
    if metadata < rva + size and rva < metadata + length:
        return False

    # The version length includes the terminator and padding to four bytes.
    start = root[0]
    signature, reserved, version_size = unpack_fields("<4s4xII", data, start)
    if (
        signature != b"BSJB" or reserved or version_size % 4
        or not 4 <= version_size <= min(_MAX_NAME, length - 20)
    ):
        return False
    version = data[start + 16:start + 16 + version_size]
    text, terminator, padding = version.partition(b"\0")
    if not text or not terminator or any(padding):
        return False
    flags, count = unpack_fields("<HH", data, start + 16 + version_size)
    if flags or not 1 <= count <= _MAX_CLI_STREAMS:
        return False

    # Each stream has a root-relative span and a padded, terminated ASCII name.
    pos = 20 + version_size
    spans, names = [], set()
    for _ in range(count):
        if pos + 12 > length:
            return False
        offset, size = unpack_fields("<II", data, start + pos)
        raw = data[start + pos + 8:start + min(pos + 40, length)]
        name = _name(raw)
        if (
            not name or b"\0" not in raw or name in names
            or offset % 4 or offset + size > length
        ):
            return False
        names.add(name)
        pos += 8 + ((len(name) + 4) & ~3)
        if size:
            spans.append((offset, offset + size))
    return bool(spans) and not _overlaps([(0, pos), *spans])


def describe(
    data: Union[bytes, Window], *, layout_only=False, identity=None
) -> Optional[dict]:
    """Return file coordinates for a PE image, or None for an invalid layout.

    Missing or damaged optional symbol tables do not invalidate section data.
    Raw sections include file padding. Only bytes backed in both the file and
    the virtual section can supply an entry point or symbol address.

    layout_only omits exports, imports and COFF records. A supplied identity
    dict receives kind, bits, subsystem and subsystem_id after layout validation.
    Only a validated CLI metadata root adds cli_metadata=True. Its absence
    says nothing about which runtime the image uses.
    """
    if len(data) < 64 or not data.startswith(b"MZ"):
        return None
    (pe,) = unpack_fields("<I", data, 60)
    if not 64 <= pe <= len(data) - 24:
        return None
    sig, cpu, n, _, symbols, count, size, characteristics = unpack_fields(
        "<4sHHIIIHH", data, pe
    )
    header = pe + 24
    table = header + size
    if (
        sig != b"PE\0\0"
        or not 1 <= n <= 96
        or not characteristics & 2
        or size < 96
        or table + 40 * n > len(data)
    ):
        return None
    magic, entry = unpack_fields("<H14xI", data, header)
    if magic == 0x10B and cpu in _PE32:
        arch, variant, fixed = _PE32[cpu], "PE32", 96
    elif magic == 0x20B and cpu in _PE64 and size >= 112:
        arch, variant, fixed = _PE64[cpu], "PE32+", 112
    else:
        return None
    alignment, file_alignment = unpack_fields("<II", data, header + 32)
    image, headers = unpack_fields("<II", data, header + 56)
    (dirs,) = unpack_fields("<I", data, header + fixed - 4)
    if (
        fixed + 8 * dirs > size
        or not table + 40 * n <= headers <= min(image, len(data))
        or not 0 < file_alignment <= alignment
        or file_alignment & (file_alignment - 1)
        or alignment & (alignment - 1)
        or headers % file_alignment
        or image % alignment
    ):
        return None
    note = f"{variant} headers, machine {cpu:#06x}, entry RVA {entry:#x}"
    rows = [_row("headers", 0, headers, note)]
    sections, raw_spans, virtual_spans = [], [(0, headers)], [(0, headers)]
    for i in range(n):
        raw, virtual, rva, length, offset, flags = unpack_fields(
            "<8sIIII12xI", data, table + 40 * i
        )
        extent = virtual or length
        if extent:
            if rva % alignment or rva + extent > image:
                return None
            virtual_spans.append((rva, rva + extent))
        sections.append(_Section(rva, offset, min(length, extent), flags))
        if not length:
            continue
        if offset % file_alignment or offset + length > len(data):
            return None
        raw_spans.append((offset, offset + length))
        name = _name(raw)
        title = name or "(no printable name)"
        note = (
            f"PE section {i + 1} {title}, RVA {rva:#x}, virtual size {virtual:#x}, "
            f"characteristics {flags:#010x}"
        )
        rows.append(_row(name or f"section_{i + 1}", offset, length, note))
    if _overlaps(raw_spans) or _overlaps(virtual_spans):
        return None
    thumb = cpu in (0x1C2, 0x1C4)
    location = _mapped(sections, entry, thumb=thumb)
    if not layout_only:
        if dirs:
            rva, length = unpack_fields("<II", data, header + fixed)
            exports = _exports(data, sections, rva, length, thumb)
            rows.extend(islice(exports, _MAX_SYMBOLS))
        if dirs > 1:
            rva, length = unpack_fields("<II", data, header + fixed + 8)
            rows.extend(_libraries(data, sections, rva, length))
        raw_end = max(end for _, end in raw_spans)
        rows.extend(islice(_coff(data, sections, symbols, count, raw_end), _MAX_SYMBOLS))
    if identity is not None:
        (subsystem,) = unpack_fields("<H", data, header + 68)
        # IMAGE_FILE_EXECUTABLE_IMAGE is also set on DLLs and system images.
        kind = "image"
        if characteristics & _FILE_DLL:
            kind = "dll"
        elif (
            not characteristics & _FILE_SYSTEM
            and subsystem in _APPLICATION_SUBSYSTEMS
            and location and location[2] & _EXECUTE
        ):
            kind = "executable"
        cli = dirs > _COM_DESCRIPTOR and _has_cli_metadata(
            data, sections, header + fixed + _COM_DESCRIPTOR * 8
        )
        identity.update(
            kind=kind, bits=32 if magic == 0x10B else 64,
            subsystem=_SUBSYSTEMS.get(subsystem, "Unknown"), subsystem_id=subsystem,
        )
        if cli:
            identity["cli_metadata"] = True
        else:
            identity.pop("cli_metadata", None)
    return {
        "format": "PE",
        "architecture": arch,
        "entry": location[0] if location else None,
        "ranges": rows,
    }
