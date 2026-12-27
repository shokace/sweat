# Releasing the Sweat editor

## Verify the 0.8.1 website downloads

Use the [tagged release record](https://github.com/shokace/sweat/blob/v0.8.1/RELEASE.md) to verify these files after `main` moves. For earlier downloads see the [0.8.0 record](https://github.com/shokace/sweat/blob/6a38bc8682e0d985ae9f24f7aba6a0aa0fdf61cb/RELEASE.md). The website’s `/install.py`, `/downloads/latest.json` and checksum files can change with each release.

**What changed in 0.8.1**

This patch corrects the bundled skill and its examples for byte addresses, checks, drafts, startup slots and whole images. It also revises the source documentation and adds tests for its examples and links. The editor behavior, SWT6 format, Probe pairs and startup files are unchanged from 0.8.0.

Save both files in an empty directory using the names below. The [installation page](https://sweat-lang.org/install/) may suggest shorter names.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| [install-0.8.1.py](https://sweat-lang.org/downloads/install-0.8.1.py) | 16,857 | `535887847ffa444b45b4f1be93e4a2963cbcfe9709cde2dd9afd03e6f84ff7b9` |
| [sweat-1b7b2fe90f681e1f.zip](https://sweat-lang.org/downloads/sweat-1b7b2fe90f681e1f.zip) | 356,677 | `1b7b2fe90f681e1f999f3fb8650464d9fa00a390f95fc524a25c4961c0df90e4` |

From that directory, print the byte count and SHA-256 of each file without importing the installer. On Windows substitute `py -3` for `python3`.

```sh
python3 -B -I -c "import hashlib, pathlib; b = pathlib.Path('install-0.8.1.py').read_bytes(); print(len(b), hashlib.sha256(b).hexdigest())"
python3 -B -I -c "import hashlib, pathlib; b = pathlib.Path('sweat-1b7b2fe90f681e1f.zip').read_bytes(); print(len(b), hashlib.sha256(b).hexdigest())"
```

**Stop if either size or full digest differs.** The ZIP name contains only the first 16 hex digits. A digest alone cannot authenticate the publisher. Obtain the release record through an independent trusted channel and review the installer before running it.

## Install and maintain

Use CPython 3.9–3.14 on Linux, macOS or Windows with x86-64 or ARM64. Both installation paths run the native Probe self-test with your user privileges. For a first install, choose a fresh, private prefix. Keep projects outside it.

### Managed install

From the verified downloads directory, install 0.8.1 offline and check the launcher by its full path. On macOS or Linux run the following commands.

```sh
python3 -B -I install-0.8.1.py --prefix "$HOME/sweat-08" --archive sweat-1b7b2fe90f681e1f.zip
"$HOME/sweat-08/bin/sweat" --version
```

In Windows PowerShell use the following commands.

```powershell
py -3 -B -I install-0.8.1.py --prefix "$HOME\sweat-08" --archive sweat-1b7b2fe90f681e1f.zip
& "$HOME\sweat-08\bin\sweat.cmd" --version
```

Expect `sweat 0.8.1 (SWT6 executable + map)`. Without `--archive`, the versioned installer uses curl over HTTPS to fetch its pinned ZIP. Either way it checks the size and digest before unpacking and tests the staged editor before switching the active kit.

### Source install

From a trusted checkout or unpacked source kit, run `python3 -B install.py --prefix "$HOME/sweat-source"`. This installer copies files from the source tree. Check the `launcher` path in its JSON receipt with `--version`. To update, review a new checkout and rerun its installer with the same source prefix. Keep source and managed prefixes separate.

### Earlier projects

Keep SWT4/5 single-file projects with their 0.7.1 editor. Its updater can report a newer version but cannot install the 0.8.1 kit. [Install side by side](https://sweat-lang.org/install/#legacy) and select the right launcher for each workspace. SWT6 requires a separate map alongside the executable or device image. There is no automatic conversion. Editor updates leave applications unchanged.

### Updates and rollback

Use the verified launcher in place of `sweat`. Choose one mode per command.

- `sweat update --check` fetches the latest manifest over HTTPS with curl and reports the installed and advertised versions, archive digest, size and managed status. This is the only update mode available from source.
- `sweat update --expect SHA256` requires the latest manifest to match the **full reviewed ZIP digest**. Plain `sweat update` omits this extra pin. Both install only a newer release. The managed updater rejects a changed manifest for the installed version. To select a historical release, use its verified installer and ZIP in a separate prefix.
- `sweat update --rollback` works offline if the previous kit matches its recorded tree digest and the running CPython major/minor version. It checks the kit version, runs `targets` and `selftest`, then swaps the current and previous entries in `share/sweat/current.json`. A fresh install has no rollback target. Reinstalling with a different Python minor version clears the incompatible entry.

After switching, check `--version`, restart MCP and refresh any copied skill. Regenerate the [MCP configuration](MCP.md) after a source reinstall or a change of launcher, interpreter or MCP environment. Source installs report a skill directory. Managed installs report the `SKILL.md` path. Copy the whole skill directory, including `agents` and `references`. Use separate client profiles for 0.7.1 and 0.8 because both use the same `sweat` name.

## Verify from a clean checkout

To reproduce 0.8.1, check out `v0.8.1` and preserve LF line endings. For a new candidate, record its own commit. Start at the source root in a fresh tree without `releases/` or `build/public/`. These commands check the pinned banks, then write archives and checksums without launching applications.

```sh
python3 -B package.py
python3 -B web_release.py --output build/public
```

- `package.py` writes `releases/sweat.tar.gz` and `releases/sweat.tar.gz.sha256`. The 0.8.1 source kit has 64 files, including docs, tests, host references, packaging scripts and both banks under `support/`. The GitHub tag archive also includes `.gitattributes`, `.gitignore` and the CI workflow. The website hashes apply to neither source archive.
- `web_release.py` writes the website kit under `build/public/`. The 0.8.1 ZIP has 29 files including the Python editor, skill, `LICENSE`, `NOTICE` and the same banks under `packs/`. The script embeds the release manifest in a copy of `sweatkit/updates.py` to generate the installer.

The reviewed ZIP used CPython 3.14.4 and zlib 1.3.1. Different compression can change the archive, its name and the generated installer. For byte-for-byte reproduction, match that environment and repeat the hash commands in `build/public/downloads/`. Compare both results with the fixed table above.

Back at the source root, run the [native checks](VALIDATION.md) on a trusted desktop that permits temporary executables.

```sh
python3 -B sweat selftest
python3 -B -W error::ResourceWarning -m unittest discover -v tests
python3 -B tests/release_check.py
```

`tests/release_check.py` needs both packaging outputs at the paths above. It checks inventories, bytes, modes, checksums and installer pins **against this checkout**. It tests rejection of a damaged ZIP, installs both kits offline in temporary prefixes and exercises each launcher, MCP inspection, a trusted Probe test and a standalone launch. A pass on a later checkout cannot establish the identity of a published kit.

### Before promotion

- Package only the [Apache-2.0](LICENSE) editor inputs listed in `sweatkit/distribution.py`. Review the candidate’s `support/README.md` and bank digests. Exclude user projects, workspaces and machine-specific data.
- Check the [native matrix](https://github.com/shokace/sweat/actions/workflows/check.yml) for the exact candidate commit.
- Compare against existing releases before publishing. The builder can detect a conflicting versioned installer only if it already exists in the output directory. Preserve published installers, archives and hashes. Use a new version for changed release content.
