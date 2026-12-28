# Releasing the Tears editor

## Verify the 0.9.3 website downloads

Use the [tagged release record](https://github.com/shokace/tears/blob/v0.9.3/RELEASE.md) to verify these files after `main` moves. For earlier downloads see the [Tears 0.9.2 record](https://github.com/shokace/tears/blob/4eca030b2d5fdfa36805cd40245ea68ff1746f17/RELEASE.md) and [Sweat 0.9.1 record](https://github.com/shokace/tears/blob/22578519375cbc73a0fc871d0a62c44a12c1b7d1/RELEASE.md). The website’s `/install.py`, `/downloads/latest.json` and checksum files can change with each release.

**What changed in 0.9.3**

New maps use `.trs`. Existing `.swt` maps still work in the CLI and MCP. You can rename a separate SWT6 or SWTR1 map in either direction without changing the executable, the map bytes or the verification digests. Keep one map per stem. To recover a missing map for an older two-file editor, use `--legacy-swt` on both preview and save. After updating, reconnect your MCP client and refresh any copied skill.

Save both files in an empty directory using the names below. The [installation page](https://tears-lang.org/install/) may suggest shorter names.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| [install-0.9.3.py](https://tears-lang.org/downloads/install-0.9.3.py) | 16,862 | `850e103560581ce746032a500e1084860086d46c2338a27552ee3ed0a0196eba` |
| [tears-e2fdaa07ab073921.zip](https://tears-lang.org/downloads/tears-e2fdaa07ab073921.zip) | 716,757 | `e2fdaa07ab07392157318def27850178589933b379438b1ee49a4a9644a487a7` |

From that directory, print the byte count and SHA-256 of each file without importing the installer. On Windows substitute `py -3` for `python3`.

```sh
python3 -B -I -c "import hashlib, pathlib; b = pathlib.Path('install-0.9.3.py').read_bytes(); print(len(b), hashlib.sha256(b).hexdigest())"
python3 -B -I -c "import hashlib, pathlib; b = pathlib.Path('tears-e2fdaa07ab073921.zip').read_bytes(); print(len(b), hashlib.sha256(b).hexdigest())"
```

**Stop if either size or full digest differs.** The ZIP name contains only the first 16 hex digits. A digest alone cannot authenticate the publisher. Obtain the release record through an independent trusted channel and review the installer before running it.

## Install and maintain

Use CPython 3.9–3.14 on Linux, macOS or Windows with x86-64 or ARM64. Both installation paths run the native Probe self-test with your user privileges. For a first install, choose a fresh, private prefix. Keep projects outside it.

### Managed install

From the verified downloads directory, install 0.9.3 offline and check the launcher by its full path. On macOS or Linux run the following commands.

```sh
python3 -B -I install-0.9.3.py --prefix "$HOME/tears-current" --archive tears-e2fdaa07ab073921.zip
"$HOME/tears-current/bin/tears" --version
```

In Windows PowerShell use the following commands.

```powershell
py -3 -B -I install-0.9.3.py --prefix "$HOME\tears-current" --archive tears-e2fdaa07ab073921.zip
& "$HOME\tears-current\bin\tears.cmd" --version
```

Expect `tears 0.9.3 (SWT6 executable + map)`. Without `--archive`, the versioned installer uses curl over HTTPS to fetch its pinned ZIP. Either way it checks the size and digest before unpacking and tests the staged editor before switching the active kit.

### Source install

From a trusted checkout or unpacked source kit, run `python3 -B install.py --prefix "$HOME/tears-source"`. This installer copies files from the source tree. Check the `launcher` path in its JSON receipt with `--version`. To update, review a new checkout and rerun its installer with the same source prefix. Keep source and managed prefixes separate.

### Earlier projects

Sweat's updater does not install Tears. The last Sweat manifest stays at 0.9.1 for existing clients. The Tears launcher and managed receipt live under `bin/tears` (or `bin/tears.cmd`) and `share/tears`, independently of `bin/sweat` and `share/sweat`. Keep SWT4/5 single-file projects with their original 0.7.1 editor. [Install side by side](https://tears-lang.org/install/#legacy) and use the correct launcher for each project. There is no automatic conversion.

### Updates and rollback

Use the verified launcher in place of `tears`. Choose one mode per command.

- `tears update --check` fetches the latest manifest over HTTPS with curl and reports the installed and advertised versions, archive digest, size and managed status. This is the only update mode available from source.
- `tears update --expect SHA256` requires the latest manifest to match the **full reviewed ZIP digest**. Plain `tears update` omits this extra pin. Both install only a newer release. The managed updater rejects a changed manifest for the installed version. To select a historical release, use its verified installer and ZIP in a separate prefix.
- `tears update --rollback` works offline if the previous kit matches its recorded tree digest and the running CPython major/minor version. It checks the kit version, runs `targets` and `selftest`, then swaps the current and previous entries in `share/tears/current.json`. A fresh install has no rollback target. Reinstalling with a different Python minor version clears the incompatible entry.

After switching, check `--version`, restart MCP and refresh any copied skill. Regenerate the [MCP configuration](MCP.md) after a source reinstall or a change of launcher, interpreter or MCP environment. Source installs report a skill directory. Managed installs report the `SKILL.md` path. Copy the whole skill directory, including `agents` and `references`. If you maintain both Sweat 0.7.1 and a later Sweat kit, use separate client profiles for them. They share the old `sweat` name.

## Verify from a clean checkout

To reproduce 0.9.3, check out `v0.9.3` and preserve LF line endings. For a new candidate, record its own commit. Start at the source root in a fresh tree without `releases/` or `build/public/`. These commands check the pinned banks, then write archives and checksums without launching applications.

```sh
python3 -B package.py
python3 -B web_release.py --output build/public
```

- `package.py` writes `releases/tears.tar.gz` and `releases/tears.tar.gz.sha256`. The 0.9.3 source kit has 101 files, including docs, tests, host references, packaging scripts and both banks under `support/`. The GitHub tag archive also includes `.gitattributes`, `.gitignore` and the CI workflows. The website hashes apply to neither source archive.
- `web_release.py` writes the website kit under `build/public/`. The 0.9.3 ZIP has 44 files including the Python editor, skill, `LICENSE`, `NOTICE` and the same banks under `packs/`. The script embeds the release manifest in a copy of `tearskit/updates.py` to generate the installer.

For a new version, use `python3 -B web_release.py --output build/public --record --title "Release title" --change "One verified change."` with the same packaging environment. Repeat `--change` for additional items. The command adds the installer and ZIP hashes to `releases.json` without putting the record in its own ZIP. Check the release notes and both hashes before tagging. The site reads the editor version and this record to update the download aliases, page labels and [release history](https://tears-lang.org/updates/).

The website ZIP uses stored members with fixed timestamps, order and permissions. The reviewed build used CPython 3.14.4. Repeat the hash commands in `build/public/downloads/`. Compare both results with the fixed table above.

Back at the source root, run the [native checks](VALIDATION.md) on a trusted desktop that permits temporary executables.

```sh
python3 -B tears selftest
python3 -B -W error::ResourceWarning -m unittest discover -v tests
python3 -B tests/release_check.py
```

`tests/release_check.py` needs both packaging outputs at the paths above. It checks inventories, bytes, modes, checksums and installer pins **against this checkout**. It tests rejection of a damaged ZIP, installs both kits offline in temporary prefixes and exercises each launcher, MCP inspection, a trusted Probe test and a standalone launch. A pass on a later checkout cannot establish the identity of a published kit.

### Before promotion

- Package only the [Apache-2.0](LICENSE) editor inputs listed in `tearskit/distribution.py`. Review the candidate’s `support/README.md` and bank digests. Exclude user projects, workspaces and machine-specific data.
- Check the [native matrix](https://github.com/shokace/tears/actions/workflows/check.yml) for the exact candidate commit.
- Preserve every published installer, archive and hash. Use a new version for changed release content. `--record` checks the recorded hashes even when you package into an empty folder.

### Publish the verified pair of downloads

Publish a GitHub Release for the reviewed tag on `main`. The [release workflow](https://github.com/shokace/tears/actions/workflows/release.yml) accepts a published prerelease too. It requires a passing six-target run for that commit, reproduces the recorded hashes, uploads the installer and ZIP without replacing existing assets, then verifies both downloads. Only then does it request a site build. If a check was still running, retry the workflow on the same tag after it passes.

The website checks the release against its own pinned history and reviewed editor interface. Changes to commands, MCP arguments or packaging can require a guide or inventory update before promotion. Check the public pages, versioned files and moving aliases after deployment.
