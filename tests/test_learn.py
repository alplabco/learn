"""Tests for AlpLab Learn static builder, HTMLParser CSP gates, preview server, and CLI workflow."""
import functools
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from learn import build, cli


class LearnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="alplab-learn-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.posts_dir = os.path.join(self.tmp, "posts")
        self.local_dir = os.path.join(self.tmp, "site_local")
        self.public_dir = os.path.join(self.tmp, "site_public")
        os.makedirs(self.posts_dir, exist_ok=True)

    def test_draft_excluded_public_and_publish_unpublish_roundtrip(self):
        with mock.patch("sys.stdout"):
            cli.main([
                "--posts-dir", self.posts_dir,
                "new", "attention-basics",
                "--title", "How Attention Scales",
                "--subtitle", "Quadratic cost & FlashAttention <tiling>.",
                "--topic", "transformers",
                "--tags", "attention,flash",
                "--source", "Radar|https://radar.alplab.co/#1",
                "--source", "   |https://radar.alplab.co/#2",
                "--source", "Bad|javascript:alert(1)",
            ])

        drafts = build.load_posts(self.posts_dir, include_drafts=True)
        self.assertEqual([p["slug"] for p in drafts], ["attention-basics"])
        self.assertEqual(
            drafts[0]["sources"],
            [
                {"label": "Radar", "url": "https://radar.alplab.co/#1"},
                {"label": "https://radar.alplab.co/#2", "url": "https://radar.alplab.co/#2"},
            ],
        )
        self.assertIn("FlashAttention &lt;tiling&gt;.", drafts[0]["body_html"])
        self.assertEqual(build.load_posts(self.posts_dir, include_drafts=False), [])

        loc = build.build(out_dir=self.local_dir, public=False, posts_dir=self.posts_dir)
        self.assertEqual(loc["count"], 1)
        with open(os.path.join(self.local_dir, "attention-basics", "index.html"), encoding="utf-8") as f:
            self.assertIn("Local preview draft", f.read())

        pub = build.build(out_dir=self.public_dir, public=True, posts_dir=self.posts_dir)
        self.assertEqual(pub["count"], 0)
        self.assertEqual(build.verify_public_build(self.public_dir), [])
        self.assertFalse(os.path.exists(os.path.join(self.public_dir, "attention-basics")))
        with open(os.path.join(self.public_dir, "index.html"), encoding="utf-8") as f:
            pub_index = f.read()
            self.assertNotIn("learn.cli preview", pub_index)
        with open(os.path.join(self.public_dir, "feed.xml"), encoding="utf-8") as f:
            feed_empty = f.read()
            self.assertIn("<author><name>AlpLab</name></author>", feed_empty)
            self.assertNotIn("attention-basics", feed_empty)
        with open(os.path.join(self.public_dir, "llms.txt"), encoding="utf-8") as f:
            self.assertNotIn("attention-basics", f.read())

        with mock.patch.object(build, "SITE_LOCAL", self.local_dir), \
                mock.patch.object(build, "SITE_PUBLIC", self.public_dir), \
                mock.patch("sys.stdout"):
            cli.main(["--posts-dir", self.posts_dir, "publish", "attention-basics"])

        self.assertEqual(build.verify_public_build(self.public_dir), [])
        self.assertTrue(os.path.isfile(os.path.join(self.public_dir, "attention-basics", "index.html")))
        with open(os.path.join(self.public_dir, "posts.json"), encoding="utf-8") as f:
            pj = json.load(f)
        self.assertEqual(pj["count"], 1)
        self.assertEqual(pj["posts"][0]["status"], "published")
        with open(os.path.join(self.public_dir, "sitemap.xml"), encoding="utf-8") as f:
            self.assertIn("https://learn.alplab.co/attention-basics/", f.read())

        with mock.patch.object(build, "SITE_LOCAL", self.local_dir), \
                mock.patch.object(build, "SITE_PUBLIC", self.public_dir), \
                mock.patch("sys.stdout"):
            cli.main(["--posts-dir", self.posts_dir, "unpublish", "attention-basics"])
        self.assertFalse(os.path.exists(os.path.join(self.public_dir, "attention-basics")))

    def test_html_parser_csp_bypass_vectors_and_verify_public_build_gates(self):
        bypass_vectors = [
            '<div style="color:red">hi</div>',
            '<button onclick="alert(1)">x</button>',
            '<svg/onload=alert(1)>',
            '<div title="a>b" onclick=alert(1)>x</div>',
            '<style>body{background:red}</style>',
            '<a href="javascript:alert(1)">bad</a>',
            '<script>alert(1)</script>',
        ]
        for vec in bypass_vectors:
            with self.assertRaises(ValueError, msg=f"expected block for {vec!r}"):
                build.validate_fragment(vec, "bad-post")

        pub = build.build(out_dir=self.public_dir, public=True, posts_dir=self.posts_dir)
        self.assertEqual(pub["count"], 0)

        # Stray unpublished folder is caught even if posts.json looks empty
        stray = os.path.join(self.public_dir, "secret-draft")
        os.makedirs(stray, exist_ok=True)
        with open(os.path.join(stray, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><body>draft</body></html>")
        self.assertTrue(any("unexpected directory" in i for i in build.verify_public_build(self.public_dir)))
        shutil.rmtree(stray)

        # Inline script / host path / draft marker caught in HTML
        with open(os.path.join(self.public_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write('<html><body><div class="draft-banner">oops</div><script>alert(1)</script></body></html>')
        issues = build.verify_public_build(self.public_dir)
        self.assertTrue(any("draft marker" in i for i in issues))
        self.assertTrue(any("local same-origin src" in i for i in issues))

        # Rebuild clean, then test draft entry inside posts.json
        build.build(out_dir=self.public_dir, public=True, posts_dir=self.posts_dir)
        with open(os.path.join(self.public_dir, "posts.json"), "w", encoding="utf-8") as f:
            json.dump({"posts": [{"slug": "oops", "status": "draft"}]}, f)
        self.assertTrue(any("draft post leaked" in i for i in build.verify_public_build(self.public_dir)))

    def test_load_posts_string_tags_and_bad_meta_guards(self):
        pdir = os.path.join(self.posts_dir, "meta-edge")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({
                "slug": "meta-edge",
                "title": "Meta Edge Cases",
                "tags": "kv, cache, kv",
                "read_minutes": "not-an-int",
                "status": "published",
                "published_at": "2026-12-01",
            }, f)
        with open(os.path.join(pdir, "body.html"), "w", encoding="utf-8") as f:
            f.write("<p>Clean body.</p>")
        loaded = build.load_posts(self.posts_dir, include_drafts=True)
        self.assertEqual(loaded[0]["tags"], ["kv", "cache"])
        self.assertEqual(loaded[0]["read_minutes"], 1)
        self.assertEqual(loaded[0]["sort_iso"], "2026-12-01T00:00:00Z")

    def test_sample_kv_cache_draft_and_preview_handler(self):
        loc = build.build(out_dir=self.local_dir, public=False)
        self.assertGreaterEqual(loc["count"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.local_dir, "how-kv-cache-and-quantization-work", "demo.js")))
        with open(os.path.join(self.local_dir, "how-kv-cache-and-quantization-work", "index.html"), encoding="utf-8") as f:
            html_txt = f.read()
        self.assertIn('src="/how-kv-cache-and-quantization-work/demo.js"', html_txt)
        self.assertIn("Memory Budget Estimator", html_txt)

        handler = functools.partial(cli.PreviewHandler, directory=self.local_dir)
        srv = cli.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/how-kv-cache-and-quantization-work/") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("default-src 'none'", resp.headers.get("Content-Security-Policy", ""))
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn(b"Memory Budget Estimator", resp.read())

            os.makedirs(os.path.join(self.local_dir, "emptydir"), exist_ok=True)
            for blocked_path, expected_code in (("/.hidden", 404), ("/%2ehidden", 404), ("/emptydir/", 403)):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{blocked_path}")
                try:
                    self.assertEqual(ctx.exception.code, expected_code)
                finally:
                    ctx.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
