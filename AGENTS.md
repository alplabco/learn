# learn — agent authoring guide

`learn.alplab.co` is AlpLab's visual technical learning blog. Zero npm, zero
React, zero database — stdlib Python only.

## Authoring Rules

1. **Public engineering voice:** Write in clear, neutral, universal
   engineering prose for a public audience. Never reference personal machines,
   local user paths, or individual setups.
2. **Draft-first workflow:** Always create new posts with `"status": "draft"`
   (`python3 -m learn.cli new ...`). Drafts appear in `site_local/` (`preview`)
   and are strictly excluded from `site_public/`, `posts.json`, `feed.xml`,
   `llms.txt`, and `sitemap.xml`.
3. **Visuals that earn their keep:**
   - Use bespoke inline `<svg>` diagrams (`<figure class="figure">`) for mental
     models, architectures, memory layouts, and data flows.
   - Add `demo.js` **only** when hands-on controls (a slider, step toggle, or
     parameter explorer) clarify a dynamic trade-off better than a static figure.
4. **Strict CSP (zero inline JS/CSS):**
   - Never put `style="..."` or `on*=` attributes in `body.html`, `index.html`, or
     `demo.js`.
   - Style SVG elements and interactive panels using the CSS classes in
     `learn/web/style.css` (plus SVG presentation attributes like `x`, `y`,
     `width`, `height`, `rx`, `class`, `d` — never `style=`).
   - Only use `http://` or `https://` URLs in `meta.json` `sources`.
5. **Verify before finishing:** Run `python3 scripts/ci.py`.
