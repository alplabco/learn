#!/usr/bin/env python3
"""Fast CI checks & tests for alplabco/learn (stdlib only)."""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from learn import build as learn_build  # noqa: E402

PY_DIRS = ("learn", "tests", "scripts")
_JS_STYLE_ATTR_RX = re.compile(
    r"""(?:\bstyle\s*=|setAttribute\s*\(\s*['"]style['"]|\.style\.cssText\s*=)""",
    re.IGNORECASE,
)


def _iter_py(root: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for rel in PY_DIRS:
        base = root / rel
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" not in p.parts:
                files.append(p)
    return files


def compile_python(root: pathlib.Path) -> tuple[int, list[str]]:
    files = _iter_py(root)
    errs: list[str] = []
    for p in files:
        try:
            compile(p.read_text(encoding="utf-8"), str(p.relative_to(root)), "exec")
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            errs.append(f"{p.relative_to(root)}: {exc}")
    return len(files), errs


def check_web_csp(root: pathlib.Path) -> list[str]:
    issues: list[str] = []
    for path in sorted((root / "posts").glob("*/body.html")):
        rel = str(path.relative_to(root))
        issues.extend(learn_build.inspect_html_csp(path.read_text(encoding="utf-8"), rel, full_document=False))
    for path in [*sorted((root / "learn/web").glob("*.js")), *sorted((root / "posts").glob("*/demo.js"))]:
        rel = str(path.relative_to(root))
        for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _JS_STYLE_ATTR_RX.search(line):
                issues.append(f"{rel}:{idx}: inline style= attribute breaks CSP")
    return issues


def check_js_syntax(root: pathlib.Path) -> str | None:
    js_files = [
        *sorted((root / "learn/web").glob("*.js")),
        *sorted((root / "posts").glob("*/demo.js")),
    ]
    for path in js_files:
        try:
            res = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=15, check=False)
        except FileNotFoundError:
            return "node binary not found (pass --no-node to skip)"
        except subprocess.TimeoutExpired:
            return f"node --check timed out on {path.name}"
        if res.returncode != 0:
            return f"node --check failed on {path.relative_to(root)}: {(res.stderr or res.stdout).strip()}"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CI runner for AlpLab Learn.")
    ap.add_argument("--no-node", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.monotonic()

    py_n, py_errs = compile_python(ROOT)
    if py_errs:
        for e in py_errs:
            print(f"[ci] FAIL py: {e}", file=sys.stderr)
        return 1

    csp_errs = check_web_csp(ROOT)
    if csp_errs:
        for e in csp_errs:
            print(f"[ci] FAIL csp: {e}", file=sys.stderr)
        return 1

    if not args.no_node:
        js_err = check_js_syntax(ROOT)
        if js_err:
            print(f"[ci] FAIL js: {js_err}", file=sys.stderr)
            return 1

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    res = subprocess.run(
        [sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        print(res.stdout, file=sys.stderr)
        print(res.stderr, file=sys.stderr)
        return 1

    ran = next((l for l in res.stderr.splitlines() if l.startswith("Ran ")), "tests passed")
    print(f"[ci] PASS: {py_n} py compiled, CSP ok, JS {'skip' if args.no_node else 'ok'}, {ran} ({time.monotonic() - t0:.2f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
