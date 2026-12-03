"""Static builder for learn.alplab.co (stdlib Python only).

Reads `posts/<slug>/meta.json` + `body.html` (+ optional `demo.js`) and emits:
  - `site_local/`  when `public=False` (includes drafts, marked with a DRAFT pill)
  - `site_public/` when `public=True`  (published only + _headers, posts.json,
                                        feed.xml, llms.txt, robots.txt, sitemap.xml)
"""
from __future__ import annotations

import datetime as dt
import html
from html.parser import HTMLParser
import json
import math
import os
import re
import shutil
import threading
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSTS_DIR = os.path.join(ROOT, "posts")
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
SITE_LOCAL = os.path.join(ROOT, "site_local")
SITE_PUBLIC = os.path.join(ROOT, "site_public")
SITE_URL = "https://learn.alplab.co"

SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
_XML_ILLEGAL_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")
_TAG_STRIP_RX = re.compile(r"<[^>]+>")
_SVG_STRIP_RX = re.compile(r"<svg\b.*?</svg>", re.IGNORECASE | re.DOTALL)
_SITE_URL_RX = re.compile(r"https?://[^\s)>\"']+")
_URL_ATTRS = frozenset({"href", "src", "xlink:href", "formaction", "action", "srcset", "poster", "ping"})
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})
_RAW_DATA_TAGS = frozenset({"title", "textarea", "xmp", "noembed", "noframes"})
_SVG_ACTIVE_TAGS = frozenset({"foreignobject", "set", "animate", "animatetransform", "animatemotion"})
_FRAGMENT_FORBIDDEN_TAGS = frozenset({
    "script", "style", "iframe", "object", "embed", "base", "meta", "link",
    *_RAW_DATA_TAGS, *_SVG_ACTIVE_TAGS,
})
_PUBLIC_FORBIDDEN_TAGS = frozenset({
    "style", "iframe", "object", "embed", "base", "textarea", "xmp", "noembed", "noframes",
    *_SVG_ACTIVE_TAGS,
})
_SAFE_META_NAMES = frozenset({"viewport", "description", "theme-color"})

CSP = (
    "default-src 'none'; script-src 'self'; "
    "style-src 'self' https://api.fontshare.com https://cdn.fontshare.com; "
    "font-src https://cdn.fontshare.com https://api.fontshare.com; "
    "img-src 'self' data:; "
    "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

PUBLIC_HEADERS = (
    "/*\n"
    f"  Content-Security-Policy: {CSP}\n"
    "  X-Content-Type-Options: nosniff\n"
    "  Referrer-Policy: no-referrer\n"
    "  X-Frame-Options: DENY\n"
    "/posts.json\n"
    "  Content-Type: application/json; charset=utf-8\n"
    "  Access-Control-Allow-Origin: *\n"
    "  Cache-Control: public, max-age=300\n"
    "/feed.xml\n"
    "  Content-Type: application/atom+xml; charset=utf-8\n"
    "  Access-Control-Allow-Origin: *\n"
    "  Cache-Control: public, max-age=300\n"
    "/llms.txt\n"
    "  Content-Type: text/plain; charset=utf-8\n"
    "  Access-Control-Allow-Origin: *\n"
    "  Cache-Control: public, max-age=300\n"
    "/robots.txt\n"
    "  Content-Type: text/plain; charset=utf-8\n"
    "  Cache-Control: public, max-age=3600\n"
    "/sitemap.xml\n"
    "  Content-Type: application/xml; charset=utf-8\n"
    "  Cache-Control: public, max-age=300\n"
)

_FAVICON = (
    "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
    "<rect width='64' height='64' fill='%230D52A1'/>"
    "<rect x='38' y='38' width='14' height='14' fill='%239DBDE8'/></svg>"
)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _has_ctrl(s: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in s)


def _safe_http_url(raw: object) -> str:
    s = str(raw or "").strip()
    if not s or len(s) > 500 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in s):
        return ""
    try:
        parsed = urlsplit(s)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return s


def _is_safe_single_url(s: str, *, allow_icon_svg: bool = False) -> bool:
    if not s:
        return True
    if _has_ctrl(s):
        return False
    if allow_icon_svg and s.startswith("data:image/svg+xml,"):
        return True
    if s.startswith("\\") or s.startswith("//") or s.startswith("/\\") or s.startswith("\\/"):
        return False
    if s.startswith(("#", "/", "./", "../")):
        return True
    try:
        parsed = urlsplit(s)
    except ValueError:
        return False
    if not parsed.scheme:
        return not parsed.netloc
    return parsed.scheme.lower() in ("http", "https")


