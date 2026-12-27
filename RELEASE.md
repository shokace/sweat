# Releasing the Sweat editor

The public framework uses Apache-2.0. Release only editor inputs on the explicit inventory in `sweatkit/distribution.py`. A checkout includes audited examples, frozen startup files and their provenance. Application pairs, working directories and machine identity data stay outside releases.

## Verify the 0.8.0 website downloads

Check the SHA-256 of each file before opening it. The current `install.py` alias can move to a later version. For a fixed release, use the versioned installer and archive below. The installer accepts the ZIP with `--archive PATH` for offline installation.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| [install-0.8.0.py](https://sweat-lang.org/downloads/install-0.8.0.py) | 16,857 | `287d4f2909e660b934b2dd95eafd4a30aca9f14640d36cb2bf99554a4713be28` |
| [sweat-e07c27bd763c5968.zip](https://sweat-lang.org/downloads/sweat-e07c27bd763c5968.zip) | 354,079 | `e07c27bd763c5968c46dca971470e6f7540608383948eeca8e20d6428c637d48` |

The reviewed ZIP was created with CPython 3.14.4 and zlib 1.3.1. These hashes apply to the website downloads. Source checkout archives have a different inventory.

## Verify from a clean checkout

Use CPython 3.9–3.14 with a new output directory. The scripts copy files into archives and write checksums. No application toolchain is invoked. Use the same interpreter and compression library for byte-for-byte comparisons.

```sh
python3 -B sweat selftest
python3 -B -W error::ResourceWarning -m unittest discover -v tests
python3 -B package.py
python3 -B web_release.py --output build/public
python3 -B tests/release_check.py
```

The source archive is `releases/sweat.tar.gz`. The website kit in `build/public/downloads` is a ZIP of plain editor files, startup and sample banks, license and skill. The installer pins its SHA-256, byte count and filename. The release checker verifies inventories, extracts only expected entries, exercises both installations offline in temporary prefixes and checks local native execution. Verify the native CI matrix on the exact commit before promotion. Preserve existing published installer files and their checksums. Use a new version for any replacement.

## Install and maintain

- Source checkout users can run `python3 -B install.py --prefix PATH` with a fresh directory. Source updates use a separately reviewed checkout. Keep this install separate from managed installations.
- For a managed install, review [the download instructions](https://sweat-lang.org/install/) and independently check the installer checksum for the chosen version. The website's `install.py` differs from the checkout installer. It accepts a fresh `--prefix` and optional `--archive PATH` to use an already downloaded, pinned ZIP.
- Run `sweat update --check` to inspect the available version. To request a particular reviewed archive use `sweat update --expect SHA256`. A managed installation verifies the package and self-test before switching the active version. Use `sweat update --rollback` when an intact compatible previous kit exists. An active old MCP process must be restarted. Refresh copied skills separately.
- Keep older 0.7.1 installations and files separate. Use a new prefix for the SWT6 editor. This release never converts previous projects or updates user applications.

A checksum identifies exact content. It does not authenticate a publisher independently of the channel where you got the checksum. These tools run with local user permissions. Inspect release provenance and only run trusted native applications.
