# Sweat architecture

## One request, two files

A designer describes a change. The frontier model in their client decides which operations to call. The editor operates on native bytes and descriptive records. It never derives application instructions from those records.

```text
        User request
             │
       AI client + skill
             │ local stdio
        search / execute
             │
    Verify pair and inspect hardware
             │
    Read mapped regions and actual bytes
             │
    Preview literal edits and map changes
             │ reviewed save
       ┌─────┴───────────────┐
   Native executable      Sibling .swt
   OS or device runs      AI reads context
```

The program exists entirely in the executable or device image. Each pair has a project ID. The map contains the SHA-256 of every byte in the companion. Its own digest is the **artifact** used for optimistic concurrency and explicit approval. A fork or port records a single source artifact. No previous application image, event log or secret machine identity goes into the map. A separate service can store historical pairs by digest if needed.

## Where a feature lives

When a model searches for `result`, the map can link that feature to an operation, its operands, a buffer, another routine and named tests. `context` follows a bounded neighborhood. `links` pages inbound, outbound or test references. `select` filters, counts and projects only needed fields. `at` reads the real bytes, owners and preferred address. A preferred address is a file-layout coordinate before runtime relocation. Memory records refer to a separate buffer.

An editor checks coverage of the entire supplied byte extent, references, bounds and reachability of features. Nested and overlapping spans can describe both a routine and a field inside one instruction. These checks do not infer instruction boundaries, check register use or prove that a comment accurately describes an instruction. Fine-grained context is an authoring responsibility. For optional startup adapters, the application region has semantic ranges and the surrounding file is checked against a pinned template. Whole images require explicit file coverage.

## What changes bytes

| Component | Responsibility |
| --- | --- |
| `pair_format`, `pair_profile` | Read and validate bounded binary records, hardware declarations and local measurement evidence |
| `pair_image` | Read OS headers and check a linear, first-party, fully file-backed layout with a mapped entry |
| `pair_host` | Pass through complete images, preserve raw device bytes, or populate a fixed OS adapter and check its untouched areas |
| `pair`, `pair_io` | Bind siblings, compare expected bytes, guard a save, reopen the result and restore staged backups on a recoverable failure |
| `pair_review`, `pair_select` | Compare selected declarations across targets and return compact portions of the map |
| `mcp_stdio`, `direct`, `pair_mcp`, `pair_workspace`, `pair_env` | Handle stdio, bounded data batches, requests, staged drafts and local interpreter isolation |
| `hardware`, `pair_checks`, `pair_live`, `pair_tune` | Observe capabilities and run separately approved local checks, stateful previews or measurements |

An exact patch must match the old bytes, fit and preserve length. Overlapping changes fail. Layout changes require all new native bytes and explicit ranges. The author supplies the new branches, offsets, data and platform structures. Whole Mach-O edits require an existing supported signature region and local OS signing. The editor checks that signing changes only that region.

Publication uses same-directory staging and an exclusive pair lock. A new pair never replaces an existing sibling. An existing pair needs its reviewed artifact. A retained draft rechecks the input. If either sibling changes, stop and inspect again. Two filenames cannot be switched in a single filesystem operation. Readers reject mismatches. After an interruption inspect any remaining lock and backups before recovery. Maintain independent backups.

## Ports, candidates and measurements

1. **Inspect the destination.** Observe CPU architecture, OS and reported CPU features, memory and GPU details where available. Hardware budgets are suggestions. Feature exposure and cgroup constraints vary. A match on `class_id` signifies similar observations only.
2. **Check the source.** Verify both siblings, compare targets, and review dependencies and behavior. Hardware requirements may constrain features, logical CPU count, memory, graphics backend or documented CPU exclusions. Missing capabilities block reviewed local execution. A direct OS launch is outside the editor's control.
3. **Choose a path.** For the same target, `variant` makes an identical executable with a distinct sidecar linked to the baseline. For a different target, `port` associates complete destination bytes and a fresh map with the original project and source artifact. Neither path overwrites the sender's pair.
4. **Validate.** Compare declarations, inspect actual machine bytes, and run independent behavior checks on the target. An AI acting as an installer still needs the implementation, the correct ABI and device documentation, and access to a suitable test host.
5. **Measure.** Time trusted variants under identical checks. A saved selection contains a compact observation including the hardware class, exact binary hash, timings, dispersion and wins. Edits invalidate it. Remeasure on the receiving machine. Results apply only to the tested inputs. See [validation](VALIDATION.md).

## Boundaries

The MCP follows the [two-tool discovery pattern](https://developers.cloudflare.com/agents/model-context-protocol/guides/build-codemode-mcp-server/). Its batches are structured data, with no arbitrary scripts, toolchain or general-purpose guest execution. Optional local environments isolate editor imports. They provide no OS sandbox. Drafts are connection-local. Test and timing execution are intentionally outside MCP.

No hosted infrastructure is required. The open-source editor, format, skill and local server can be used offline. Optional future services could provide isolated hardware test machines, a private pair registry, retention, team review and reproducible benchmark reports. A hosted implementation would need independent isolation, per-job resource limits, explicit upload authorization and clear deletion policies. None of those services is required or implemented by this kit.
