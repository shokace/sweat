# Native support files

These two archives are first-party Sweat release inputs covered by the [license](../LICENSE) and [notice](../NOTICE). The source kit keeps them under `support/`. The web installer copies the same ZIP bytes under `packs/`. Neither archive contains a user's workspace.

| Archive | Bytes | SHA-256 |
| --- | ---: | --- |
| `probes-v1.zip` | 8,676 | `778760835eb6cb58941fe57d1740f1ef3cdf178a3237e03c15aeed612b9cde8b` |
| `hosts-v1.zip` | 268,579 | `54b5edb5336f7576a55990401c5233c9cd2089e9fb7fdcd7c04fbf61791e9888` |

## Complete example applications

`probes-v1.zip` contains six complete executables, each beside its own `Probe.swt` map. Each target has an independent OS entry point and native instructions. `sweat create Probe.swt --example` copies the local pair byte for byte. An image map describes the entire file from offset zero, including the OS header and any signature. The executable can run with the map absent. The map alone cannot restore the program.

| Target | Executable | Bytes |
| --- | --- | ---: |
| `linux-arm64` | `Probe` | 276 |
| `linux-x86_64` | `Probe` | 275 |
| `macos-arm64` | `Probe` | 34,704 |
| `macos-x86_64` | `Probe` | 34,800 |
| `windows-arm64` | `Probe.exe` | 8,192 |
| `windows-x86_64` | `Probe.exe` | 8,192 |

All six maps share project `e172f1a9c5e14fb4baf198939c1b09af`. The Windows x86-64 map has an empty origin. The other five record that pair's artifact `c19f0e5f9a16a57ce0c84eaa7e4850d8e96fa93942417a5807eebaff113bd41d` as their origin. This records a declared relationship. Each port still needs its own behavior check.

`sweat selftest` runs the local example in a temporary directory with its map set aside. The initial operation adds 35 and 7. A checked one-byte edit changes addition to subtraction. The expected process exit statuses are 42 and 28, with empty output. A macOS edit also refreshes the OS signature. Only run this check with a trusted kit.

## Console and canvas startup files

`hosts-v1.zip` holds 48 existing OS startup files spanning the six targets, two presentation modes and four slot capacities. Each name is `<target>-<index>` for console or `<target>-<index>-canvas` for canvas. Indices 0 through 3 reserve 4,096, 16,384, 65,536 and 524,288 bytes respectively.

The [platform references](../host/) describe the entry point, input and output, window handling and application slot. [The host reader](../sweatkit/pair_host.py) checks the ZIP digest, slot markers, placement and unchanged startup bytes. The author supplies the application bytes. Whole-image examples and bare device images use no startup file from this archive.

## Verification

From a trusted checkout or unpacked source kit, inspect all six example pairs and all 48 startup layouts without launching an application.

```sh
python -B -c "from sweatkit.distribution import packs; print(packs())"
```

[The image reader](../sweatkit/pair_image.py) pins the example archive and checks each map against its companion, including target, file layout and entry point. The full archive digests above detect content changes against a trusted copy. They cannot establish who supplied an untrusted kit. For a support-file change, review the new bytes and maps, update the matching digest and this inventory, and run the native checks on each destination.
