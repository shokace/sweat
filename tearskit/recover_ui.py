"""Small, descriptive clues for recovered strings. No markup is rendered."""

import re


# Probe the prefix only, even when a complete snapshot is available. A guarded
# Source slice is limited to 4096 bytes. These markers do not prove linkage.
_QT_MODULE = rb"(?:Core|Gui|Widgets|Qml|Quick|QuickWidgets|Network|Svg|OpenGL)"
_QT_MARKER = re.compile(
    rb"(?<![\w.])(?:"
    rb"libQt[56]" + _QT_MODULE + rb"(?:\.so(?:\.[0-9]{1,3}){0,3}|(?:\.[0-9]{1,3}){0,3}\.dylib)"
    rb"|(?i:Qt[56]" + _QT_MODULE + rb"d?\.dll)"
    rb"|Qt" + _QT_MODULE + rb"\.framework"
    rb"|qt_version_tag(?:_[56]_[0-9]{1,3})?|qt_(?:static_)?metacall"
    rb"|QCoreApplication::translate|QApplication::exec|QMetaObject::activate"
    rb")(?![\w.])"
    rb"|(?<!\w)_{1,2}ZNK?(?:16QCoreApplication|15QGuiApplication|12QApplication"
    rb"|11QMetaObject|7QWidget|6QLabel|11QPushButton)"
    rb"(?=[0-9]|[CD][0-9])"
)


def qt_evidence(source) -> bool:
    """Look for recognizable module or symbol names in a Source's head."""
    return any(row["family"] == "Qt" for row in markers(source))


_MARKERS = (
    ("Qt", _QT_MARKER),
    ("GTK", re.compile(rb"(?<![\w.])(?:libgtk-(?:[34]\.so\.[0-9]{1,3}|x11-2\.0\.so\.0)"
                       rb"|libgtk-[34]-[0-9]{1,3}\.dll)(?![\w.])")),
    ("AppKit", re.compile(rb"/AppKit\.framework/(?:Versions/[^/\0]{1,8}/)?AppKit\0")),
    ("Win32 UI", re.compile(rb"(?i)(?<![\w.])user32\.dll(?![\w.])")),
    ("Windows Forms", re.compile(rb"(?<![\w.])System\.Windows\.Forms(?:\.dll)?\0")),
    ("WPF", re.compile(rb"(?<![\w.])PresentationFramework(?:\.dll)?\0")),
)


def markers(source):
    """Return literal evidence only. A module name does not establish a dependency."""
    # Look ahead only for the boundary checks. Truncation inside a longer
    # filename must not turn it into an exact module marker.
    limit = (64 << 10) if source.data is not None else 4096
    if source.data is not None:
        head = source.data[:limit + 2]
    else:
        head = source[:limit]
        if len(head) == limit:
            head += source[limit:limit + 2]
    found = []
    for family, pattern in _MARKERS:
        hit = pattern.search(head)
        if hit and hit.end() <= limit and len(hit.group()) <= 96:
            found.append(dict(family=family, offset=hit.start(), hex=hit.group().hex()))
    return found


_LITERALS = re.compile(
    r"(?:^|\.)(?:rodata(?:\.str[0-9]+\.[0-9]+)?|rdata|rsrc|__cstring|__ustring)\Z"
)
_NOT_LABEL = re.compile(r"^#|^Q[A-Z]|\w\.\w|^[A-Za-z0-9]+\((?!&)|\(\)$")
_RICH = re.compile(
    r"<(?:html|qt|body|p|br|hr|span|div|font|b|i|u|a|strong|em|h[1-6]|img|ul|ol|li|table|tr|td)"
    r"(?:\s[^<>]*)?/?>", re.ASCII | re.IGNORECASE,
)
_COLOR_ATTRIBUTE = re.compile(r"\s(?:color|bgcolor|style)\s*=", re.ASCII | re.IGNORECASE)
_WIDGET = re.compile(r"\bQ[A-Z][a-z][A-Za-z0-9]*\b")
_PROPERTY = re.compile(
    r"(?:^|;)\s*(?:color|background(?:-color|-image)?|border(?:-[a-z-]+)?|font(?:-[a-z-]+)?"
    r"|padding|margin|min-width|max-width|selection-color|selection-background-color|qproperty-\w+)"
    r"\s*:\s*[^\s;{}]", re.ASCII | re.IGNORECASE,
)
_CHANNEL = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[0-9]{1,2})"
_RGB = rf"\(\s*{_CHANNEL}\s*,\s*{_CHANNEL}\s*,\s*{_CHANNEL}\s*"
_COLOR = re.compile(
    r"(?<![\w#])(?:#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})"
    rf"|rgb{_RGB}\)|rgba{_RGB},\s*(?:{_CHANNEL}|0?\.[0-9]+)\s*\))(?!\w)",
    re.ASCII | re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"%L?(?:[1-9][0-9]?|n)(?![0-9A-Za-z_])")
_MNEMONIC = re.compile(r"(?<!\w)&(?=[^\W_])|&(?=[^\W_]{2})")


def _literal_context(context):
    # A caller can pass section names or the containing map rows. Only the
    # name is relevant here. A user-supplied note never grants Qt evidence.
    if not isinstance(context, (list, tuple)):
        context = (context,)
    for item in context:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and _LITERALS.search(name):
            return True
    return False


def _declarations(text, qt):
    """Check the first rule or a bare declaration such as 'color: #fff;'."""
    selector, brace, body = text.partition("{")
    if brace:
        body, close, _ = body.partition("}")
        if not close:
            return None, False
        qt = _WIDGET.search(selector) is not None
    else:
        body = text
    if not _PROPERTY.search(body):
        return None, False
    # A label such as "Color: Blue" is too ambiguous on its own.
    if not brace and ";" not in body and not _COLOR.search(body):
        return None, False
    return body, qt


def hints(text, context, *, qt=False) -> list[str]:
    """Return fixed tokens in display order. Context holds containing ranges."""
    if not text or len(text) > 4096 or "\ufffd" in text:
        return []
    if not text.isprintable() and any(not c.isprintable() and c not in "\r\n\t" for c in text):
        return []
    text = text.strip()
    rich = _RICH.search(text)
    if rich:
        style = plain = False
        color = any(_COLOR_ATTRIBUTE.search(tag[0]) and _COLOR.search(tag[0])
                    for tag in _RICH.finditer(text))
    else:
        body, style = _declarations(text, qt)
        color = _COLOR.search(body) if body else _COLOR.fullmatch(text)
        plain = not (body or color or "::" in text or any(c in text for c in "/\\_=;{}<>@"))
    visible, markers = _PLACEHOLDER.subn("", text.replace("%%", ""))
    result = []
    if (qt and plain and 2 <= len(text) <= 160 and text.isprintable()
            and any(c.isalpha() for c in visible) and not _NOT_LABEL.search(text)
            and _literal_context(context)):
        result.append("qt-label-candidate")
    if rich:
        result.append("rich-text")
    if style:
        result.append("qt-stylesheet")
    if color:
        result.append("color")
    if markers and "://" not in text:
        result.append("placeholder")
    if plain and _MNEMONIC.search(text.replace("&&", "")):
        result.append("mnemonic")
    return result
