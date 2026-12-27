"""Passive bounded CMSIS-SVD lookup. Addresses are data, never host pointers.

The loader deliberately supports a checked subset. Malformed structures, unsupported
semantics, unresolved inheritance and expansion over the limits reject the whole map.
"""

import hashlib
import re
from collections import defaultdict
from xml.etree import ElementTree as ET
from xml.parsers import expat

from .model import check

SCHEMA = "sweat.svd.v1"
MAX_BYTES = 8 << 20
MAX_NODES = 160000
MAX_ROWS = 65536
MAX_DIM = 2048
MAX_PAGE = 64
_MAX_NUMBER = (1 << 64) - 1
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:\[[A-Za-z_0-9]+\])?[A-Za-z_0-9]*")
_ENUM_NAME = re.compile(r"[A-Za-z_0-9]+")
_NUM = re.compile(r"(0[xX][a-fA-F0-9]+|(?:0[bB]|#)[01]+|[0-9]+)([kKmMgGtT]?)")
_ACCESS = {"read-only", "write-only", "read-write", "writeOnce", "read-writeOnce"}
_READ = {"clear", "set", "modify", "modifyExternal"}
_WRITE = {
    "oneToClear",
    "oneToSet",
    "oneToToggle",
    "zeroToClear",
    "zeroToSet",
    "zeroToToggle",
    "clear",
    "set",
    "modify",
}
_DEFAULTS = {"size", "access", "protection", "resetValue", "resetMask"}
_DIMENSION = {"dim", "dimIncrement", "dimIndex", "dimName"}
_SHARED = {"name", "description"} | _DIMENSION
_RULES = {"writeConstraint", "modifiedWriteValues", "readAction"}
_LOCATION = {"lsb", "msb", "bitOffset", "bitWidth", "bitRange"}
_TAGS = {
    "device": {
        "vendor",
        "vendorID",
        "name",
        "series",
        "version",
        "description",
        "licenseText",
        "cpu",
        "headerSystemFilename",
        "headerDefinitionsPrefix",
        "addressUnitBits",
        "width",
        "peripherals",
    }
    | _DEFAULTS,
    "peripheral": _SHARED
    | _DEFAULTS
    | {
        "version",
        "alternatePeripheral",
        "groupName",
        "prependToName",
        "appendToName",
        "headerStructName",
        "baseAddress",
        "addressBlock",
        "interrupt",
        "registers",
    },
    "cluster": _SHARED
    | _DEFAULTS
    | {"alternateCluster", "headerStructName", "addressOffset", "cluster", "register"},
    "register": _SHARED
    | _DEFAULTS
    | _RULES
    | {"displayName", "alternateGroup", "alternateRegister", "addressOffset", "dataType", "fields"},
    "field": _SHARED | _LOCATION | _RULES | {"access", "enumeratedValues"},
    "enumeratedValues": {"name", "headerEnumName", "usage", "enumeratedValue"},
    "enumeratedValue": {"name", "description", "value", "isDefault"},
    "writeConstraint": {"writeAsRead", "useEnumeratedValues", "range"},
    "range": {"minimum", "maximum"},
    "addressBlock": {"offset", "size", "usage", "protection"},
}
_WRAPPERS = {"device": "peripherals", "peripheral": "registers", "register": "fields"}
_MEMBERS = {
    "device": {"peripheral"},
    "peripheral": {"register", "cluster"},
    "cluster": {"register", "cluster"},
    "register": {"field"},
}
_REPEATED = {
    "addressBlock",
    "interrupt",
    "cluster",
    "register",
    "enumeratedValues",
    "enumeratedValue",
}
_SCHEMA_LOCATION = "http://www.w3.org/2001/XMLSchema-instance}noNamespaceSchemaLocation"


