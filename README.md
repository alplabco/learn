# AlpLab Learn (`learn.alplab.co`)

Visual technical explainers for AI engineering and systems concepts. Every post
lives as a simple, self-contained folder with bespoke diagrams and optional
focused interactivity — compiled with stdlib Python and zero external runtime
dependencies.

## Post Format

```text
posts/<slug>/
  meta.json   # title, subtitle, topic, tags, status ("draft" | "published"), sources
  body.html   # clean semantic prose + bespoke inline <svg> figures (no inline style=)
  demo.js     # optional vanilla JS interactive explainer
```

## Commands

```sh
python3 -m learn.cli new my-topic --title "Topic Title" --topic ai-systems
python3 -m learn.cli list
python3 -m learn.cli build            # builds site_local/ (includes drafts)
python3 -m learn.cli build --public   # builds site_public/ (published only + feeds)
python3 -m learn.cli preview          # serves site_local/ on http://127.0.0.1:8787
python3 -m learn.cli publish <slug>   # switches status to published & rebuilds
python3 -m learn.cli unpublish <slug> # switches status back to draft & rebuilds
python3 -m learn.cli deploy           # verify_public_build() + cf deploy ./site_public
python3 scripts/ci.py                 # compile, strict CSP check, JS syntax, tests
```
