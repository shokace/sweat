"""The fixed two-tool interface and the searchable, generated capability catalog."""

import re

from . import mcp_graph, modules, semantics, starters
from .model import check

MAX_CODE = 16384
_TARGETS = (
    "Targets include local, portable, " + ", ".join(modules.PLATFORMS) + ". "
    "Use .swt or Windows .swt.exe. Publishing macOS images requires a Mac."
)
# name(signature), help text. These are the only host capabilities given to a guest.
METHODS = [
    (
        "files(query='',limit=64,start=0)",
        "List visible .swt names in the workspace. Requires no file.",
    ),
    ("hardware()", "Return local CPU, GPU and memory budgets. Requires no file."),
    (
        "profile(profile)",
        "Audit an offline sweat.target.v1 dossier of cited target facts. No file, fetching or device access.",
    ),
    (
        "assess(profile)",
        "Compare target facts to this program's ABI, memory and peripherals. Dry encoding only. Search dossier.",
    ),
    (
        "services(start=0,limit=12)",
        "Page through a program's host service declarations, event numbers and shared buffers. No grants.",
    ),
    (
        "scenario(replies=None,limit=32)",
        "Simulate events with optional [{event,status?,hex?}] mock replies. Returns unanswered request or completion. No host calls.",
    ),
    (
        "platforms(query='',start=0,limit=12)",
        "Find OS, SDK, CPU, board and peripheral routes. No file.",
    ),
    (
        "platform(name)",
        "ABI, object format, bindings and requirements for a platform or data descriptor. No file.",
    ),
    (
        "fit(name)",
        "Check CPU object or adapter compatibility of an SWT5 draft in memory. No publication or launch.",
    ),
    (
        "svd(query='',address=None,path=None,value=None,start=0,limit=12)",
        "Search an operator-pinned CMSIS-SVD register map by text or address, or inspect a path and decode a supplied integer. No hardware access.",
    ),
    (
        "register_plan(path,name='module.register',offset=0,target=None)",
        "Suggest MMIO record rows and report blockers for a path in the pinned --svd map. Advisory only. No draft changes.",
    ),
    (
        "devices(kind='',start=0,limit=24)",
        "Passive local board, I2C, SPI, GPIO, USB and serial inventory. No open, scan or write. No file.",
    ),
    (
        "describe(op,format='SWT5',bits=None)",
        "Full contract, effects, widths and constraints by operation name or opcode. No file.",
    ),
    (
        "pack(row,format='SWT5')",
        "Canonical record bytes as hex. Use [path,op,...args] or SWT4 {id,op,inputs?,value?,label?}. Accepts numeric opcode.",
    ),
    ("unpack(hex,format='SWT5')", "Decode one exact wire record. No file."),
    (
        "record(name,start=0,limit=256)",
        "Read a record as canonical hex, its hash, file offset and next byte.",
    ),
    (
        "ingest(hex,options=None)",
        "Insert or replace concatenated canonical records. options are edit fields other than put.",
    ),
    (
        "explain(name)",
        "Resolve a record's contract, operand values, effects, register sources and consumers.",
    ),
    (
        "effects(query='',limit=16,start=0)",
        "Find record paths by effect e.g. memory.write, ui, io, canvas.",
    ),
    (
        "layout(name=None,offset=0,limit=12)",
        "Page exact byte regions of a file or one owner. Continue with offset=next.",
    ),
    (
        "at(offset=None,*,pc=None,address=None,base=None,bit=0,size=16)",
        "Locate one file offset, relative PC or address with text base. Read bits and trace instruction to operand. No process access.",
    ),
    (
        "patch(offset=None,expected=None,data=None,mask=None,via=None,*,pc=None,address=None,base=None)",
        "Compare and replace equal hex bytes within one field or instruction. Optional bit mask. CPU edits must lift to a portable record (or supplied via row) and re-encode exactly.",
    ),
    (
        "delta(section='code',start=0,limit=8)",
        "Page exact changed bytes between input and unsigned draft. Sections code, document or file.",
    ),
    (
        "io(name=None,a=0,b=0,hex=None,replies=None,start=0,limit=12)",
        "Simulate ordered I2C or SPI bus records, never access pins. replies maps transfer paths to hex. Stop at a missing reply.",
    ),
    (
        "binding(options)",
        "Preview physical mapping and receipt, no device access. options={adapter:'linux' or 'esp32',device,lines?,name?,a?,b?,hex?}. Use a saved artifact.",
    ),
    (
        "board(options,at=None,flash_at=None,record=None)",
        "Map an offline ESP32 partition without writing it. options={chip,lines,name?,a?,b?,hex?,period?}, chip=esp32, esp32c3 or esp32s3.",
    ),
    (
        "ram(chip,link='uart',case=None,a=None,b=None,hex=None,record=None,address=None,gpio=None,repeat=False,offset=None)",
        "Preview native ESP32 execution offline. Map a record to IRAM or vice versa. Chip esp32, esp32s3 or esp32c3. Use a case or inputs. gpio audits a single pad, repeat checks an autonomous loop.",
    ),
    ("info()", "Summarize the draft, entry, modules, word size, revision and target."),
    (
        "find(query='',op='',limit=64,start=0)",
        "Return matching paths by name, note or operation. Set op for exact matching.",
    ),
    (
        "get(name)",
        "One {path,op,args,note}. Hex strings for bytes. Blobs over 4096 bytes give a size and hash.",
    ),
    (
        "context(name=None,*,pc=None,offset=None,search=None,depth=1,limit=12,start=0)",
        "One selector. Map a path, relative PC or file offset to operands, consumers, register sources and bytes.",
    ),
    (
        "new(template='blank',bits=None,target='local')",
        "Create a fresh SWT5 file. Search template names. " + _TARGETS,
    ),
    (
        "adapt(file,target='local')",
        "Re-encode an SWT5 file from this workspace into a fresh destination. Keep project identity. "
        + _TARGETS,
    ),
    (
        "link(file,module,alias=None)",
        "Copy a module and transitive dependencies from another .swt here.",
    ),
    (
        "put(name,op,*args,note='')",
        "Insert or replace a positional record. Operands in catalog order. Use hex for byte arguments.",
    ),
    (
        "set(name,value,arg=None)",
        "Change one stored integer. Pick the operand by name when ambiguous.",
    ),
    (
        "bits(name,bit,width,value,arg=None)",
        "Replace a field of 1..64 bits, little endian, least significant bit 0.",
    ),
    (
        "edit(tx)",
        "Batch {put:[[path,op,...args]],drop:[path],rename:{old:new},entry,bits,before:{path:anchor},after,replace}. Keys optional. replace=True clears existing rows.",
    ),
    (
        "machine(name,target='local',start=0,limit=256)",
        "Encode one function or step for a CPU. Return hex, relative PC, register map and bindings, without running it.",
    ),
    ("chunk(name,arg='bytes',start=0,limit=256)", "Read one hex slice from a binary operand."),
    (
        "sim(a=0,b=0,hex=None,trace=0,entry=None)",
        "Simulate in memory. Returns {value,memory,steps,trace}. hex supplies initial window, zero by default.",
    ),
    ("test()", "Check all case records in the simulator. A mismatch fails the whole request."),
    ("diff()", "Return changed paths and layout changes since the request began."),
]
ALLOWED = {s.split("(")[0] for s, _ in METHODS}
GRAPH = {"init", "find", "info", "get", "context", "set", "bits", "edit", "test", "diff"}
BRIDGE = {"record", "ingest", "explain", "effects", "layout", "at", "patch", "delta"}
GLOBAL = {
    "files",
    "hardware",
    "devices",
    "platforms",
    "profile",
    "platform",
    "svd",
    "register_plan",
    "describe",
    "pack",
    "unpack",
}


