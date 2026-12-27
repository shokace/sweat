# Sweat 0.7.1

The first public preview adds explicit desktop kit updates, offline rollback and a stable entry point for MCP clients. The editor uses the existing SWT4 and SWT5 formats. Programs and their history remain independent of the installation.

## Desktop kit

[Install Sweat](https://sweat-lang.org/install/) · [Review the installer](https://sweat-lang.org/install.py) · [Download the archive](https://sweat-lang.org/downloads/sweat-2a515ae0b54922d2.zip) · [Release manifest](https://sweat-lang.org/downloads/latest.json)

SHA-256 for the 0.7.1 release, including the 3,369,422-byte kit

```text
00a85dbb7379ba80d79b533c101dec5ffb6952ab0285ba0feecf072a2732db81  install.py
2a515ae0b54922d2259519de25156adc3f3230ddfc2f0a1d2ddf404aa046ec42  sweat-2a515ae0b54922d2.zip
```

In a fresh directory, save both downloads. Compare the hashes to the values in the corresponding repository tag. Use `shasum -a 256 install.py sweat-*.zip` on macOS, `sha256sum install.py sweat-*.zip` on Linux or `Get-FileHash install.py,sweat-*.zip -Algorithm SHA256` in PowerShell. Stop on any mismatch. Review the installer before running it.

```sh
python3 -I install.py --archive sweat-2a515ae0b54922d2.zip
```

Use `py -3 -I` in place of `python3 -I` on Windows. The installer uses a user-level prefix and prints the launcher and skill paths. Omit `--archive` for a network install. It fetches the exact compressed kit pinned in that installer. The unversioned installer and manifest follow the newest release. To use this release later, download the [0.7.1 installer](https://sweat-lang.org/downloads/install-0.7.1.py) as `install.py` and verify both hashes above.

## Updates

- `sweat update --check` requests only the latest release manifest. It reports the installed version, latest version, compressed size and digest.
- `sweat update` installs a newer kit. To approve a specific reviewed release, use `sweat update --expect SHA256` with the full archive digest from its repository tag. The request stops if that digest differs from the current release.
- `sweat update --rollback` checks the previous compatible tree and runs its native checks again before switching back. It works offline after a successful upgrade. Reinstall after changing the CPython minor version.
- Restart open MCP sessions. Refresh any separately copied skill directory, preserving your changes. The launcher and generated MCP configuration use a stable path under the prefix.
- Source installations are maintained by updating the checkout and rerunning its `install.py`. They support `sweat update --check` and cannot be replaced by the update command.

No background downloads run. The website update channel relies on HTTPS and a SHA-256 digest in the release manifest. The digest verifies the selected archive. There is no separate publisher signature. Compare against a trusted copy of this file before installing if you require an independent pin. Avoid disabling platform trust protections. Never use an installer supplied by an untrusted program.

The updater stages the selected CPython bytecode, 42 blank hosts, agent skill, dependency locks and notices. It checks a native SWT4 identity program, an SWT5 sensor program and the native image layout before switching `share/sweat/current.json`. A stale pointer, failed download, version collision or failed test aborts the change. Earlier kit directories are retained so open processes and old skill paths continue to work. Rollback uses only the preceding compatible kit. Local project binaries, user skills and the history database stay outside this switch.

## Build the distribution

The public release builder accepts a trusted checkout with the complete desktop packs. Follow the [host preparation instructions](README.md#from-source) on a Mac with the Apple tools and cross-target LLVM tools to prepare all six targets. Run the following in a fresh checkout.

```sh
python3 build_hosts.py all
python3 build_native.py all
python3 build_reference.py --check
python3 -m unittest discover -v tests
python3 package.py
python3 web_release.py --output build/web python3.9 python3.10 python3.11 python3.12 python3.13 python3.14
```

`package.py` creates the source kit. `web_release.py` uses [explicit release inputs](sweatkit/distribution.py), verified host manifests, relative bytecode filenames, a fixed build hash seed, deterministic archive ordering and fixed ZIP timestamps. The seed affects packaging only. The archive excludes programs, editor history and project directories. Rebuilding with different interpreter patch levels, host tools, code signatures or compression libraries can change the bytes. The published kit used CPython 3.9.7, 3.10.14, 3.11.6, 3.12.1, 3.13.18 and 3.14.2.

When using the original `v0.7.1` tag to reproduce the first release, keep the default checkout directory name `sweat`. CPython 3.9–3.11 can serialize identical string constants differently when the checkout name changes. The subsequent packaging fix stages a fixed relative layout and produces the original bytes from renamed checkouts.

For a new release, increment the three-part version in `sweatkit/modules.py` and update the guides. Run two builds using the same inputs and compare the results. Install offline into a temporary prefix. Verify startup, a sample program, the MCP handoff, tamper rejection and the update path. Check native desktop results across platforms. Record both hashes here, tag the exact source, then publish the installer, matching manifest, notices and content-addressed archive together. Keep earlier public archives available at their original URLs. Never repurpose a version or archive URL.
