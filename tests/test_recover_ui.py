"""Synthetic text and inert byte windows only."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sweatkit import recover_file
from sweatkit.recover_ui import hints, qt_evidence


class QtEvidence(unittest.TestCase):
    def test_recognizable_module_and_symbol_names(self):
        for marker in (
            b"libQt5Widgets.so.5", b"libQt6Gui.so.6.8.1", b"Qt6Core.dll", b"QT5WIDGETSD.DLL",
            b"@rpath/QtWidgets.framework/Versions/A/QtWidgets", b"libQt6Core.6.dylib",
            b"qt_version_tag", b"qt_version_tag_6_4", b"qt_static_metacall",
            b"_ZN16QCoreApplication9translateEPKcS1_S1_i", b"__ZN12QApplication4execEv",
            b"QCoreApplication::translate", b"_ZN6QLabel7setTextERK7QString",
        ):
            with self.subTest(marker=marker):
                source = SimpleNamespace(data=b"\xff\0" + marker + b"\0other")
                self.assertIs(qt_evidence(source), True)

    def test_weak_or_partial_names_are_insufficient(self):
        for data in (
            b"", b"Qt\0Qt 6\0QuickTime\0QObject-like\0QLabel { color: red }",
            b"libQt6Foo.so.6", b"QtWidgetsExtra.framework", b"Qt6Core.dll.bak",
            b"NotQt5Widgets.dll", b"libQt5Core.something", b"qt_version_tagged",
            b"libQt6Gui.so.123456", b"QCoreApplication::translateAgain",
            b"_ZN12QApplicationHelper", b"_" * 65536 + b"\0Qt6Gui.dll",
        ):
            with self.subTest(data=data[:30]):
                self.assertIs(qt_evidence(SimpleNamespace(data=data)), False)

    def test_snapshot_and_guarded_source_limits(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve() / "inert"
            marker = b"\0libQt6Widgets.so.6\0"
            path.write_bytes(bytes(4096) + marker)
            self.assertTrue(qt_evidence(recover_file.Source(path)))
            with patch.object(recover_file, "MAX_CODE", 0):
                source = recover_file.Source(path)
                self.assertIsNone(source.data)
                self.assertFalse(qt_evidence(source))
                path.write_bytes(marker + bytes(4097))
                self.assertRaisesRegex(ValueError, "changed", qt_evidence, source)
                self.assertTrue(qt_evidence(recover_file.Source(path)))

    def test_one_guarded_head_read(self):
        reads = []

        class Guarded:
            data = None

            def __getitem__(self, key):
                reads.append(key)
                return b"qt_version_tag\0"

        self.assertTrue(qt_evidence(Guarded()))
        self.assertEqual(reads, [slice(None, 4096)])


class UIHints(unittest.TestCase):
    def test_label_needs_qt_literal_context_and_plausible_text(self):
        for context in (".rodata", ["file", "label..rodata"], (".rodata.str1.1",),
                        [dict(name=".rdata")], "__TEXT.__cstring", "__TEXT.__ustring"):
            with self.subTest(context=context):
                self.assertEqual(hints("保存", context, qt=True), ["qt-label-candidate"])
                self.assertEqual(hints("保存", context), [])
        for context in (None, [], ".text", ".dynstr", "notrodata", "label..rodata.bak",
                        [dict(name="file", note=".rodata")]):
            self.assertEqual(hints("Save", context, qt=True), [])
        for text in ("", " ", "1234", "QMainWindow", "_ZN12QApplication4execEv",
                     "libQt6Core.so.6", "Foo::run()", "/tmp/notes", "x=y", "A" * 161,
                     "rgb(" + " " * 4092, "rgb(999,0,0)", "bad@example.org", "func()"):
            with self.subTest(text=text):
                self.assertEqual(hints(text, ".rodata", qt=True), [])

    def test_fixed_order_and_no_duplicate_or_echoed_tokens(self):
        self.assertEqual(hints("&Öffnen %1 und %L2 (&O)", ".rodata", qt=True),
                         ["qt-label-candidate", "placeholder", "mnemonic"])
        self.assertEqual(hints('<HTML><b style="color:#abcdef">%1 &amp; %2</b></HTML>', []),
                         ["rich-text", "color", "placeholder"])
        self.assertEqual(hints("QPushButton:hover {\ncolor: #abc; background: #FF00ff;\n}", []),
                         ["qt-stylesheet", "color"])

    def test_markup_and_declarations(self):
        for text in ("<qt>Info</qt>", "<p class='title'>Title</p>", "Line<br/>two",
                     '<a href="#abc">Issue #123</a>'):
            self.assertEqual(hints(text, []), ["rich-text"])
        self.assertEqual(hints('<font color="#ffe">Label</font>', []), ["rich-text", "color"])
        for text in ("2 < 5 > 1", "<buttonish>", "<ſpan>", "<b", "QLabel { nope }",
                     "QWidget {color: red", "body { padding: 2px; }", "color: red;"):
            self.assertEqual(hints(text, []), [])
        self.assertEqual(hints("color: #001122;", []), ["color"])
        self.assertEqual(hints("color: #001122;", [], qt=True), ["qt-stylesheet", "color"])
        self.assertEqual(hints("Color: Blue", ".rodata", qt=True), ["qt-label-candidate"])
        self.assertEqual(hints("body { color: #001122; }", [], qt=True), ["color"])
        self.assertEqual(hints("QLabel#abc { font-size: 9pt; }", []), ["qt-stylesheet"])

    def test_only_complete_color_literals(self):
        for text in ("#abc", "#aA00Ff", "#ff00aa00", "rgb(255,0, 7)", "rgba(9, 8, 7, 0.5)"):
            self.assertEqual(hints(text, ".rodata", qt=True), ["color"])
        for text in ("#ab", "#12345", "#abcdefg", "#123456789", "Issue #123", "rgb(999,0,0)",
                     "rgba(0,0,0)", "rgb(0,0,0,0)", "word#fff"):
            self.assertEqual(hints(text, []), [])

    def test_placeholders_and_mnemonics(self):
        for text in ("%1", "%99", "%L1", "%n file(s)", "%Ln", "进度 %1%", "%%%2"):
            self.assertEqual(hints(text, ".rodata"), ["placeholder"])
        for text in ("&File", "E&xit", "保存(&S)", "&&&Open"):
            self.assertEqual(hints(text, []), ["mnemonic"])
        for text in ("%%1", "%0", "%100", "%name", "100% done", "%૧", "A && B", "&&Open",
                     "R&D", "AT&T", "Rock & Roll", "&amp;", "&#123;", "https://x/a%20b?a=1&b=2"):
            self.assertEqual(hints(text, []), [])

    def test_untrusted_unicode_and_oversized_text(self):
        for bad in ("\0", "\x1b", "\u202e", "\u2066", "\ud800", "\ufffd", "<" * 4097):
            self.assertEqual(hints("&Save %1" + bad, ".rodata", qt=True), [])
        self.assertEqual(hints("До&бавить", ".rodata", qt=True),
                         ["qt-label-candidate", "mnemonic"])