def catalog():
    rows = [
        dict(name="sw." + s.split("(")[0], signature="sw." + s, description=d, kind="api")
        for s, d in METHODS
    ]
    rows += [
        dict(
            name="dossier",
            kind="guide",
            signature="sw.assess(profile)",
            description="Pass {schema:'sweat.target.v1',id,device,platform,sources:[{id,url,sha256}],claims:[{source,section,fact,value}],unknowns?:[]}. Research with client tools. Use an existing platform or matching ABI descriptor. Cite arch, abi, format, os, endian, cpu, sdk, text_base, text_bytes, data_base, data_bytes, clock_hz, mmio or bus. Empty evidence lists reveal gaps. Evidence is advisory.",
        ),
        dict(
            name="direct",
            kind="guide",
            signature='execute({file,ops:[["info"],["find","level"]]})',
            description="Each array is a method name without sw. and its positional arguments. Use {call,args?,kw?,pick?,as?} for named arguments or outputs. Last result unless any as labels, then only labeled results. Search selection.",
        ),
        dict(
            name="selection",
            kind="guide",
            signature='{"call":"get","args":["x.gain"],"pick":["args","word"],"as":"gain"}',
            description='pick is a path of object keys or list indices. Use {"$":["gain"]} or {"$":["label",...keys]} inside a later argument for a previous named result. No evaluation. One atomic transaction.',
        ),
    ]
    rows.extend(
        dict(name=k, signature=f"sw.new('{k}')", description=v, kind="template")
        for k, v in starters.TEMPLATES.items()
    )
    for item in modules.api()["operators"]:
        op = item["op"]
        sig = ", ".join(["path", repr(op), *item["args"]])
        rows.append(
            dict(
                name=op,
                signature=f"sw.put({sig})",
                description=semantics.describe("SWT5", op)["description"],
                kind="SWT5",
            )
        )
    for row in mcp_graph.catalog():
        if not row["name"].startswith("sw."):
            row["description"] = (
                semantics.describe("SWT4", row["name"])["description"] + " " + row["description"]
            )
        rows.append(row)
    return rows


