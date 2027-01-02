"""Small text helpers shared by sources and parsers."""
import html
import math
import re
from html.parser import HTMLParser

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}
_SKIP = {"script", "style", "noscript", "template"}


class _Stripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag == "li":
            self.out.append("\n• ")
        elif tag in _BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(value: object) -> str:
    """Strip tags, keep paragraph and list breaks. Safe on plain text and on None."""
    if not value or not isinstance(value, str):
        return ""
    if "<" not in value and "&" not in value:
        return clean(value)
    if "&lt;" in value and "<" not in value:  # entity-escaped HTML (Greenhouse)
        value = html.unescape(value)
    parser = _Stripper()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return clean(re.sub(r"<[^>]+>", " ", value))
    return clean("".join(parser.out))


def clean(value: str) -> str:
    value = value.replace("\xa0", " ").replace("\r", "").replace("\u200b", "")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r" ?\n ?", "\n", value)
    return re.sub(r"\n{3,}", "\n\n", value).strip()


def s(value: object) -> str:
    """Any scraped value as a trimmed string. None and NaN become ''."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()
