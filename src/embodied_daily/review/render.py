from __future__ import annotations

import html
import re
import urllib.parse


_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_CITATION_RE = re.compile(r"\[S:([A-Za-z0-9_-]+)\]")
_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"\*([^*\n]+)\*")


def _url_safe(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _inline(raw: str) -> str:
    links: list[str] = []

    def collect(match: re.Match[str]) -> str:
        label, url = match.group(1), match.group(2).strip()
        token = f"\x00LINK{len(links)}\x00"
        if _url_safe(url):
            links.append(
                f'<a href="{html.escape(url, quote=True)}" rel="noopener noreferrer">'
                f"{html.escape(label)}</a>"
            )
        else:
            links.append(html.escape(label))
        return token

    replaced = _LINK_RE.sub(collect, raw)
    escaped = html.escape(replaced)
    # Internal evidence IDs are needed in editable Markdown for the quality
    # gate, but must not clutter the rendered article. The visible source link
    # and source-verification metadata provide reader-facing provenance.
    escaped = _CITATION_RE.sub("", escaped)
    escaped = _CODE_RE.sub(r"<code>\1</code>", escaped)
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC_RE.sub(r"<em>\1</em>", escaped)
    for index, anchor in enumerate(links):
        escaped = escaped.replace(f"\x00LINK{index}\x00", anchor)
    return escaped


def markdown_to_html(markdown: str) -> str:
    """Render the deliberately small Markdown subset used by article drafts."""
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            output.append("<p>" + _inline(" ".join(item.strip() for item in paragraph)) + "</p>")
            paragraph.clear()

    def flush_list() -> None:
        if list_items:
            output.append("<ul>" + "".join(f"<li>{_inline(item)}</li>" for item in list_items) + "</ul>")
            list_items.clear()

    for line in lines:
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            flush_list()
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1))
            output.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue
        if stripped.startswith("- "):
            flush_paragraph()
            list_items.append(stripped[2:])
            continue
        if stripped.startswith("> "):
            flush_paragraph()
            flush_list()
            output.append("<blockquote>" + _inline(stripped[2:]) + "</blockquote>")
            continue
        if stripped in {"---", "***", "___"}:
            flush_paragraph()
            flush_list()
            output.append("<hr>")
            continue
        flush_list()
        paragraph.append(line)
    flush_paragraph()
    flush_list()
    return "\n".join(output)