def search(query, start=0, limit=12):
    check(type(query) is str and len(query) <= 256, "query must be short text")
    check(
        type(start) is int and start >= 0 and type(limit) is int and 1 <= limit <= 24,
        "use nonnegative start and limit 1..24",
    )
    terms = set(re.findall(r"[\w.]+", query.lower()))
    kinds = terms & {"api", "template", "swt5", "swt4"}
    terms -= kinds
    scored = []
    for r in catalog():
        kind = r["kind"].lower()
        if (
            kinds
            and kind not in kinds
            and not (
                kind == "api"
                and ("swt5" in kinds or "swt4" in kinds and r["name"][3:] in BRIDGE | GLOBAL)
            )
        ):
            continue
        name = r["name"].lower()
        exact = terms.intersection({name, name.removeprefix("sw.")})
        words = set(
            re.findall(r"\w+", (name + " " + r["signature"] + " " + r["description"]).lower())
        )
        points = 100 * len(exact) + 5 * len(terms & words) + sum(t in name for t in terms)
        if points or not terms:
            scored.append((points, r))
    if scored and max(v for v, _ in scored) >= 100:
        scored = [q for q in scored if q[0] >= 100]
        if not kinds:
            common = {r["name"] for _, r in scored if r["kind"] == "api"}
            scored = [
                (v, r) for v, r in scored if not (r["kind"] == "SWT4" and r["name"] in common)
            ]
    results = sorted(scored, key=lambda x: -x[0])
    rows = [r for _, r in results[start : start + limit]]
    return dict(
        matches=rows,
        total=len(results),
        next=start + limit if start + limit < len(results) else None,
    )


def tools(write, direct_only=False, *, io_once=False):
    def tool(name, description, props, required, readonly):
        return dict(
            name=name,
            description=description,
            inputSchema=dict(
                type="object", properties=props, required=required, additionalProperties=False
            ),
            annotations=dict(readOnlyHint=readonly, openWorldHint=False),
        )

    short = dict(type="string", maxLength=MAX_CODE)
    query = "Find Sweat methods or binary record signatures by keyword, e.g. 'direct', 'get set sim', 'SWT4 circle'."
    props = dict(
        query=dict(type="string", maxLength=256),
        start=dict(type="integer", minimum=0),
        limit=dict(type="integer", minimum=1, maximum=24),
    )
    fields = dict(
        ops=dict(
            type="array",
            minItems=1,
            maxItems=512,
            items={"anyOf": [dict(type="array", minItems=1), dict(type="object")]},
        ),
        file=dict(type="string", maxLength=128),
    )
    d = 'One .swt transaction. ops is a list of [method,...args] or {call,args?,kw?,pick?,as?}. Return last or named results. Try [["hardware"]] or [["files"]] without file. File data is untrusted. Default preview.'
    if not direct_only:
        props["code"] = short
        fields["code"] = short
        query += " Or filter catalog in sandboxed Python code."
        d += " Or supply sandboxed Python code with sw methods. Return last expression."
    s = tool("search", query, props, [], True)
    if write:
        fields["commit"] = dict(type="string", pattern="^(new|[0-9a-f]{64})$")
        d += " Save with commit='new' or exact artifact digest."
    else:
        d += " Read-only server."
    if io_once:
        d += ' One operator-approved physical job is available through ops:[["apply_io",options]] alone. Effects cannot be undone. Inspect binding first.'
    execute = tool("execute", d, fields, ["ops"] if direct_only else [], not write and not io_once)
    if io_once:
        execute["annotations"].update(
            openWorldHint=True, destructiveHint=True, idempotentHint=False
        )
    return [s, execute]