def _xml(data):
    check(type(data) is bytes and 0 < len(data) <= MAX_BYTES, "SVD expects 1..8388608 bytes")
    check(b"\0" not in data, "expected UTF-8 XML")
    parser = expat.ParserCreate("UTF-8", "}")
    tree = ET.TreeBuilder()
    nodes = depth = 0

    def unsupported(*_):
        raise ValueError("DTD, declared entities and processing instructions are unsupported")

    def start(tag, attrs):
        nonlocal nodes, depth
        nodes += 1
        depth += 1
        check(nodes <= MAX_NODES and depth <= 32, "SVD XML complexity limit")
        check(
            len(tag) <= 64 and "}" not in tag and len(attrs) <= 4,
            "unsupported SVD tag or attributes",
        )
        for key, value in attrs.items():
            check(len(value) <= 512, "SVD attribute too long")
            check(
                (tag == "device" and key in ("schemaVersion", _SCHEMA_LOCATION))
                or (
                    tag in ("peripheral", "register", "cluster", "field", "enumeratedValues")
                    and key == "derivedFrom"
                ),
                "unsupported SVD attribute",
            )
        tree.start(tag, attrs)

    def end(tag):
        nonlocal depth
        node = tree.end(tag)
        depth -= 1
        check(len(node.text or "") <= 65536, "SVD text too long")
        if len(node):
            check(
                not (node.text or "").strip() and all(not (c.tail or "").strip() for c in node),
                "unexpected mixed SVD content",
            )

    def declaration(version, encoding, _):
        check(
            version == "1.0" and (encoding or "utf-8").lower() in ("utf-8", "utf8", "us-ascii"),
            "expected UTF-8 XML 1.0",
        )

    parser.XmlDeclHandler = declaration
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = tree.data
    parser.StartDoctypeDeclHandler = unsupported
    parser.EntityDeclHandler = unsupported
    parser.ExternalEntityRefHandler = unsupported
    parser.ProcessingInstructionHandler = unsupported
    try:
        parser.Parse(data, True)
        root = tree.close()
    except (expat.ExpatError, ET.ParseError, UnicodeError) as error:
        raise ValueError("invalid SVD XML") from error
    check(root.tag == "device", "expected a CMSIS-SVD device")
    check(
        re.fullmatch(r"1\.[0-3](?:\.[0-9]+)?", root.get("schemaVersion", "1.3")),
        "unsupported SVD schema version",
    )
    return root


def _number(value):
    if type(value) is int:
        n = value
    else:
        check(type(value) is str and len(value) <= 68, "expected an SVD integer")
        match = _NUM.fullmatch(value)
        check(match, "invalid SVD integer")
        raw, scale = match.groups()
        if raw.startswith("#"):
            n = int(raw[1:], 2)
        elif raw[:2].lower() in ("0x", "0b"):
            n = int(raw, 0)
        else:
            n = int(raw)
        if scale:
            n <<= 10 * ("kmgt".index(scale.lower()) + 1)
    check(0 <= n <= _MAX_NUMBER, "integer outside unsigned 64-bit range")
    return n


def _text(node):
    check(not len(node), "unexpected nested SVD property")
    return (node.text or "").strip()


def _properties(node):
    tags = _TAGS[node.tag]
    props = {}
    for el in node:
        tag = el.tag
        check(tag in tags, f"unsupported SVD property {node.tag}.{tag}")
        if tag in _REPEATED:
            continue
        check(tag not in props, "duplicate SVD property " + tag)
        if tag not in ("peripherals", "registers", "fields", "cpu", "writeConstraint", "range"):
            text = _text(el)
            if tag not in ("description", "licenseText"):
                check(0 < len(text) <= 512, "empty or oversized SVD property " + tag)
            props[tag] = text
        else:
            props[tag] = el
    return props


def _blocks(peripheral):
    """Validate address intervals without deriving any addresses from their sizes."""
    blocks = []
    for el in peripheral.findall("addressBlock"):
        props = _properties(el)
        start, size = _number(props.get("offset")), _number(props.get("size"))
        usage, protection = props.get("usage"), props.get("protection")
        check(usage in ("registers", "buffer", "reserved"), "invalid address block usage")
        check(protection in (None, "s", "n", "p"), "unsupported block protection")
        check(size and start + size <= 1 << 64 and len(blocks) < 64, "invalid address block")
        blocks.append((start, start + size, usage, protection))
    blocks.sort(key=lambda b: b[0])
    check(all(a[1] <= b[0] for a, b in zip(blocks, blocks[1:])), "overlapping address blocks")
    return tuple(blocks)


