"""Translate one passive SVD register into proposed SWT5 declarations, in memory only."""

import hashlib
import re
from types import SimpleNamespace

from . import mmio, modules
from .model import check
from .svd import MAX_PAGE, Svd

SCHEMA = "sweat.svd.binding.v1"
_SMALL_TARGETS = {"thumbv7m", "rv32im", "xtensa"}
# These are conservative ISA spelling matches, never a compatibility guarantee.
_CPU = {
    "thumbv7m": {"CM3", "CM4", "CM7", "CORTEXM3", "CORTEXM4", "CORTEXM7", "SC300"},
    "rv32im": {"RV32IM", "RV32IMC", "RV32IMA", "RV32IMAC"},
    "xtensa": {"XTENSALX6", "XTENSALX7"},
    "aarch64": {"AARCH64", "ARM64"},
    "x86_64": {"X8664", "AMD64"},
}


def _register(svd, path):
    selected = svd.get(path, limit=1)
    register = svd.get(selected["register"], limit=MAX_PAGE)
    fields = []
    page = register
    while True:
        fields.extend(svd.get(p, limit=1) for p in page["fields"])
        if page["next"] is None:
            break
        page = svd.get(register["path"], limit=MAX_PAGE, start=page["next"])
    check(len(fields) == register["field_count"], "incomplete SVD register")
    return register, fields


def _member(module, stem, suffix, used):
    # Array names and long SVD identifiers may not fit one 63-character SWT5 segment.
    label = re.sub(r"[^A-Za-z0-9_]", "_", stem + "_" + suffix).rstrip("_")
    member = module + "." + label
    if member in used or not modules.valid_name(member):
        digest = hashlib.sha256((stem + "." + suffix).encode("ascii")).hexdigest()[:10]
        member = module + "." + label[:52] + "_" + digest
        if member in used:
            for n in range(len(used) + 1):
                member = f"{module}.{label[:48]}_{digest}_{n}"
                if member not in used:
                    break
    check(member not in used and modules.valid_name(member), "SVD member name collision")
    used.add(member)
    return member


def _policy(row):
    return [row["access"], row["readAction"] or "none", row["modifiedWriteValues"] or "none"]


def _rows(reg, fields, name, offset, sha256, bits):
    module, stem = name.split(".")
    used = {name}
    shadow = _member(module, stem, "shadow", used)
    rows = [
        [shadow, "field", offset, "u" + str(reg["bits"])],
        [
            name,
            "register",
            shadow,
            reg["address"],
            *_policy(reg),
            {"note": f"SVD {reg['path']} sha256={sha256}"},
        ],
    ]
    for field in fields:
        short = field["path"].rsplit(".", 1)[1]
        member = _member(module, stem, short, used)
        rows.append(
            [
                member,
                "bitfield",
                name,
                field["lsb"],
                field["bits"],
                *_policy(field),
                {"note": "SVD " + field["path"]},
            ]
        )
    # Use the same typed operands and MMIO validator as the binary loader. A
    # declaration preview needs no program entry, project ID or executable steps.
    items = tuple(modules.Item.parse(row) for row in rows)
    mmio.validate(
        SimpleNamespace(
            p=SimpleNamespace(bits=bits, items=items),
            by={item.name: item for item in items},
            registers={name: items[2:]},
        )
    )
    return [item.row() for item in items]


def propose(svd, path, *, name, offset, target=None):
    """Review one complete register. A selected field always brings its siblings.

    No open project is consulted. Existing path, address and shadow conflicts
    still require validation after combining these declarations with a project.
    """
    check(isinstance(svd, Svd), "expected a loaded SVD map")
    check(modules.valid_name(name) and name.count(".") == 1, "expected module.register name")
    offset = modules.number(offset)
    check(target is None or type(target) is str and 0 < len(target) <= 32, "invalid target")
    info = svd.info()
    reg, fields = _register(svd, path)
    address, width = reg["address"], reg["bytes"]
    bits = 64 if width > 4 or address + width > 1 << 32 else 32
    # Keep one representative source path per cause, even for large field arrays.
    issues = {}

    def block(reason, row=reg):
        issues.setdefault(reason, row["path"])

    if target is not None:
        cpu = re.sub(r"[-_ ]", "", (info["cpu"] or "").upper())
        if target not in modules.DEVICES or target not in _CPU:
            block("unsupported_device_target")
        elif not cpu:
            block("unspecified_cpu")
        elif cpu not in _CPU[target]:
            block("unverified_cpu_target")
        if target in _SMALL_TARGETS and bits > 32:
            block("target_word_too_small")
    if info["endian"] != "little":
        block("unsupported_endian" if info["endian"] else "unspecified_endian")
    if not info["byte_addressable"]:
        block("non_byte_addressing")
    if info["bus_width"] is None:
        block("unspecified_bus_width")
    elif info["bus_width"] < reg["bits"]:
        block("bus_width_too_small")
    if address % width:
        block("misaligned_register")
    if offset % width:
        block("misaligned_shadow")
    if offset + width > modules.MAX_SPAN:
        block("shadow_span")
    for flag in ("ambiguous_address", "overlapping_fields", "address_block_mismatch"):
        if flag in reg["warnings"]:
            block(flag)
    for row in (reg, *fields):
        access, read, write = _policy(row)
        if access not in mmio.ACCESS:
            block("unspecified_access" if access is None else "unsupported_access", row)
        if row["protection"] is not None:
            block("unsupported_protection", row)
        if row["writeConstraint"] is not None:
            block("unsupported_write_constraint", row)
        if read not in mmio.READ_ACTION or read in ("modify", "modifyExternal"):
            block("unsupported_read_action", row)
        if write not in mmio.WRITE_ACTION or write == "modify":
            block("unsupported_write_action", row)
        if read != "none" and access not in mmio.READ:
            block("read_action_without_read_access", row)
        if write != "none" and access not in mmio.WRITE:
            block("write_action_without_write_access", row)
        if reg["access"] in mmio.ACCESS and (
            (access in mmio.READ and reg["access"] not in mmio.READ)
            or (access in mmio.WRITE and reg["access"] not in mmio.WRITE)
        ):
            block("field_access_exceeds_register", row)
    rows = []
    if not issues:
        rows = _rows(reg, fields, name, offset, info["sha256"], bits)
    return {
        "schema": SCHEMA,
        "ready": not issues,
        "blockers": list(issues),
        "blocked_at": issues,
        "warnings": reg["warnings"],
        "selected": path,
        "register": reg["path"],
        "device": info["name"],
        "cpu": info["cpu"],
        "source_sha256": info["sha256"],
        "address": address,
        "bytes": width,
        "unmapped_mask": reg["unmapped_mask"],
        "field_count": len(fields),
        "name": name,
        "offset": offset,
        "target": target,
        "required_bits": bits,
        "module_row": [name.split(".")[0], "module"] if rows else None,
        "rows": rows,
        "scope": "Advisory declarations only. Project conflicts and hardware compatibility unverified.",
    }
