"""Data-only tool batches for AI clients. There is no expression evaluator here.

Each step invokes one existing host capability. A bound result can be passed
unchanged (or selected by an explicit key path) into another call. No tool
input becomes a callable, a plan, an executable or a publish operation.
"""

import json
import re

from . import mcp_stdio
from .model import check

MAX_BATCH = 256 << 10
MAX_OPS = 512
LABEL = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,47}")


def parse(data):
    check(len(data) <= MAX_BATCH, "direct input exceeds 256 KiB")
    try:
        return json.loads(
            data.decode("utf-8"),
            parse_float=mcp_stdio._number,
            parse_int=mcp_stdio._integer,
            parse_constant=mcp_stdio._number,
            object_pairs_hook=mcp_stdio._object,
        )
    except (ValueError, RecursionError):
        raise ValueError("use a JSON array with distinct object keys") from None


def select(value, path):
    check(type(path) is list and len(path) <= 32, "use a key path of up to 32 elements")
    for key in path:
        if type(key) is int:
            check(type(value) is list and 0 <= key < len(value), "no such result index")
        else:
            check(type(key) is str and type(value) is dict and key in value, "no such result key")
        value = value[key]
    return value


def resolve(value, saved):
    if type(value) is dict:
        if "$" in value:
            path = value["$"]
            check(
                len(value) == 1 and type(path) is list and path and type(path[0]) is str,
                'reference an earlier result with {"$":["label",...keys]}',
            )
            # A selected value is opaque data. Never expand references it contains.
            return select(saved, path)
        return {key: resolve(v, saved) for key, v in value.items()}
    if type(value) is list:
        return [resolve(v, saved) for v in value]
    return value


def run(request, ops, allowed):
    check(type(ops) is list and 1 <= len(ops) <= MAX_OPS, "ops requires 1..512 calls")
    saved = {}
    for i, step in enumerate(ops):
        try:
            if type(step) is list and step:
                name, *args = step
                kw, pick, label = {}, [], None
            else:
                check(
                    type(step) is dict
                    and "call" in step
                    and set(step) <= {"call", "args", "kw", "pick", "as"},
                    "use [method,...args] or {call,args?,kw?,pick?,as?}",
                )
                name = step["call"]
                args = step.get("args", [])
                kw = step.get("kw", {})
                pick = step.get("pick", [])
                label = step.get("as")
                if "as" in step:
                    check(
                        type(label) is str and LABEL.fullmatch(label) and label not in saved,
                        "choose a new short result name",
                    )
            check(type(name) is str and name in allowed, "unknown method, use search")
            check(
                type(args) is list and type(kw) is dict and "$" not in kw,
                "use args array and kw object",
            )
            result = request.bind(name)(*resolve(args, saved), **resolve(kw, saved))
            result = select(result, pick)
            if label is not None:
                saved[label] = result
        except ValueError as exc:
            raise ValueError(f"ops[{i}] {exc}") from None
    return saved or result