def _safe_attr_url(tag: str, attr_name: str, val: str, attrs_map: dict[str, str]) -> bool:
    s = (val or "").strip()
    if not s:
        return True
    if _has_ctrl(s):
        return False
    if attr_name == "srcset":
        for candidate in s.split(","):
            tok = candidate.strip().split(None, 1)[0] if candidate.strip() else ""
            if tok and not _is_safe_single_url(tok):
                return False
        return True
    if attr_name == "ping":
        return all(_is_safe_single_url(tok) for tok in s.split())
    allow_icon = tag == "link" and attr_name == "href" and attrs_map.get("rel", "").strip().lower() == "icon"
    return _is_safe_single_url(s, allow_icon_svg=allow_icon)


class _CspHtmlInspector(HTMLParser):
    def __init__(self, label: str, *, full_document: bool = False):
        super().__init__(convert_charrefs=False)
        self.label = label
        self.full_document = full_document
        self.issues: list[str] = []
        self._stack: list[str] = []

    def _in_foreign(self) -> bool:
        return any(t in ("svg", "math") for t in self._stack)

    def _in_head(self) -> bool:
        return "head" in self._stack

    def _check_tag(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
        t = (tag or "").lower()
        ln = self.getpos()[0]
        forbidden = _PUBLIC_FORBIDDEN_TAGS if self.full_document else _FRAGMENT_FORBIDDEN_TAGS
        if t in forbidden:
            self.issues.append(f"{self.label}:{ln}: <{t}> element breaks strict CSP")
        if self.full_document and t == "title":
            if self._in_foreign() or not self._in_head():
                self.issues.append(f"{self.label}:{ln}: <title> outside document <head> breaks strict CSP")

        seen_attrs: set[str] = set()
        first_attrs: dict[str, str] = {}
        for k, v in attrs:
            aname = str(k or "").strip().lower()
            aval = v or ""
            if not aname:
                continue
            if aname in seen_attrs:
                self.issues.append(f"{self.label}:{ln}: duplicate attribute '{aname}' on <{t}>")
                continue
            seen_attrs.add(aname)
            first_attrs[aname] = aval

        if t == "script" and self.full_document:
            src = first_attrs.get("src", "").strip()
            if (not src or _has_ctrl(src) or not src.startswith("/")
                    or src.startswith(("//", "/\\"))):
                self.issues.append(f"{self.label}:{ln}: <script> must load a local same-origin src")

        if t == "meta" and self.full_document:
            if "http-equiv" in first_attrs:
                self.issues.append(f"{self.label}:{ln}: <meta http-equiv> forbidden under strict CSP")
            elif "charset" not in first_attrs:
                mname = first_attrs.get("name", "").strip().lower()
                if mname not in _SAFE_META_NAMES:
                    self.issues.append(f"{self.label}:{ln}: unexpected <meta name={mname!r}>")

        for aname, aval in first_attrs.items():
            if aname == "style":
                self.issues.append(f"{self.label}:{ln}: inline style= attribute breaks CSP")
            elif aname.startswith("on"):
                self.issues.append(f"{self.label}:{ln}: inline event handler '{aname}' breaks CSP")
            elif aname in _URL_ATTRS and not _safe_attr_url(t, aname, aval, first_attrs):
                self.issues.append(f"{self.label}:{ln}: unsafe URL scheme in {aname}= on <{t}>")

        if not self_closing and t not in _VOID_TAGS:
            self._stack.append(t)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_tag(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_tag(tag, attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        t = (tag or "").lower()
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx] == t:
                del self._stack[idx:]
                break


def inspect_html_csp(html_str: str, label: str, *, full_document: bool = False) -> list[str]:
    """Return strict CSP/XSS violations found via stdlib HTMLParser."""
    parser = _CspHtmlInspector(label, full_document=full_document)
    parser.feed(html_str or "")
    parser.close()
    return parser.issues


def validate_fragment(body_html: str, slug: str) -> None:
    """Reject dangerous or CSP-violating constructs in authored post HTML."""
    issues = inspect_html_csp(body_html, f"{slug}/body.html", full_document=False)
    if issues:
        raise ValueError(issues[0])


def _estimate_read_minutes(body_html: str) -> int:
    text = _TAG_STRIP_RX.sub(" ", _SVG_STRIP_RX.sub(" ", body_html or ""))
    words = len(html.unescape(text).split())
    return max(1, math.ceil(words / 200))


def _xml_clean(val: object) -> str:
    return _XML_ILLEGAL_RX.sub("", str(val or ""))


def _rfc3339(ts: object) -> str:
    s = str(ts or "").strip()
    if not s:
        return "1970-01-01T00:00:00Z"
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            dt.date.fromisoformat(s)
            return f"{s}T00:00:00Z"
        except ValueError:
            return "1970-01-01T00:00:00Z"
    try:
        parsed = dt.datetime.fromisoformat(s[:-1] + "Z" if s.endswith("z") else s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        else:
            parsed = parsed.astimezone(dt.timezone.utc)
        return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return "1970-01-01T00:00:00Z"


def _write_if_changed(dst_path: str, raw: bytes) -> None:
    try:
        with open(dst_path, "rb") as cur:
            if cur.read() == raw:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = os.path.join(
        os.path.dirname(dst_path),
        f".{os.path.basename(dst_path)}.{os.getpid()}.{threading.get_ident()}.tmp",
    )
    with open(tmp_path, "wb") as dst:
        dst.write(raw)
    os.replace(tmp_path, dst_path)


def load_posts(posts_dir: str = POSTS_DIR, *, include_drafts: bool = False) -> list[dict]:
    """Load, validate, and sort post bundles from posts/<slug>/."""
    if not os.path.isdir(posts_dir):
        return []
    posts: list[dict] = []
    for entry in sorted(os.listdir(posts_dir)):
        if entry.startswith("."):
            continue
        pdir = os.path.join(posts_dir, entry)
        if not os.path.isdir(pdir):
            continue
        meta_path = os.path.join(pdir, "meta.json")
        body_path = os.path.join(pdir, "body.html")
        if not os.path.isfile(meta_path) or not os.path.isfile(body_path):
            continue
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
        if not isinstance(meta, dict):
            raise ValueError(f"{entry}/meta.json must be a JSON object")
        slug = str(meta.get("slug") or entry).strip().lower()
        if slug != entry or not SLUG_RX.fullmatch(slug):
            raise ValueError(f"invalid post slug {slug!r} in folder {entry!r}")
        status = str(meta.get("status") or "draft").strip().lower()
        if status not in ("draft", "published"):
            raise ValueError(f"{slug}: status must be 'draft' or 'published', got {status!r}")
        if not include_drafts and status != "published":
            continue
        title = str(meta.get("title") or "").strip()
        if not title:
            raise ValueError(f"{slug}: missing required title")
        with open(body_path, encoding="utf-8") as f:
            body_html = f.read()
        validate_fragment(body_html, slug)

        demo_path = os.path.join(pdir, "demo.js")
        has_demo = os.path.isfile(demo_path)
        sources: list[dict] = []
        for s in meta.get("sources") or []:
            if isinstance(s, dict):
                u = _safe_http_url(s.get("url"))
                lbl = str(s.get("label") or "").strip()[:160] or u
                if u:
                    sources.append({"label": lbl, "url": u})

        raw_tags = meta.get("tags")
        if isinstance(raw_tags, str):
            tag_iter = raw_tags.split(",")
        elif isinstance(raw_tags, list):
            tag_iter = raw_tags
        else:
            tag_iter = []
        tags: list[str] = []
        seen_t: set[str] = set()
        for t in tag_iter:
            tv = str(t or "").strip().lower()
            if tv and tv not in seen_t:
                seen_t.add(tv)
                tags.append(tv)

        raw_rm = meta.get("read_minutes")
        read_minutes = _estimate_read_minutes(body_html)
        if raw_rm is not None and str(raw_rm).strip() != "":
            try:
                parsed_rm = int(raw_rm)
                if parsed_rm > 0:
                    read_minutes = parsed_rm
            except (TypeError, ValueError):
                pass

        published_at = str(meta.get("published_at") or "").strip()
        updated_at = str(meta.get("updated_at") or published_at or "").strip()
        sort_iso = _rfc3339(published_at or updated_at) if (published_at or updated_at) else ""
        posts.append({
            "slug": slug,
            "title": title,
            "subtitle": str(meta.get("subtitle") or "").strip(),
            "topic": str(meta.get("topic") or "general").strip().lower(),
            "tags": tags[:10],
            "status": status,
            "published_at": published_at,
            "updated_at": updated_at,
            "sort_iso": sort_iso,
            "read_minutes": read_minutes,
            "sources": sources,
            "has_demo": has_demo,
            "demo_path": demo_path if has_demo else "",
            "body_html": body_html,
            "permalink": f"{SITE_URL}/{slug}/",
        })

    posts.sort(key=lambda p: (p["sort_iso"], p["slug"]), reverse=True)
    return posts


def _head_shell(*, title: str, description: str, canonical: str, css_href: str, public: bool) -> str:
    esc = html.escape
    alt = (
        '<link rel="alternate" type="application/atom+xml" title="AlpLab Learn (Atom)" href="/feed.xml">\n'
        '<link rel="alternate" type="application/json" title="AlpLab Learn (JSON)" href="/posts.json">\n'
        '<link rel="alternate" type="text/plain" title="AlpLab Learn (LLMs)" href="/llms.txt">\n'
        if public else ""
    )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(title)}</title>\n"
        f'<meta name="description" content="{esc(description)}">\n'
        '<meta name="theme-color" content="#FFFFFF">\n'
        f'<link rel="canonical" href="{esc(canonical)}">\n'
        f"{alt}"
        f'<link rel="icon" href="{_FAVICON}">\n'
        '<link rel="preconnect" href="https://api.fontshare.com" crossorigin>\n'
        '<link rel="preconnect" href="https://cdn.fontshare.com" crossorigin>\n'
        '<link href="https://api.fontshare.com/v2/css?f[]=switzer@400,500,600,700&display=swap" rel="stylesheet">\n'
        f'<link rel="stylesheet" href="{esc(css_href)}">\n'
        "</head>\n"
    )


def _topbar(*, sub: str, stamp: str, is_index: bool = False) -> str:
    learn_attr = ' aria-current="page"' if is_index else ""
    return (
        '<header class="bar">\n'
        '  <div class="wrap bar-inner">\n'
        '    <div class="bar-left">\n'
        f'      <a class="brand" href="/"><span translate="no">ALPLAB</span><span class="sq" aria-hidden="true"></span><span class="sub">/ {html.escape(sub)}</span></a>\n'
        f'      <span class="stamp">{html.escape(stamp)}</span>\n'
        "    </div>\n"
        '    <nav class="nav" aria-label="AlpLab ecosystem">\n'
        '      <a href="https://radar.alplab.co">Radar</a>\n'
        '      <a href="https://radar.alplab.co/models">Models</a>\n'
        '      <a href="https://radar.alplab.co/tools">Tools</a>\n'
        f'      <a href="/"{learn_attr}>Learn</a>\n'
        '      <a href="https://free.alplab.co">Free</a>\n'
        '      <a href="https://alplab.co" target="_blank" rel="noopener">alplab.co ↗</a>\n'
        "    </nav>\n"
        "  </div>\n"
        "</header>\n"
    )


def _footer(*, stamp: str, public: bool) -> str:
    feeds = (
        '      <span class="foot-sep" aria-hidden="true">·</span>\n'
        '      <a href="/feed.xml">Atom feed</a>\n'
        '      <a href="/posts.json">JSON</a>\n'
        '      <a href="/llms.txt">llms.txt</a>\n'
        if public else ""
    )
    return (
        '<footer class="sitefoot">\n'
        '  <div class="wrap foot-inner">\n'
        '    <div class="foot-brand">\n'
        '      <span class="brand-foot"><span translate="no">ALPLAB</span><span class="sq" aria-hidden="true"></span> LEARN</span>\n'
        f'      <span>{html.escape(stamp)}</span>\n'
        "    </div>\n"
        '    <nav class="foot-links" aria-label="AlpLab ecosystem footer">\n'
        '      <a href="https://radar.alplab.co">Radar</a>\n'
        '      <a href="https://radar.alplab.co/models">Models</a>\n'
        '      <a href="https://radar.alplab.co/tools">Tools</a>\n'
        '      <a href="/">Learn</a>\n'
        '      <a href="https://free.alplab.co">Free</a>\n'
        '      <a href="https://alplab.co" target="_blank" rel="noopener">alplab.co ↗</a>\n'
        f"{feeds}"
        "    </nav>\n"
        "  </div>\n"
        "</footer>\n"
    )


def render_index_html(posts: list[dict], *, public: bool, updated_iso: str) -> str:
    esc = html.escape
    topics = sorted({p["topic"] for p in posts})
    topic_btns = ['<button type="button" data-topic="" class="on" aria-pressed="true">All</button>']
    for tp in topics:
        topic_btns.append(f'<button type="button" data-topic="{esc(tp)}" aria-pressed="false">{esc(tp)}</button>')

    items_html = []
    for p in posts:
        date_str = (p["published_at"] or p["updated_at"] or "")[:10]
        search_blob = " ".join([p["title"], p["subtitle"], p["topic"], *p["tags"]]).lower()
        draft_pill = '<span class="badge b-draft">Draft</span>' if p["status"] == "draft" else ""
        demo_pill = '<span class="tag tag-interactive">Interactive</span>' if p["has_demo"] else ""
        tags_html = "".join(f'<span class="tag">{esc(t)}</span>' for t in p["tags"][:4])
        items_html.append(
            f'<li class="post-card" data-topic="{esc(p["topic"])}" data-search="{esc(search_blob)}">\n'
            f'  <a class="post-link" href="/{esc(p["slug"])}/">\n'
            '    <div class="post-meta">\n'
            f'      <span class="post-topic">{esc(p["topic"])}</span>\n'
            + (f'      <span>{esc(date_str)}</span>\n' if date_str else "")
            + f'      <span>{p["read_minutes"]} min read</span>\n'
            + f"      {draft_pill}{demo_pill}\n"
            + "    </div>\n"
            + f'    <h2 class="post-title">{esc(p["title"])}</h2>\n'
            + (f'    <p class="post-sub">{esc(p["subtitle"])}</p>\n' if p["subtitle"] else "")
            + (f'    <div class="tag-row">{tags_html}</div>\n' if tags_html else "")
            + "  </a>\n</li>"
        )

    if not items_html:
        empty_copy = (
            "No published visual explainers yet."
            if public
            else 'No visual explainers yet. Create one or run <code>python3 -m learn.cli preview</code>.'
        )
        list_body = f'<li class="empty-note"><p>{empty_copy}</p></li>'
    else:
        list_body = "\n".join(items_html)

    stamp = f"Updated {updated_iso[:10]}" if updated_iso else ("Public build" if public else "Local preview")
    head = _head_shell(
        title="AlpLab Learn — Visual technical explainers in AI engineering",
        description="Interactive diagrams and visual walkthroughs of core AI systems, inference mechanics, and software architecture.",
        canonical=f"{SITE_URL}/",
        css_href="/style.css",
        public=public,
    )
    return (
        head
        + "<body>\n"
        + '<a class="skip-link" href="#main">Skip to explainers</a>\n'
        + _topbar(sub="LEARN", stamp=stamp, is_index=True)
        + '<section class="masthead">\n'
        + '  <div class="wrap">\n'
        + '    <p class="label eyebrow">ALPLAB · VISUAL EXPLAINERS</p>\n'
        + '    <h1 class="mast-h1">Visual mental models for AI engineering.</h1>\n'
        + '    <p class="mast-copy">Clear technical walkthroughs paired with focused diagrams and interactive controls — built to make systems concepts stick.</p>\n'
        + "  </div>\n"
        + "</section>\n"
        + '<section class="controls" aria-label="Filter explainers">\n'
        + '  <div class="wrap controls-inner">\n'
        + '    <label class="search">\n'
        + '      <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"/><path d="M13 13l4.5 4.5"/></svg>\n'
        + '      <input id="l-q" type="search" aria-label="Search explainers" placeholder="Search topic, concept, tag…" autocomplete="off" spellcheck="false">\n'
        + '      <kbd aria-hidden="true">/</kbd>\n'
        + "    </label>\n"
        + f'    <div class="seg" id="l-topics" role="group" aria-label="Filter by topic">{"".join(topic_btns)}</div>\n'
        + f'    <span class="ctrl-count" id="l-count" aria-live="polite">{len(posts)} explainer{"" if len(posts) == 1 else "s"}</span>\n'
        + "  </div>\n"
        + "</section>\n"
        + '<main class="wrap main-index" id="main" tabindex="-1">\n'
        + f'  <ol class="post-list" id="l-list">\n{list_body}\n  </ol>\n'
        + "</main>\n"
        + _footer(stamp=stamp, public=public)
        + '<script src="/index.js"></script>\n'
        + "</body>\n</html>\n"
    )


def render_post_html(post: dict, *, public: bool) -> str:
    esc = html.escape
    date_str = (post["published_at"] or post["updated_at"] or "")[:10]
    draft_banner = (
        '<div class="draft-banner">Local preview draft — not included in public builds until published.</div>'
        if post["status"] == "draft" else ""
    )
    sources_html = ""
    if post["sources"]:
        links = " · ".join(
            f'<a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["label"])} ↗</a>'
            for s in post["sources"]
        )
        sources_html = f'<div class="sources-bar"><span class="label">References</span> {links}</div>'
    tags_html = "".join(f'<span class="tag">{esc(t)}</span>' for t in post["tags"])
    demo_script = f'<script src="/{esc(post["slug"])}/demo.js" defer></script>\n' if post["has_demo"] else ""
    stamp = f"Updated {date_str}" if date_str else ("Public build" if public else "Draft preview")

    head = _head_shell(
        title=f"{post['title']} — AlpLab Learn",
        description=post["subtitle"] or post["title"],
        canonical=post["permalink"],
        css_href="/style.css",
        public=public,
    )
    return (
        head
        + "<body>\n"
        + '<a class="skip-link" href="#article">Skip to article</a>\n'
        + _topbar(sub="LEARN", stamp=stamp, is_index=False)
        + '<main class="wrap article-wrap" id="article" tabindex="-1">\n'
        + '  <nav class="crumb" aria-label="Breadcrumb"><a href="/">← All visual explainers</a></nav>\n'
        + f"  {draft_banner}\n"
        + '  <article class="article">\n'
        + '    <header class="article-head">\n'
        + '      <div class="post-meta">\n'
        + f'        <span class="post-topic">{esc(post["topic"])}</span>\n'
        + (f'        <span>{esc(date_str)}</span>\n' if date_str else "")
        + f'        <span>{post["read_minutes"]} min read</span>\n'
        + ('        <span class="badge b-draft">Draft</span>\n' if post["status"] == "draft" else "")
        + "      </div>\n"
        + f'      <h1 class="article-title">{esc(post["title"])}</h1>\n'
        + (f'      <p class="article-sub">{esc(post["subtitle"])}</p>\n' if post["subtitle"] else "")
        + (f'      <div class="tag-row">{tags_html}</div>\n' if tags_html else "")
        + f"      {sources_html}\n"
        + "    </header>\n"
        + '    <div class="prose">\n'
        + post["body_html"].rstrip()
        + "\n    </div>\n"
        + "  </article>\n"
        + "</main>\n"
        + _footer(stamp=stamp, public=public)
        + demo_script
        + "</body>\n</html>\n"
    )


def build_posts_json(posts: list[dict], updated_iso: str) -> dict:
    return {
        "name": "AlpLab Learn",
        "url": f"{SITE_URL}/",
        "feed": f"{SITE_URL}/feed.xml",
        "updated_at": updated_iso,
        "count": len(posts),
        "posts": [
            {
                "slug": p["slug"],
                "title": p["title"],
                "subtitle": p["subtitle"],
                "topic": p["topic"],
                "tags": p["tags"],
                "status": p["status"],
                "published_at": p["published_at"],
                "updated_at": p["updated_at"],
                "read_minutes": p["read_minutes"],
                "interactive": p["has_demo"],
                "permalink": p["permalink"],
                "sources": p["sources"],
            }
            for p in posts
        ],
    }


def build_atom_feed(posts: list[dict], updated_iso: str) -> str:
    xe = lambda v: xml_escape(_xml_clean(v))
    updated = updated_iso or "1970-01-01T00:00:00Z"
    entries = []
    for p in posts[:50]:
        ts = p["sort_iso"] or updated
        entries.append(
            "  <entry>\n"
            f"    <id>{xe(p['permalink'])}</id>\n"
            f"    <title>{xe(p['title'])}</title>\n"
            f"    <link href=\"{xml_escape(_xml_clean(p['permalink']), {'\"': '&quot;'})}\"/>\n"
            f"    <updated>{xe(ts)}</updated>\n"
            f"    <category term=\"{xml_escape(_xml_clean(p['topic']), {'\"': '&quot;'})}\"/>\n"
            f"    <summary type=\"text\">{xe(p['subtitle'] or p['title'])}</summary>\n"
            "  </entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">\n'
        f"  <id>{SITE_URL}/</id>\n"
        "  <title>AlpLab Learn</title>\n"
        "  <subtitle>Visual mental models and interactive explainers in AI engineering.</subtitle>\n"
        "  <author><name>AlpLab</name></author>\n"
        f'  <link href="{SITE_URL}/feed.xml" rel="self" type="application/atom+xml"/>\n'
        f'  <link href="{SITE_URL}/"/>\n'
        f"  <updated>{xe(updated)}</updated>\n"
        + ("\n".join(entries) + "\n" if entries else "")
        + "</feed>\n"
    )


def build_llms_txt(posts: list[dict], updated_iso: str) -> str:
    lines = [
        "# AlpLab Learn",
        "",
        "> Visual mental models and interactive explainers for AI systems and engineering.",
        "",
        f"Updated: {updated_iso or 'unreleased'} | Published explainers: {len(posts)}",
        "",
        "## Feeds",
        "",
        f"- [JSON Index]({SITE_URL}/posts.json)",
        f"- [Atom 1.0 Feed]({SITE_URL}/feed.xml)",
        f"- [XML Sitemap]({SITE_URL}/sitemap.xml)",
        "- [AlpLab Radar](https://radar.alplab.co/)",
        "",
        "## Explainers",
        "",
    ]
    if not posts:
        lines.append("- (none published yet)")
    for p in posts:
        sub = f": {p['subtitle']}" if p["subtitle"] else ""
        lines.append(f"- [{p['title']}]({p['permalink']}) — {p['topic']}{sub}")
    lines.append("")
    return "\n".join(lines)


def build_sitemap_xml(posts: list[dict], updated_iso: str) -> str:
    root_lastmod = updated_iso or "1970-01-01T00:00:00Z"
    entries = [
        (f"{SITE_URL}/", root_lastmod),
        (f"{SITE_URL}/posts.json", root_lastmod),
        (f"{SITE_URL}/feed.xml", root_lastmod),
        (f"{SITE_URL}/llms.txt", root_lastmod),
        *((p["permalink"], p["sort_iso"] or root_lastmod) for p in posts),
    ]
    rows = "\n".join(
        f"  <url>\n    <loc>{xml_escape(_xml_clean(u))}</loc>\n    <lastmod>{xml_escape(ts)}</lastmod>\n  </url>"
        for u, ts in entries
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{rows}\n"
        "</urlset>\n"
    )


def build(out_dir: str | None = None, *, public: bool = False, posts_dir: str = POSTS_DIR) -> dict:
    """Build either site_local/ (with drafts) or site_public/ (published only)."""
    target = out_dir or (SITE_PUBLIC if public else SITE_LOCAL)
    posts = load_posts(posts_dir, include_drafts=not public)
    dates = [p["sort_iso"] for p in posts if p.get("sort_iso")]
    updated_iso = max(dates) if dates else ""

    os.makedirs(target, exist_ok=True)
    for asset in ("style.css", "index.js"):
        with open(os.path.join(WEB_DIR, asset), "rb") as src:
            _write_if_changed(os.path.join(target, asset), src.read())

    _write_if_changed(
        os.path.join(target, "index.html"),
        render_index_html(posts, public=public, updated_iso=updated_iso).encode("utf-8"),
    )

    keep_names = {"index.html", "style.css", "index.js"}
    for p in posts:
        pdir = os.path.join(target, p["slug"])
        os.makedirs(pdir, exist_ok=True)
        _write_if_changed(
            os.path.join(pdir, "index.html"),
            render_post_html(p, public=public).encode("utf-8"),
        )
        post_keep = {"index.html"}
        if p["has_demo"]:
            with open(p["demo_path"], "rb") as src:
                _write_if_changed(os.path.join(pdir, "demo.js"), src.read())
            post_keep.add("demo.js")
        for sub in os.listdir(pdir):
            if sub not in post_keep:
                sub_full = os.path.join(pdir, sub)
                if os.path.isdir(sub_full):
                    shutil.rmtree(sub_full, ignore_errors=True)
                else:
                    try:
                        os.remove(sub_full)
                    except OSError:
                        pass
        keep_names.add(p["slug"])

    if public:
        _write_if_changed(os.path.join(target, "_headers"), PUBLIC_HEADERS.encode("utf-8"))
        posts_json = build_posts_json(posts, updated_iso)
        _write_if_changed(
            os.path.join(target, "posts.json"),
            (json.dumps(posts_json, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"),
        )
        _write_if_changed(os.path.join(target, "feed.xml"), build_atom_feed(posts, updated_iso).encode("utf-8"))
        _write_if_changed(os.path.join(target, "llms.txt"), build_llms_txt(posts, updated_iso).encode("utf-8"))
        _write_if_changed(
            os.path.join(target, "robots.txt"),
            f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n".encode("utf-8"),
        )
        _write_if_changed(os.path.join(target, "sitemap.xml"), build_sitemap_xml(posts, updated_iso).encode("utf-8"))
        keep_names.update({"_headers", "posts.json", "feed.xml", "llms.txt", "robots.txt", "sitemap.xml"})

    for name in os.listdir(target):
        if name not in keep_names:
            full = os.path.join(target, name)
            if os.path.isdir(full):
                shutil.rmtree(full, ignore_errors=True)
            else:
                try:
                    os.remove(full)
                except OSError:
                    pass

    return {"target": target, "public": public, "count": len(posts), "updated_at": updated_iso}


def verify_public_build(public_dir: str = SITE_PUBLIC) -> list[str]:
    """Fail-closed sanity checks on site_public/ before running cf deploy."""
    issues: list[str] = []
    required = {"index.html", "style.css", "index.js", "_headers", "posts.json", "feed.xml", "llms.txt", "robots.txt", "sitemap.xml"}
    for name in sorted(required):
        p = os.path.join(public_dir, name)
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            issues.append(f"missing or empty public file: {name}")

    hdr_path = os.path.join(public_dir, "_headers")
    if os.path.isfile(hdr_path):
        with open(hdr_path, encoding="utf-8") as f:
            hdrs = f.read()
        if "Content-Security-Policy:" not in hdrs or "X-Content-Type-Options: nosniff" not in hdrs:
            issues.append("_headers missing required CSP or nosniff directive")

    host_paths = [hp for hp in dict.fromkeys((os.path.expanduser("~"), ROOT)) if hp and len(hp) > 4]
    published_slugs: set[str] = set()
    interactive_slugs: set[str] = set()

    pj = os.path.join(public_dir, "posts.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as f:
                raw = f.read()
            if any(hp in raw for hp in host_paths):
                issues.append("posts.json leaked local host path")
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get("posts"), list):
                issues.append("posts.json must be a JSON object with a posts list")
            else:
                for item in payload["posts"]:
                    if not isinstance(item, dict):
                        issues.append("posts.json contains non-object post entry")
                        break
                    slug = str(item.get("slug") or "")
                    if item.get("status") != "published":
                        issues.append(f"draft post leaked into posts.json: {slug}")
                        break
                    if not SLUG_RX.fullmatch(slug):
                        issues.append(f"invalid slug in posts.json: {slug!r}")
                        break
                    published_slugs.add(slug)
                    if item.get("interactive"):
                        interactive_slugs.add(slug)
                if payload.get("count") != len(published_slugs):
                    issues.append("posts.json count does not match published posts length")
        except (OSError, ValueError) as exc:
            issues.append(f"posts.json invalid: {exc}")

    for entry in os.listdir(public_dir):
        full = os.path.join(public_dir, entry)
        if os.path.isdir(full):
            if entry not in published_slugs:
                issues.append(f"unexpected directory in public build: {entry}")
        elif entry not in required:
            issues.append(f"unexpected file in public build: {entry}")

    for slug in sorted(published_slugs):
        pdir = os.path.join(public_dir, slug)
        if not os.path.isfile(os.path.join(pdir, "index.html")):
            issues.append(f"missing index.html for published post: {slug}")
            continue
        expected_sub = {"index.html"} | ({"demo.js"} if slug in interactive_slugs else set())
        if slug in interactive_slugs and not os.path.isfile(os.path.join(pdir, "demo.js")):
            issues.append(f"missing demo.js for interactive post: {slug}")
        for sub in os.listdir(pdir):
            if sub not in expected_sub or os.path.isdir(os.path.join(pdir, sub)):
                issues.append(f"unexpected entry in public post folder {slug}: {sub}")

    expected_post_urls = {f"{SITE_URL}/{slug}/" for slug in published_slugs}
    allowed_site_urls = {
        f"{SITE_URL}/", f"{SITE_URL}/posts.json", f"{SITE_URL}/feed.xml",
        f"{SITE_URL}/llms.txt", f"{SITE_URL}/sitemap.xml",
        *expected_post_urls,
    }
    for xml_name, expected_root in (("feed.xml", "feed"), ("sitemap.xml", "urlset")):
        xp = os.path.join(public_dir, xml_name)
        if os.path.isfile(xp):
            try:
                tree = ET.parse(xp)
                root = tree.getroot()
                tag = root.tag
                if tag != expected_root and not tag.endswith("}" + expected_root):
                    issues.append(f"{xml_name} unexpected root tag: {tag}")
                for elem in root.iter():
                    local = elem.tag.rsplit("}", 1)[-1]
                    if local in ("id", "loc"):
                        txt = (elem.text or "").strip()
                        if txt and txt not in allowed_site_urls:
                            issues.append(f"{xml_name} contains unexpected <{local}> URL: {txt}")
                    elif local == "link":
                        href = (elem.attrib.get("href") or "").strip()
                        if href and href not in allowed_site_urls:
                            issues.append(f"{xml_name} contains unexpected link href: {href}")
            except (OSError, ET.ParseError) as exc:
                issues.append(f"{xml_name} invalid XML: {exc}")

    llms_path = os.path.join(public_dir, "llms.txt")
    if os.path.isfile(llms_path):
        with open(llms_path, encoding="utf-8") as f:
            llms_txt = f.read()
        for url in _SITE_URL_RX.findall(llms_txt):
            if url.startswith(SITE_URL) and url not in allowed_site_urls:
                issues.append(f"llms.txt references unpublished URL: {url}")

    for text_name in ("feed.xml", "sitemap.xml", "llms.txt"):
        tp = os.path.join(public_dir, text_name)
        if os.path.isfile(tp):
            with open(tp, encoding="utf-8") as f:
                txt = f.read()
            if any(hp in txt for hp in host_paths):
                issues.append(f"{text_name} leaked local host path")

    for dp, _, files in os.walk(public_dir):
        for fn in files:
            fp = os.path.join(dp, fn)
            rel = os.path.relpath(fp, public_dir)
            if fn.endswith(".js"):
                with open(fp, encoding="utf-8") as f:
                    if any(hp in f.read() for hp in host_paths):
                        issues.append(f"{rel} leaked local host path")
            elif fn.endswith(".html"):
                with open(fp, encoding="utf-8") as f:
                    txt = f.read()
                if any(hp in txt for hp in host_paths):
                    issues.append(f"{rel} leaked local host path")
                if 'class="draft-banner"' in txt or 'class="badge b-draft"' in txt:
                    issues.append(f"{rel} contains draft marker")
                issues.extend(inspect_html_csp(txt, rel, full_document=True))
    return issues
