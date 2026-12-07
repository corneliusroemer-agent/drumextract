"""Assemble the static GitHub Pages site: site/ + shared player code -> docs/.

    .venv/bin/python tools/build_site.py          # then: cd docs && python -m http.server 8766 --bind 127.0.0.1

docs/ is generated: edit site/ (and drumextract/static/player.js, app.css, which the app shares) instead.
"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE, DOCS, APP = ROOT / "site", ROOT / "docs", ROOT / "drumextract/static"
SHARED = ["player.js", "app.css"]   # one copy of the player for both front ends


def main():
    DOCS.mkdir(exist_ok=True)
    for p in DOCS.iterdir():   # empty in place: a server running inside docs/ keeps working
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    shutil.copytree(SITE, DOCS, ignore=shutil.ignore_patterns("*.tmp", "__pycache__"), dirs_exist_ok=True)
    for name in SHARED:
        shutil.copy2(APP / name, DOCS / name)
    (DOCS / ".nojekyll").write_text("")   # serve files as-is (no Jekyll processing)
    total = sum(p.stat().st_size for p in DOCS.rglob("*") if p.is_file())
    big = [(p.relative_to(DOCS), p.stat().st_size) for p in DOCS.rglob("*") if p.is_file() and p.stat().st_size > 50e6]
    print(f"docs/: {sum(1 for _ in DOCS.rglob('*'))} entries, {total / 1e6:.1f} MB")
    for p, s in big:
        print(f"  WARNING {p} is {s / 1e6:.0f} MB (GitHub warns at 50 MB, rejects > 100 MB)")


if __name__ == "__main__":
    main()