def _cpu(cpu):
    if cpu is None:
        return None, None
    check(cpu.find("sauRegionsConfig") is None, "unsupported address security regions")
    names, ends = cpu.findall("name"), cpu.findall("endian")
    check(len(names) <= 1 and len(ends) <= 1, "duplicate CPU metadata")
    name = _text(names[0]) if names else None
    check(name is None or 0 < len(name) <= 96 and name.isprintable(), "invalid CPU name")
    endian = _text(ends[0]) if ends else None
    check(endian in (None, "little", "big", "selectable", "other"), "unsupported CPU endianness")
    return name, endian


def _name(value):
    check(
        type(value) is str and len(value) <= 96 and _IDENTIFIER.fullmatch(value),
        "unsupported SVD identifier",
    )
    return value


def _dimensions(props):
    name = props.get("name")
    if "dim" not in props:
        check(not (_DIMENSION & props.keys()), "incomplete SVD array")
        return [(_name(name), 0)]
    count, step = _number(props["dim"]), _number(props.get("dimIncrement"))
    check(
        1 <= count <= MAX_DIM and step > 0 and name.count("%s") == 1,
        "invalid SVD array or dimension limit",
    )
    labels = props.get("dimIndex")
    if labels is None:
        indices = map(str, range(count))
    elif match := re.fullmatch(r"(\d{1,10})-(\d{1,10})", labels):
        lo, hi = map(int, match.groups())
        check(hi - lo + 1 == count, "bad dimIndex range")
        indices = map(str, range(lo, hi + 1))
    elif match := re.fullmatch(r"([a-zA-Z])-([a-zA-Z])", labels):
        lo, hi = map(ord, match.groups())
        check(hi - lo + 1 == count, "bad dimIndex range")
        indices = map(chr, range(lo, hi + 1))
    else:
        indices = [v.strip() for v in labels.split(",")]
        check(
            len(indices) == count and all(_ENUM_NAME.fullmatch(v) for v in indices),
            "bad dimIndex list",
        )
    return [(_name(name.replace("%s", v)), _number(i * step)) for i, v in enumerate(indices)]


def _range(props):
    keys = props.keys() & _LOCATION
    if keys == {"bitOffset", "bitWidth"}:
        return _number(props["bitOffset"]), _number(props["bitWidth"])
    if keys == {"bitRange"}:
        m = re.fullmatch(r"\[(\d{1,2}):(\d{1,2})\]", props["bitRange"])
        check(m, "invalid bitRange")
        high, low = map(int, m.groups())
    else:
        check(keys == {"msb", "lsb"}, "provide exactly one complete field range")
        low, high = _number(props["lsb"]), _number(props["msb"])
    return low, high - low + 1


def _constraint(props, width):
    if "writeConstraint" not in props:
        return None
    constraint = _properties(props["writeConstraint"])
    check(len(constraint) == 1, "invalid write constraint")
    key, arg = next(iter(constraint.items()))
    if key == "range":
        bounds = _properties(arg)
        lo, hi = _number(bounds.get("minimum")), _number(bounds.get("maximum"))
        check(lo <= hi < 1 << width, "write range outside width")
        return {"minimum": lo, "maximum": hi}
    check(arg in ("true", "1"), "unsupported write constraint")
    return {key: True}


def _effects(props):
    read, write = props.get("readAction"), props.get("modifiedWriteValues")
    check(read is None or read in _READ, "unsupported readAction")
    check(write is None or write in _WRITE, "unsupported modifiedWriteValues")
    return read, write


