"""CLI for AlpLab Learn: scaffold drafts, preview locally, publish, and deploy."""
from __future__ import annotations

import argparse
import functools
import html
import json
import os
import subprocess
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from . import build

LOCAL_CSP = (
    "default-src 'none'; script-src 'self'; "
    "style-src 'self' https://api.fontshare.com https://cdn.fontshare.com; "
    "font-src https://cdn.fontshare.com https://api.fontshare.com; "
    "img-src 'self' data:; "
    "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _post_meta_path(slug: str, posts_dir: str = build.POSTS_DIR) -> str:
    slug = slug.strip().lower()
    if not build.SLUG_RX.fullmatch(slug):
        sys.exit(f"invalid slug {slug!r} — use lowercase a-z, 0-9, and hyphens (3–80 chars)")
    return os.path.join(posts_dir, slug, "meta.json")


def cmd_new(args: argparse.Namespace) -> None:
    slug = args.slug.strip().lower()
    if not build.SLUG_RX.fullmatch(slug):
        sys.exit(f"invalid slug {slug!r} — use lowercase a-z, 0-9, and hyphens (3–80 chars)")
    pdir = os.path.join(args.posts_dir, slug)
    if os.path.exists(pdir):
        sys.exit(f"post already exists: {pdir}")
    sources = []
    for raw in args.source or ():
        if "|" in raw:
            lbl, url = raw.split("|", 1)
            sources.append({"label": lbl.strip(), "url": url.strip()})
        else:
            sources.append({"label": raw.strip(), "url": raw.strip()})
    now = build.utc_now()
    meta = {
        "slug": slug,
        "title": args.title.strip(),
        "subtitle": (args.subtitle or "").strip(),
        "topic": (args.topic or "ai-systems").strip().lower(),
        "tags": [t.strip().lower() for t in (args.tags or "").split(",") if t.strip()],
        "status": "draft",
        "published_at": "",
        "updated_at": now,
        "sources": sources,
    }
    starter_body = (
        f"<p>{html.escape(args.subtitle.strip()) or 'Core intuition and visual walkthrough.'}</p>\n\n"
        "<h2>The mental model</h2>\n"
        "<p>Break down what happens step by step.</p>\n\n"
        '<figure class="figure">\n'
        '  <svg viewBox="0 0 760 220" role="img" aria-label="Architecture overview diagram">\n'
        "    <defs>\n"
        '      <marker id="starter-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">\n'
        '        <path d="M0 1L10 5L0 9z" class="svg-bar-weights"/>\n'
        "      </marker>\n"
        "    </defs>\n"
        '    <rect x="24" y="44" width="200" height="110" class="svg-box"/>\n'
        '    <text x="124" y="96" text-anchor="middle" class="svg-title">Input</text>\n'
        '    <line x1="224" y1="99" x2="292" y2="99" class="svg-arrow" marker-end="url(#starter-arr)"/>\n'
        '    <rect x="296" y="44" width="200" height="110" class="svg-box-accent"/>\n'
        '    <text x="396" y="96" text-anchor="middle" class="svg-title">Mechanism</text>\n'
        '    <line x1="496" y1="99" x2="552" y2="99" class="svg-arrow" marker-end="url(#starter-arr)"/>\n'
        '    <rect x="556" y="44" width="180" height="110" class="svg-box"/>\n'
        '    <text x="646" y="96" text-anchor="middle" class="svg-title">Output</text>\n'
        "  </svg>\n"
        "  <figcaption>Replace with a bespoke diagram for this topic.</figcaption>\n"
        "</figure>\n"
    )
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(os.path.join(pdir, "body.html"), "w", encoding="utf-8") as f:
        f.write(starter_body)
    print(f"created draft post: {pdir}/")


def cmd_list(args: argparse.Namespace) -> None:
    posts = build.load_posts(args.posts_dir, include_drafts=True)
    if not posts:
        print("no posts yet")
        return
    for p in posts:
        dt_str = (p["published_at"] or p["updated_at"] or "")[:10]
        demo = " +demo" if p["has_demo"] else ""
        print(f"{p['status']:9s}  {dt_str:10s}  {p['topic']:12s}  {p['slug']}{demo}  — {p['title']}")


def cmd_build(args: argparse.Namespace) -> None:
    res = build.build(out_dir=args.out, public=bool(args.public), posts_dir=args.posts_dir)
    mode = "public" if res["public"] else "local (with drafts)"
    print(f"built {mode}: {res['target']} ({res['count']} post(s))")


def _set_status(slug: str, new_status: str, posts_dir: str) -> None:
    meta_path = _post_meta_path(slug, posts_dir)
    if not os.path.isfile(meta_path):
        sys.exit(f"post not found: {slug}")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    now = build.utc_now()
    meta["status"] = new_status
    meta["updated_at"] = now
    if new_status == "published" and not meta.get("published_at"):
        meta["published_at"] = now
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")
    build.build(public=False, posts_dir=posts_dir)
    pub = build.build(public=True, posts_dir=posts_dir)
    print(f"{slug}: status={new_status} (public count: {pub['count']})")


class PreviewHandler(SimpleHTTPRequestHandler):
    def list_directory(self, path):
        self.send_error(403, "directory listing forbidden")
        return None

    def _is_hidden_path(self) -> bool:
        from urllib.parse import unquote
        req_path = unquote(self.path.split("?", 1)[0])
        return any(seg.startswith(".") for seg in req_path.split("/") if seg)

    def do_HEAD(self):
        if self._is_hidden_path():
            self.send_error(404, "not found")
            return
        super().do_HEAD()

    def do_GET(self):
        if self._is_hidden_path():
            self.send_error(404, "not found")
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Security-Policy", LOCAL_CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()


def cmd_preview(args: argparse.Namespace) -> None:
    res = build.build(public=False, posts_dir=args.posts_dir)
    handler = functools.partial(PreviewHandler, directory=res["target"])
    srv = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host}:{srv.server_address[1]}/"
    print(f"previewing {res['count']} post(s) (drafts included) at {url}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.shutdown()
        srv.server_close()


def cmd_deploy(args: argparse.Namespace) -> None:
    res = build.build(public=True, posts_dir=args.posts_dir)
    issues = build.verify_public_build(res["target"])
    if issues:
        sys.exit("deploy blocked by verify_public_build:\n  - " + "\n  - ".join(issues))
    try:
        rc = subprocess.run(["cf", "deploy", res["target"]], cwd=build.ROOT, check=False).returncode
    except FileNotFoundError:
        sys.exit("cf CLI not found on PATH — install Cloudflare `cf` CLI before running deploy")
    if rc:
        sys.exit(rc)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="AlpLab Learn static explainer CLI.")
    ap.add_argument("--posts-dir", default=build.POSTS_DIR, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("new", help="Create a new draft explainer folder.")
    sp.add_argument("slug")
    sp.add_argument("--title", required=True)
    sp.add_argument("--subtitle", default="")
    sp.add_argument("--topic", default="ai-systems")
    sp.add_argument("--tags", default="")
    sp.add_argument("--source", action="append", default=[], help="Source as 'Label|URL' or URL.")
    sp.set_defaults(fn=cmd_new)

    sub.add_parser("list", help="List drafts and published posts.").set_defaults(fn=cmd_list)

    sp = sub.add_parser("build", help="Build site_local/ or site_public/.")
    sp.add_argument("--public", action="store_true")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=cmd_build)

    sp = sub.add_parser("preview", help="Build locally with drafts and serve HTTP.")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8787)
    sp.set_defaults(fn=cmd_preview)

    sp = sub.add_parser("publish", help="Mark a draft post published and rebuild both bundles.")
    sp.add_argument("slug")
    sp.set_defaults(fn=lambda a: _set_status(a.slug, "published", a.posts_dir))

    sp = sub.add_parser("unpublish", help="Revert a post back to draft and rebuild both bundles.")
    sp.add_argument("slug")
    sp.set_defaults(fn=lambda a: _set_status(a.slug, "draft", a.posts_dir))

    sp = sub.add_parser("deploy", help="Verify public build and deploy via `cf deploy`.")
    sp.set_defaults(fn=cmd_deploy)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
