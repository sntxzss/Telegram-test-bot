"""Convert WooCommerce HTML descriptions into plain text and a list of specs.

On dia-n.com the technical characteristics live in an HTML <table> inside the
product description (WooCommerce attributes are empty), so we extract the
two-column table rows as specs and render the rest as readable text.
"""

import html
import re
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "tr", "br"}


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.specs: list[tuple[str, str]] = []
        self._table_depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self._table_depth += 1
        elif tag == "tr" and self._table_depth:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "li" and not self._table_depth:
            self.parts.append("\n• ")
        elif tag in _BLOCK_TAGS and not self._table_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "table":
            self._table_depth = max(0, self._table_depth - 1)
        elif tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(_clean(" ".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            cells = [c for c in self._row if c]
            if len(cells) >= 2:
                self.specs.append((cells[0], " ".join(cells[1:])))
            self._row = None
        elif tag in _BLOCK_TAGS and not self._table_depth:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif not self._table_depth:
            self.parts.append(data)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_description(raw_html: str) -> tuple[str, list[tuple[str, str]]]:
    """Return (plain_text, specs)."""
    parser = _Parser()
    parser.feed(raw_html or "")
    parser.close()
    text = "".join(parser.parts)
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line in ("", "•"):
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(line)
    plain = "\n".join(out).strip()
    # Drop a dangling heading like "Технічні характеристики" left where the table was
    plain = re.sub(r"\n*Технічні характеристики\s*$", "", plain).strip()
    return plain, parser.specs


def html_to_text(raw_html: str) -> str:
    return parse_description(raw_html)[0]


def unescape(text: str) -> str:
    return html.unescape(text or "").strip()
