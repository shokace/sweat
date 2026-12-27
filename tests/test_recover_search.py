"""Mapless text lookup, exact structural evidence and the two-call label workflow."""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import mcp_stdio, pair_cli, pair_io, pair_mcp, recover_record
from sweatkit.recover_file import Source

if __package__:
    from .test_recover_labels import fixture
    from .test_recover_pe_identity import cli_image
else:
    from test_recover_labels import fixture
    from test_recover_pe_identity import cli_image


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)
        self.src = self.root / "Demo"
        self.src.write_bytes(fixture())
        self.src.chmod(0o700)

    def search(self, **kwargs):
        return self.api.call("search", dict(binary="Demo", **kwargs))

    def cli(self, *args):
        return pair_cli.execute(pair_cli.parser().parse_args(list(map(str, args))))


class MaplessSearch(Workspace):
    def test_dll_executable_and_opaque_inputs_use_their_actual_headers(self):
        for bits in (32, 64):
            self.src.write_bytes(cli_image(plus=bits == 64))
            report = self.search()
            self.assertEqual([report[k] for k in ("file_format", "kind", "subsystem", "bits", "cli_metadata")],
                             ["PE", "dll", "Windows GUI", bits, True])
        for content, kind in ((b"\0asm\x01\0\0\0", "WebAssembly"), (b"#!sample\n", "Script"),
                              (b"MZ", "Unknown"), (b"\x7fELF", "Unknown")):
            self.src.write_bytes(content)
            self.assertEqual(self.search()["file_format"], kind)
            self.assertIsNotNone(self.search()["binary_sha256"])

    def test_repeated_search_compares_the_entire_file_and_clears_on_close(self):
        result = self.search(text="Hello")
        self.assertIsNotNone(self.api.cache._input)
        self.src.write_bytes(fixture()[:-1] + b"x")
        refreshed = self.search(text="Hello")
        self.assertEqual(result["items"], refreshed["items"])
        self.assertNotEqual(result["binary_sha256"], refreshed["binary_sha256"])
        self.api.close()
        self.assertIsNone(self.api.cache._input)

    def test_cli_and_mcp_expose_the_same_checked_bytes(self):
        identity = self.search()
        self.assertEqual(identity, self.cli("identify", self.src))
        self.assertEqual([identity[k] for k in ("file_format", "kind", "bits", "architecture",
                                                 "entry_file_offset", "executed")],
                         ["ELF", "ET_DYN", 64, "x86_64", 0, False])
        self.assertEqual(identity["binary_sha256"], hashlib.sha256(fixture()).hexdigest())
        self.assertEqual(self.search(text="hello")["items"], [])
        result = self.search(text="Title", encoding="utf-16le")
        self.assertEqual(result, self.cli("text", self.src, "Title", "--encoding", "utf-16le"))
        row, = result["items"]
        self.assertEqual((row["section"], row["offset"], row["size"]), (".rodata", 528, 10))
        self.assertEqual(row["hex"], fixture()[528:538].hex())
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_no_guessing_from_extensions_or_framework_names(self):
        path = self.root / "Test.exe"
        markers = (b"libQt5Core.so.5", b"libgtk-4.so.1", b"/AppKit.framework/AppKit",
                   b"USER32.DLL", b"System.Windows.Forms.dll", b"PresentationFramework")
        data = b"\0".join(markers) + b"\0"
        path.write_bytes(data)
        result = self.api.call("search", dict(binary=path.name))
        self.assertEqual(result["file_format"], "Unknown")
        self.assertIsNone(result["architecture"])
        self.assertEqual(result["scope"], "opaque")
        self.assertEqual([r["family"] for r in result["ui_markers"]],
                         ["Qt", "GTK", "AppKit", "Win32 UI", "Windows Forms", "WPF"])
        for row in result["ui_markers"]:
            self.assertTrue(data.startswith(bytes.fromhex(row["hex"]), row["offset"]))
        path.write_bytes(fixture())
        self.assertEqual(self.api.call("search", dict(binary=path.name))["file_format"], "ELF")
        path.write_bytes(b"")
        result = self.api.call("search", dict(binary=path.name, text="Qt"))
        self.assertTrue(result["complete"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["ui_markers"], [])

    def test_ambiguous_encodings_and_hints_are_evidence_only(self):
        data = bytearray(fixture())
        data[400:416] = b"\0libQt5Core.so.5"
        self.src.write_bytes(data)
        row, = self.search(text="Hello")["items"]
        self.assertEqual(row["hints"], ["qt-label-candidate"])
        tied = next(r for r in self.search(text="T")["items"] if r["offset"] == 528)
        self.assertEqual((tied["encoding"], tied["size"]), ("utf-8", 1))
        self.assertEqual(tied["alternatives"], [dict(encoding="utf-16le", size=2, hex="5400")])
        data[400:416] = bytes(16)
        self.src.write_bytes(data)
        self.assertEqual(self.search(text="Hello")["items"][0]["hints"], [])

    def test_dense_enriched_pages_resume_exactly(self):
        sample = b'<span style="color:#ff0">Hello %1</span>\0'
        self.src.write_bytes(sample * 155)
        start, found = 0, []
        while start is not None:
            page = self.search(text="Hello", limit=64, start=start)
            self.assertLessEqual(len(mcp_stdio._compact(page).encode()), 8192)
            self.assertGreater(page["scanned_to"], start)
            for item in page["items"]:
                self.assertEqual(item["hints"], ["rich-text", "color", "placeholder"])
                found.append(item["offset"])
            self.assertEqual(page["complete"], page["next"] is None)
            start = page["next"]
        self.assertEqual(found, [sample.index(b"Hello") + len(sample) * n for n in range(155)])

    def test_sibling_traversal_and_mixed_modes_refused(self):
        for name in ("", "..", "../Demo", ".", "Demo.swt", "/Demo", "C:Demo", "a\\Demo",
                     "Demo/../Demo", "CON", None, 1):
            self.assertRaises(ValueError, self.api.call, "search", dict(binary=name))
        for extra in (dict(file="Demo.swt"), dict(text=None), dict(start=0), dict(query="Hello"),
                      dict(text="Hello", offset=512), dict(text="x", limit=False)):
            self.assertRaises(ValueError, self.search, **extra)
        if os.name == "posix":
            (self.root / "Alias").symlink_to(self.src)
            self.assertRaises(ValueError, self.api.call, "search", dict(binary="Alias"))

    def test_recovery_search_does_not_affect_the_map(self):
        op = dict(call="recover", args=["Demo"])
        req = dict(file="Demo.swt", ops=[op])
        plain = self.api.call("execute", req)
        op["kw"] = dict(text="Hello", limit=1)
        other = self.api.call("execute", req)
        self.assertEqual(other["result"].pop("matches"), self.search(text="Hello", limit=1))
        self.assertEqual(plain, other)
        op["kw"] = dict(limit=1)
        self.assertRaises(ValueError, self.api.call, "execute", req)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_marker_limits_and_prefix_boundaries(self):
        self.src.write_bytes(b"Test\0qt_version_tag_6_" + b"7"*6400 + b"\0libgtk-4.so." + b"4"*6400)
        page = self.search(text="Test", limit=1)
        self.assertEqual(page["ui_markers"], [])
        self.assertEqual(page["items"][0]["offset"], 0)
        for size in (4096, 65536):
            with patch("sweatkit.recover_file.MAX_CODE", 1 if size == 4096 else size + 8):
                tag = b"Qt6Core.dll"
                self.src.write_bytes(bytes(size-len(tag)) + tag + b".bak")
                self.assertEqual(self.search()["ui_markers"], [])
                self.src.write_bytes(bytes(size-len(tag)) + tag + b"\0")
                self.assertEqual(self.search()["ui_markers"][0]["family"], "Qt")

    def test_binary_cursor_roundtrip_and_early_validation(self):
        for offset in (0, 512, 1 << 53, (1 << 63)-1):
            wire = pair_mcp.clean(offset, 128, final=True)[0]
            self.assertEqual(pair_mcp.binary_cursor(wire), offset)
        self.assertEqual(self.search(text="Hello", start="512"), self.search(text="Hello", start=512))
        with patch.object(Source, "_hash", side_effect=AssertionError("unexpected file read")):
            for extra in (dict(limit=0), dict(start=-1), dict(start=str(1 << 63)), dict(start="1.0"),
                          dict(text="😀"*65), dict(encoding="utf8")):
                args = dict({"text":"x"}, **extra)
                self.assertRaises(ValueError, self.search, **args)
                op = dict(call="recover", args=["Demo"], kw=args)
                self.assertRaises(ValueError, self.api.call, "execute", dict(file="Demo.swt", ops=[op]))


@unittest.skipUnless(sys.platform == "linux", "Linux label copies")
class CombinedLabels(Workspace):
    def setUp(self):
        super().setUp()
        self.label = dict(name="demo.greeting", find="Hello", replace="Hi", pad=True)
        self.meta = self.root / "Demo.swt"

    def request(self, p=None, changes=None, **extra):
        op = dict(call="relabel", args=["Demo.swt", None, changes if changes is not None else [self.label]],
                  kw=dict(recover=True))
        if p is not None:
            op["args"][1] = p["result"]["source_artifact"]
            op["kw"]["binary_sha256"] = p["result"]["source_sha256"]
            extra.setdefault("commit", p["preview"])
        return dict(file="New.swt", ops=[op], **extra)

    def execute(self, *args, **kwargs):
        return self.api.call("execute", self.request(*args, **kwargs))

    def test_both_files_have_canonical_maps_after_save(self):
        labels = [self.label, dict(name="demo.title", find="Title", replace="Words")]
        p = self.execute(changes=labels)
        self.assertEqual(list(self.root.iterdir()), [self.src])
        result = p["result"]
        self.assertEqual([r["encoding"] for r in result["replacements"]], ["ascii", "utf-16le"])
        self.assertEqual([r["offset"] for r in result["replacements"]], [512, 528])
        self.assertEqual(result["replacements"][0]["hex"], b"Hi   ".hex())
        with patch("sweatkit.recover_labels._replace", side_effect=AssertionError("repeated preview")):
            saved = self.execute(p, labels)
        self.assertEqual(saved["artifact"], p["preview"])
        self.assertEqual(self.src.read_bytes(), fixture())
        self.assertEqual((self.root / "New").read_bytes(),
                         fixture().replace(b"Hello", b"Hi   ").replace(
                             "Title".encode("utf-16le"), "Words".encode("utf-16le")))
        for name, annotations in (("Demo", []), ("New", result["labels"])):
            raw = (self.root / (name + ".swt")).read_bytes()
            fresh = recover_record.create(Source(self.root / name), "")
            self.assertEqual(raw, recover_record._encode(dict(fresh.values, annotations=annotations)))
            verified = self.api.call("execute", dict(file=name + ".swt", ops=[["verify"]]))["result"]
            self.assertTrue(verified["verified"])
        self.assertIsNone(self.api.label_preview)
        self.assertRaises(ValueError, self.execute, p)

    def test_only_next_request_can_reuse_an_approved_proposal(self):
        p = self.execute()
        self.assertIsNotNone(self.api.label_preview)
        self.api.call("execute", dict(file="Demo.swt", ops=[["recover", "Demo"]]))
        self.assertIsNone(self.api.label_preview)
        self.assertEqual(self.execute(p)["artifact"], p["preview"])

    def test_public_reply_mutation_never_changes_private_approval(self):
        p = self.execute()
        p["result"]["labels"][0]["name"] = "forged"
        p["result"]["replacements"][0]["offset"] = 0
        saved = self.execute(p)
        self.assertEqual(saved["result"]["labels"][0]["name"], "demo.greeting")
        self.assertEqual(saved["result"]["replacements"][0]["offset"], 512)

    def test_no_ambiguous_partial_or_unchecked_find(self):
        for fields in (dict(find="ell"), dict(find="Hell"), dict(find="missing"),
                       dict(pad=False), dict(pad="true"), dict(replace="longer"),
                       dict(replace="Hello"), dict(encoding="utf-16be"), dict(offset=0),
                       dict(name="file"), dict(replace=""), dict(find=12)):
            self.assertRaises(ValueError, self.execute, changes=[dict(self.label, **fields)])
        dup = bytearray(fixture())
        dup[550:555] = b"Hello"
        self.src.write_bytes(dup)
        self.assertRaisesRegex(ValueError, "ambiguous", self.execute)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_approvals_are_literal_and_write_gated(self):
        p = self.execute()
        with pair_mcp.API(self.root) as reader:
            self.assertEqual(reader.call("execute", self.request()), p)
            self.assertRaises(ValueError, reader.call, "execute", self.request(p))
        for shape in ("digest", "base", "missing", "different", "stage", "mix", "commit", "pick"):
            req = self.request(p)
            op = req["ops"][0]
            if shape == "digest":
                op["kw"]["binary_sha256"] = "0"*64
            elif shape == "missing":
                del op["kw"]["binary_sha256"]
            elif shape == "base":
                op["args"][1] = "0"*64
            elif shape == "different":
                op["args"][2] = [dict(self.label, replace="bye")]
            elif shape == "stage":
                req["stage"] = True
            elif shape == "mix":
                req["ops"].append(["info"])
            elif shape == "commit":
                req["commit"] = "new"
            else:
                op["pick"] = ["absent"]
            self.assertRaises(ValueError, self.api.call, "execute", req)
            self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_binary_or_map_change_invalidates_approval(self):
        p = self.execute()
        self.src.write_bytes(fixture().replace(b"Hello", b"World"))
        self.assertRaises(ValueError, self.execute, p)
        self.src.write_bytes(fixture())
        p = self.execute()
        self.meta.write_bytes(b"another writer")
        self.assertRaises(ValueError, self.execute, p)
        self.assertEqual(self.meta.read_bytes(), b"another writer")

    def test_forged_observations_do_not_seed_trusted_analysis(self):
        observed = recover_record.create(Source(self.src), "")
        values = observed.values
        values["observations"][1]["note"] = "invented"
        raw = recover_record._encode(values)
        self.meta.write_bytes(raw)
        self.api.call("execute", dict(file="Demo.swt", ops=[["verify"]]))
        op = ["relabel", "Demo.swt", hashlib.sha256(raw).hexdigest(), [self.label]]
        with self.assertRaisesRegex(ValueError, "observations differ"):
            self.api.call("execute", dict(file="New.swt", ops=[op]))
        self.assertFalse((self.root / "New.swt").exists())

    def test_recovery_publication_rollback_at_each_install(self):
        install = pair_io._Publication.install
        for stop in ("Demo.swt", "New", "New.swt"):
            def interrupted(journal, dest, old):
                install(journal, dest, old)
                if dest.name == stop:
                    raise OSError("injected interruption")
            p = self.execute()
            with patch.object(pair_io._Publication, "install", interrupted):
                self.assertRaises(ValueError, self.execute, p)
            self.assertEqual(list(self.root.iterdir()), [self.src])
            self.assertEqual(self.src.read_bytes(), fixture())