def _defaults(props, parent):
    inherited = {**parent, **{k: props[k] for k in _DEFAULTS if k in props}}
    for key in ("size", "resetValue", "resetMask"):
        if key in inherited:
            inherited[key] = _number(inherited[key])
    bits = inherited.get("size")
    if bits in (8, 16, 32, 64):
        for key in ("resetValue", "resetMask"):
            if key in props:
                check(inherited[key] < 1 << bits, "reset property outside declared size")
    check(inherited.get("access") in _ACCESS | {None}, "unsupported SVD access")
    check(inherited.get("protection") in (None, "s", "n", "p"), "unsupported protection")
    return inherited


def _brief(props):
    return " ".join(props.get("description", "")[:512].split())[:192]


def _page(rows, limit, start):
    check(
        type(limit) is int
        and 1 <= limit <= MAX_PAGE
        and type(start) is int
        and 0 <= start <= MAX_ROWS,
        "invalid SVD page",
    )
    return {
        "total": len(rows),
        "start": start,
        "next": start + limit if start + limit < len(rows) else None,
        "records": rows[start : start + limit],
    }


class _Loader:
    """Source definitions stay shared. Only checked instances become map records."""

    def __init__(self, root, output):
        self.map = output
        self.raw = {}
        self.resolved = {}
        self.enums = {}
        self.enum_refs = defaultdict(list)
        self.enum_cache = {}
        self.work = 0
        self.peripherals = set()
        self.containers = set()
        self.addresses = defaultdict(list)
        roots = self._collect(root, "")
        check(roots, "no SVD peripherals")
        self._expand(roots, "", 0, 0, _defaults(_properties(root), {}))
        check(self.map._fields, "no SVD registers")
        for path, fields in self.map._fields.items():
            reg = self.map._records[path]
            aliases = {p for n in self._coverage(reg) for p in self.addresses[n] if p != path}
            alias_read = alias_write = False
            if aliases:
                self._charge(len(aliases))
                reg["warnings"].append("ambiguous_address")
                self.map._aliases[path] = sorted(aliases)
                alias_read = any("read_action" in self.map._records[p]["warnings"] for p in aliases)
                alias_write = any(
                    "modified_write" in self.map._records[p]["warnings"]
                    or "write_once" in self.map._records[p]["warnings"]
                    for p in aliases
                )
                if alias_read:
                    reg["warnings"].append("alias_read_action")
                if alias_write:
                    reg["warnings"].append("alias_write_effect")
            for item in (path, *fields):
                row = self.map._records[item]
                row["alias_count"] = len(aliases)
                row["read_side_effect"] |= alias_read
                row["write_side_effect"] |= alias_write
                enums = self.map._values.get(item, ())
                self.map._search[item] = " ".join(
                    t
                    for t in (
                        item,
                        row["description"],
                        row["access"],
                        row["readAction"],
                        row["modifiedWriteValues"],
                        "read" + row["readAction"] if row["readAction"] else "",
                        "write" + row["modifiedWriteValues"] if row["modifiedWriteValues"] else "",
                        *row["warnings"],
                        *(entry["name"] for entry in enums),
                    )
                    if t
                ).casefold()

    def _charge(self, count):
        self.work += count
        check(self.work <= 300000, "SVD expansion limit")

    def _collect(self, parent, prefix):
        wrapper = _WRAPPERS.get(parent.tag)
        source = parent.find(wrapper) if wrapper else parent
        if source is None:
            return ()
        check(len(source), "empty SVD collection")
        keys = []
        for node in source:
            if node.tag not in _MEMBERS[parent.tag]:
                check(not wrapper, f"unexpected member of {wrapper}")
                continue
            props = _properties(node)
            if node.tag in ("register", "cluster"):
                check("addressOffset" in props, "missing SVD address offset")
            elif node.tag == "peripheral":
                check("baseAddress" in props, "missing SVD base address")
            if node.tag == "peripheral" and (blocks := _blocks(node)):
                props["_blocks"] = blocks
            name = props.get("name")
            check(name and len(name) <= 96, "expected an SVD name")
            _name(name.replace("%s", "A"))
            if "alternateGroup" in props:
                name += "@" + _name(props["alternateGroup"])
            key = prefix + name
            check(key not in self.raw and len(key) <= 256, "duplicate or oversized SVD path")
            keys.append(key)
            groups = tuple(node.findall("enumeratedValues"))
            check(len(groups) <= 2, "too many enumeration groups")
            for group in groups:
                if group.find("name") is not None:
                    enum_name = _name(_text(group.find("name")))
                    location = key + "." + enum_name
                    check(location not in self.enums, "duplicate named enumeration")
                    self.enums[location] = group
                    parts = location.split(".")
                    for i in range(len(parts)):
                        self.enum_refs[".".join(parts[i:])].append(group)
            children = self._collect(node, key + ".") if node.tag in _MEMBERS else ()
            self.raw[key] = (node.tag, node.get("derivedFrom"), props, children, groups)
        return tuple(keys)

    def _resolve(self, key, stack=()):
        if key in self.resolved:
            return self.resolved[key]
        check(
            key in self.raw and key not in stack and len(stack) < 24,
            "invalid or cyclic derivedFrom",
        )
        tag, base, props, children, groups = self.raw[key]
        if base is not None:
            target = base if "." in base else key[: -len(key.split(".")[-1])] + base
            old, properties, members, values = self._resolve(target, stack + (key,))
            check(old == tag, "derivedFrom type mismatch")
            check(not (children and members), "unsupported partial member override")
            check(not (groups and values), "unsupported enumeration group override")
            check(
                "_blocks" not in props or "_blocks" not in properties,
                "unsupported address block override",
            )
            children = children or members
            groups = groups or values
            # A different bit representation replaces the full inherited position.
            if (_LOCATION & props.keys()) - properties.keys():
                properties = {k: v for k, v in properties.items() if k not in _LOCATION}
            props = {**properties, **props}
        self.resolved[key] = (tag, props, children, groups)
        return self.resolved[key]

    def _enum_group(self, group, width, stack=()):
        key = (group, width)
        if key in self.enum_cache:
            return self.enum_cache[key]
        check(group not in stack and len(stack) < 24, "cyclic or deep enumeration")
        ref = group.get("derivedFrom")
        if ref is not None:
            choices = self.enum_refs.get(ref, ())
            check(
                not len(group) and len(choices) == 1, "unknown, ambiguous or overridden enumeration"
            )
            values = self._enum_group(choices[0], width, stack + (group,))
            self.enum_cache[key] = values
            return values
        meta = _properties(group)
        usage = meta.get("usage", "read-write")
        check(usage in ("read", "write", "read-write"), "unsupported enumeration usage")
        values = []
        defaults = 0
        for node in group.findall("enumeratedValue"):
            props = _properties(node)
            name = props.get("name")
            check(
                name and len(name) <= 96 and _ENUM_NAME.fullmatch(name), "invalid enumeration name"
            )
            item = {"name": name, "usage": usage, "description": _brief(props)}
            if "isDefault" in props:
                check(
                    props["isDefault"] in ("1", "true") and "value" not in props,
                    "invalid enum default",
                )
                item["default"] = True
                defaults += 1
            else:
                token = props.get("value")
                mask = (1 << width) - 1
                check(token, "missing enum value")
                wildcard = re.fullmatch(r"(?:#|0[bB])([01xX]+)", token)
                if wildcard:
                    digits = wildcard[1].lower()
                    check(len(digits) <= width, "binary enum outside field")
                    value = int(digits.replace("x", "0"), 2)
                    mask ^= int("".join("1" if c == "x" else "0" for c in digits), 2)
                else:
                    value = _number(token)
                check(value <= mask and not value & ~mask, "enum outside field width")
                item.update(value=value, mask=mask)
            values.append(item)
        check(1 <= len(values) <= 512 and defaults <= 1, "invalid enum count")
        self.enum_cache[key] = values
        return values

    def _expand(self, keys, prefix, base, current, inherited, stack=()):
        for key in keys:
            check(key not in stack and len(stack) < 24, "cyclic or deep SVD container")
            tag, props, children, _ = self._resolve(key)
            defaults = _defaults(props, inherited)
            instances = _dimensions(props)
            self._charge(len(instances))
            for part, increment in instances:
                if "alternateGroup" in props:
                    part += "@" + _name(props["alternateGroup"])
                path = prefix + part
                check(len(path) <= 256, "SVD path too long")
                check(
                    path not in self.containers and path not in self.map._records,
                    "duplicate expanded SVD member",
                )
                if tag in ("peripheral", "cluster"):
                    self.containers.add(path)
                if tag == "peripheral":
                    addr = _number(_number(props.get("baseAddress")) + increment)
                    self.peripherals.add(path)
                    blocks = props.get("_blocks", ())
                    check(not blocks or addr + blocks[-1][1] <= 1 << 64, "address block overflow")
                    defaults["_blocks"] = blocks
                    self._expand(children, path + ".", addr, addr, defaults, stack + (key,))
                else:
                    addr = _number(current + _number(props.get("addressOffset")) + increment)
                    if tag == "cluster":
                        check(children, "empty SVD cluster")
                        self._expand(children, path + ".", base, addr, defaults, stack + (key,))
                    else:
                        self._register(path, base, addr, props, children, defaults)

    def _coverage(self, row):
        n = row["bytes"] if self.map.byte_addressable else 1
        check(row["address"] + n <= 1 << 64, "SVD register end overflow")
        return range(row["address"], row["address"] + n)

    def _add(self, row):
        check(len(self.map._records) < MAX_ROWS, "too many SVD records")
        check(
            len(row["path"]) <= 256 and row["path"] not in self.map._records,
            "duplicate or oversized expanded SVD path",
        )
        self.map._records[row["path"]] = row

    def _register(self, path, base, addr, props, children, defaults):
        bits = defaults.get("size")
        check(bits in (8, 16, 32, 64), "missing or unsupported register size")
        mask = (1 << bits) - 1
        read, write = _effects(props)
        flags = []
        protection = defaults.get("protection")
        blocks = defaults.get("_blocks")
        if blocks:
            offset = addr - base
            for lo, hi, usage, block_protection in blocks:
                if lo <= offset and offset + bits // 8 <= hi:
                    check(usage == "registers", "register in non-register address block")
                    check(
                        not protection or not block_protection or protection == block_protection,
                        "conflicting address block protection",
                    )
                    protection = protection or block_protection
                    break
            else:
                check(not self.map.byte_addressable, "register outside address block")
                flags.append("address_block_mismatch")
        row = {
            "path": path,
            "kind": "register",
            "register": path,
            "base": base,
            "offset": addr - base,
            "address": addr,
            "endian": self.map.endian,
            "address_unit_bits": self.map.address_unit_bits,
            "byte_addressable": self.map.byte_addressable,
            "register_bits": bits,
            "bits": bits,
            "bytes": bits // 8,
            "lsb": 0,
            "mask": mask,
            "access": defaults.get("access"),
            "protection": protection,
            "readAction": read,
            "modifiedWriteValues": write,
            "writeConstraint": _constraint(props, bits),
            "description": _brief(props),
            "warnings": flags,
        }
        for key in ("resetValue", "resetMask"):
            value = defaults.get(key)
            if value is not None:
                check(
                    value <= mask or key == "resetMask" and key not in props,
                    "reset property outside register",
                )
                row[key] = value & mask
        self._add(row)
        for n in self._coverage(row):
            check(len(self.addresses[n]) < 64, "too many aliases at one address")
            self.addresses[n].append(path)
        fields = []
        self.map._fields[path] = fields
        used = 0
        for key in children:
            _, meta, _, groups = self._resolve(key)
            lsb, width = _range(meta)
            check(width >= 1 and lsb + width <= bits, "field outside register")
            access = meta.get("access", row["access"])
            check(access is None or access in _ACCESS, "unsupported field access")
            f_read, f_write = _effects(meta)
            constraint = _constraint(meta, width)
            values = []
            usages = set()
            for group in groups:
                enumerations = self._enum_group(group, width)
                usages.add(enumerations[0]["usage"])
                values.extend(enumerations)
            check(len(groups) < 2 or usages == {"read", "write"}, "ambiguous enum usage")
            if constraint and constraint.get("useEnumeratedValues"):
                check(usages & {"write", "read-write"}, "missing writable enumeration")
            parts = _dimensions(meta)
            self._charge(len(parts) * (1 + len(values)))
            for name, bump in parts:
                low = lsb + bump
                check(low + width <= bits and len(fields) < 128, "field range or count limit")
                fieldmask = ((1 << width) - 1) << low
                if used & fieldmask and "overlapping_fields" not in flags:
                    flags.append("overlapping_fields")
                used |= fieldmask
                full = path + "." + name
                field = {
                    **row,
                    "path": full,
                    "kind": "field",
                    "bits": width,
                    "lsb": low,
                    "mask": fieldmask,
                    "description": _brief(meta),
                    "access": access,
                    "readAction": f_read or read,
                    "modifiedWriteValues": f_write or write,
                    "writeConstraint": constraint,
                    "enum_count": len(values),
                }
                for prop in ("resetValue", "resetMask"):
                    if prop in row:
                        field[prop] = (row[prop] & fieldmask) >> low
                self._add(field)
                fields.append(full)
                if values:
                    self.map._values[full] = values
        group = [row] + [self.map._records[k] for k in fields]
        permissions = {k["access"] for k in group}
        if not self.map.byte_addressable:
            flags.append("non_byte_addressing")
        if None in permissions:
            flags.append("unspecified_access")
        if len(permissions) > 1:
            flags.append("mixed_access")
        if permissions & {"writeOnce", "read-writeOnce"}:
            flags.append("write_once")
        if any(k["writeConstraint"] for k in group):
            flags.append("write_constraint")
        if any(k["readAction"] for k in group):
            flags.append("read_action")
        if any(k["modifiedWriteValues"] for k in group):
            flags.append("modified_write")
        for item in group:
            item["read_side_effect"] = "read_action" in flags
            item["write_side_effect"] = "modified_write" in flags or "write_once" in flags
        row.update(field_count=len(fields), unmapped_mask=mask ^ used)


