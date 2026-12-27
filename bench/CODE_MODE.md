# What does a Sweat edit cost in tool traffic?

**For 16 sensor readings, Code Mode used 244 warm tokens in one request. Direct ops used 1,022 across two requests.** Code Mode can calculate each new expectation inside its local loop. With direct ops, the client reads the input bytes, does the arithmetic and sends the edits back. Both are real Sweat 0.7 MCP workflows.

When the replacement rows are already known, either route can check them in one request. Direct ops then used **448 warm tokens** versus **457** for the same literal rows in Code Mode. The built-in direct server requires no sandbox installation.

These measurements count JSON traffic. They use no model, account or API key. They do not measure app speed, wall time, model reasoning or provider charges.

## Recalibrate a sensor

Increase the gain from 2 to 3, calculate new expectations from the readings, simulate the first input and check every case, including zero. The first reading is the big-endian byte pair `012c`, or 300. The preview must produce **900**, agree on the updated revision and leave the input unchanged.

The one-reading fixture has 15 records. The 16-reading fixture has 30. Warm tokens add the request and response. Cold totals include tool definitions and discovery. Calls count logical round trips, including `tools/list` for cold runs.

| Readings | Path | Warm calls | Warm tokens | Warm bytes | Cold calls | Cold tokens | Cold bytes |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | Direct ops | 2 | 151 + 111 = 262 | 729 | 4 | 861 | 3,045 |
| 1 | Code Mode | 1 | 138 + 54 = 192 | 560 | 3 | 854 | 3,187 |
| 1 | Code Mode, signatures only | 1 | 138 + 54 = 192 | 560 | 3 | 659 | 2,265 |
| 1 | Compact batch (modeled) | 2 | 72 + 38 = 110 | 331 | 4 | 1,993 | 6,267 |
| 1 | Context per name (modeled) | 3 | 84 + 539 = 623 | 1,950 | 5 | 2,501 | 7,874 |
| 16 | Direct ops | 2 | 811 + 211 = 1,022 | 2,779 | 4 | 1,621 | 5,095 |
| 16 | Code Mode | 1 | 180 + 64 = 244 | 695 | 3 | 931 | 3,394 |
| 16 | Code Mode, signatures only | 1 | 180 + 64 = 244 | 695 | 3 | 710 | 2,397 |
| 16 | Compact batch (modeled) | 2 | 372 + 343 = 715 | 1,797 | 4 | 2,598 | 7,733 |
| 16 | Context per name (modeled) | 18 | 669 + 4,641 = 5,310 | 15,406 | 20 | 7,188 | 21,330 |

For one reading, the modeled compact batch was cheapest after discovery. With its small definitions and a known API, it cost 278 tokens, compared with 521 for Code Mode and 547 for direct ops. Its cold cost includes a hypothetical full catalog lookup. A client that already knows those operators can skip it.

The **30-record sweep** holds file complexity roughly constant while varying the workload from 1 to 16 readings. The modeled compact path used 235 warm tokens at four readings against 242 for Code Mode. At five it used 275 against 231. Code Mode stayed ahead through 16. Direct ops took more warm tokens than Code Mode throughout this recalculation task. Different record names, query shapes and response metadata can move the crossover.

## Preview a known patch

This second question starts **after** the client has the exact replacement rows and sample. Both actual servers get the same literal batch. Both return the simulated value, the number of cases passed, preview status and original artifact digest. The table excludes the work of gathering inputs and computing those rows. Direct ops reuses the second call of the first measurement.

| Readings | Path | Warm calls | Warm tokens | Warm bytes | Cold calls | Cold tokens | Cold bytes |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | Direct ops | 1 | 89 + 54 = 143 | 396 | 3 | 696 | 2,542 |
| 1 | Code Mode, literal rows | 1 | 83 + 54 = 137 | 376 | 3 | 734 | 2,720 |
| 16 | Direct ops | 1 | 389 + 59 = 448 | 1,123 | 3 | 1,001 | 3,269 |
| 16 | Code Mode, literal rows | 1 | 398 + 59 = 457 | 1,223 | 3 | 1,054 | 3,567 |

At a fixed 30 records, the Code Mode literal was smaller warm for 1–6 readings. Both used 265 warm tokens at seven. Direct ops took 284 versus 285 at eight and stayed slightly smaller through 16. Both used 268 tokens for this signature lookup. The two direct tool definitions used 285 tokens compared with 329 when the server also advertised Code Mode. A local loop can still be preferable when the client has to derive the rows.

## What changes with file size?

The default runs cover the smallest valid fixture, 2,048 records and 65,535 records. Unrelated constants pad the larger files. The largest inputs were 2,151,805 and 2,152,291 bytes. The two standard workflows kept their warm byte counts constant. The digest changes with the input, so token counts can vary slightly.