class Svd:
    """Immutable address metadata from host-supplied bytes. Nothing opens a port."""

    def __init__(self, data):
        root = _xml(data)
        props = _properties(root)
        device = props.get("name")
        check(device and len(device) <= 96 and device.isprintable(), "invalid SVD device name")
        self.address_unit_bits = _number(props.get("addressUnitBits"))
        check(self.address_unit_bits in (8, 16, 32, 64), "unsupported SVD address units")
        self.byte_addressable = self.address_unit_bits == 8
        cpu, self.endian = _cpu(props.get("cpu"))
        data_width = _number(props["width"]) if "width" in props else None
        check(data_width is None or 1 <= data_width <= 1024, "unsupported CPU bus width")
        self._records = {}
        self._aliases = {}
        self._fields = {}
        self._values = {}
        self._search = {}
        loader = _Loader(root, self)
        self._addresses = loader.addresses
        self._names = sorted(self._records, key=self._key)
        self._info = {
            "schema": SCHEMA,
            "name": device,
            "vendor": props.get("vendor"),
            "version": props.get("version"),
            "cpu": cpu,
            "endian": self.endian,
            "bus_width": data_width,
            "sha256": hashlib.sha256(data).hexdigest(),
            "address_unit_bits": self.address_unit_bits,
            "byte_addressable": self.byte_addressable,
            "peripherals": len(loader.peripherals),
            "registers": len(self._fields),
            "fields": len(self._records) - len(self._fields),
            "records": len(self._records),
            "scope": "Passive SVD metadata and caller-supplied values only.",
        }

    def _key(self, path):
        r = self._records[path]
        return r["address"], r["register"], r["kind"] == "field", r["lsb"], path

    def info(self):
        return self._info.copy()

    def _get(self, path):
        check(type(path) is str and path in self._records, "unknown SVD path")
        return self._records[path]

    def _summary(self, path):
        row = self._records[path].copy()
        row["warnings"] = row["warnings"].copy()
        if row["writeConstraint"]:
            row["writeConstraint"] = row["writeConstraint"].copy()
        if row["kind"] == "field":
            reg = self._records[row["register"]]
            for key in ("access", "readAction", "modifiedWriteValues", "writeConstraint"):
                if key == "writeConstraint" and reg[key] is not None:
                    row["register_writeConstraint"] = reg[key].copy()
                elif reg[key] != row[key]:
                    row["register_" + key] = reg[key]
        return row

    def find(self, query="", address=None, limit=12, start=0):
        """Filter by paths, enums, descriptions, access and effects. bit:N selects fields."""
        check(type(query) is str and len(query) <= 128, "expected a short SVD query")
        terms = query.casefold().split()
        check(len(terms) <= 8, "too many SVD search terms")
        selectors = [t for t in terms if t.startswith("bit:")]
        bit = None
        if selectors:
            check(len(selectors) == 1, "choose one register bit")
            bit = _number(selectors[0][4:])
            check(bit < 64, "invalid register bit")
            terms.remove(selectors[0])
        if address is not None:
            regs = self._addresses.get(_number(address), ())
            candidates = sorted((p for r in regs for p in (r, *self._fields[r])), key=self._key)
        else:
            candidates = self._names
        paths = []
        for path in candidates:
            if not query.strip() and path not in self._fields:
                continue
            if bit is not None and (
                path in self._fields or not (self._records[path]["mask"] & (1 << bit))
            ):
                continue
            if all(word in self._search[path] for word in terms):
                paths.append(path)
        page = _page(paths, limit, start)
        page["records"] = [self._summary(name) for name in page["records"]]
        return page

    def get(self, path, limit=16, start=0):
        """Resolve an exact path with a page of field paths or enumerations."""
        self._get(path)
        row = self._summary(path)
        aliases = self._aliases.get(row["register"], [])
        if aliases:
            row["aliases"] = aliases[:8]
        if path in self._fields:
            page = _page(self._fields[path], limit, start)
            row["fields"] = page["records"]
        else:
            page = _page(self._values.get(path, []), limit, start)
            row["enumerations"] = [v.copy() for v in page["records"]]
        row.update(total=page["total"], next=page["next"])
        return row

    def _decode_field(self, path, word):
        row = self._records[path]
        value = (word & row["mask"]) >> row["lsb"]
        result = {
            k: row[k]
            for k in ("path", "lsb", "bits", "mask", "access", "readAction", "modifiedWriteValues")
        }
        result["value"] = value
        if path in self._values:
            choices = self._values[path]
            matches = [v for v in choices if "value" in v and value & v["mask"] == v["value"]]
            seen = {m["usage"] for m in matches}
            matches.extend(v for v in choices if v.get("default") and v["usage"] not in seen)
            result["matches"] = [{"name": v["name"], "usage": v["usage"]} for v in matches[:8]]
            result["match_count"] = len(matches)
        return result

    def decode(self, path, value, limit=16, start=0):
        """Interpret one user-supplied full register value, including for a field path."""
        meta = self._get(path)
        word = _number(value)
        check(word < 1 << meta["register_bits"], "value outside SVD register width")
        out = {
            "path": path,
            "register": meta["register"],
            "address": meta["address"],
            "word": word,
            "warnings": meta["warnings"].copy(),
            "read_side_effect": meta["read_side_effect"],
            "write_side_effect": meta["write_side_effect"],
        }
        if path not in self._fields:
            _page((), limit, start)
            out.update(self._decode_field(path, word))
        else:
            page = _page(self._fields[path], limit, start)
            out.update(
                value=word,
                total=page["total"],
                next=page["next"],
                fields=[self._decode_field(p, word) for p in page["records"]],
            )
        return out