| Readings | Direct warm tokens | Direct warm bytes | Code Mode warm tokens | Code Mode warm bytes |
|---:|---:|---:|---:|---:|
| 1 | 260–264 | 729 | 191–193 | 560 |
| 16 | 1,014–1,022 | 2,779 | 240–244 | 695 |

The measured full-file sizes say how much unrelated data stayed local. Decoding, indexing, validation and simulation still take work. Asking for an entire graph or a broader dependency set sends more data.

## Reproduce the measurement

The recorded run used Sweat 0.7, Python 3.14.2, Monty 1.7.0 and tiktoken 0.14.0. From the repository root, create a separate environment for the benchmark dependencies if needed.

```sh
python3 -m venv build/code-mode-bench
build/code-mode-bench/bin/python -m pip install pydantic-monty==1.7.0 tiktoken==0.14.0
build/code-mode-bench/bin/python bench/code_mode.py --records 15 --verify --transcript
build/code-mode-bench/bin/python bench/code_mode.py --verify
build/code-mode-bench/bin/python bench/code_mode.py --readings 16 --verify
build/code-mode-bench/bin/python bench/code_mode.py --sweep --verify
```

On Windows use `py -3` to create the environment and `build\code-mode-bench\Scripts\python.exe` to run it. The tokenizer downloads its vocabulary on first use and caches it in `build/tiktoken` unless `TIKTOKEN_CACHE_DIR` is set. Each fixture uses a temporary workspace under `build/`.

The fixture is the SWT5 `sensor` starter with a fixed project ID. `--readings` chooses 1–16 nonzero samples starting at 300. The minimum record count is 14 plus the number of readings. `--sweep` runs all 16 counts at a fixed size of 30 records. Supply `--records` to select other sizes. Use `--transcript` to audit every counted payload.

`--verify` independently replays the drafts to check the revision against the reference patch. It then sends every real path through the modern stdio handler using in-memory streams, comparing schemas and response text. The verification work is outside the token counts. All six default fixtures and the 16 sweep points passed, with the original files unchanged.

The `verified_cold_stdio_bytes` field includes JSON-RPC framing, numeric request IDs and empty client capabilities using MCP 2026-07-28. The cold direct transcript used 4,579 bytes at one reading and 6,689 at 16. The corresponding keyword Code Mode transcripts used 4,373 and 4,582. These framed counts differ from the model-facing byte totals in the tables.

## Comparison paths

| Report key | What runs |
|---|---|
| `direct` | Actual direct-only MCP server. Given the exact fixture paths, `execute.ops` reads the gain and samples with `get` and `pick`. The client computes the patch. A second request runs `edit`, `sim` and `test`. |
| `code_mode` | Actual Code Mode server. A keyword search finds signatures. One Monty plan recalculates and checks the preview. For multiple samples it finds the matching names locally. |
| `code_mode_signatures` | The same edit after a search projecting only the matching signatures. The script checks them against the keyword lookup. Descriptions are omitted. |
| `prepared_direct`, `prepared_code_mode` | Actual direct and Code Mode servers preview the identical precomputed rows and return identical receipts. These are the second table's workload. |
| `catalog_context` | Modeled generic tools with a full SWT5 catalog, one `author.context` call per known name and a batched preview. |
| `catalog_batch` | Modeled compact tools with the same catalog, a prefix-filtered read of positional rows and a batched preview. |

Both modeled layouts use real Sweat records, `modules.api()`, `author.patch`, validation and simulation. The script checks that the two reads agree. Each hypothetical preview returns only the computed answer. The full catalog lookup costs 1,715 tokens. The standard Code Mode keyword lookup uses 333 or 358 tokens and the signature projection uses 138 or 137. Direct ops uses 314 for the recalibration lookup. All paths use fixed queries. The benchmark cannot say whether a model would discover the correct operations unaided.

## Counting rules

Each chunk is compact JSON with UTF-8 text, preserved key order and no whitespace between fields. The script encodes each chunk independently with tiktoken's `o200k_base`. It counts the complete tool list once, each request as a name and arguments object and each returned value once. Both real servers advertise write support so the tool list includes the commit field. Every request here is a read or a preview.

| Field | Included work |
|---|---|
| `definitions` | One array of tool descriptions, schemas and annotations |
| `discovery` | The signature search or full catalog request and reply |
| `warm` | The workflow alone, assuming the client already has definitions and signatures |
| `known_api` | The tool list and workflow, skipping signature lookup |
| `cold` | The tool list, discovery and workflow |

For each group, `requests` and `returns` count tool calls. The `total` also includes definitions wherever the group includes `tools/list`. JSON-RPC framing, initialization, client prompts, repeated context and provider caching are outside these model-facing counts.
