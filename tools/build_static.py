"""Build the default page and discovered custom themes in dist/."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
import os
import stat

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"

def remove_readonly(func, path, exc):
    if not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    func(path)

def main():
    subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "tools" / "import_nace.py")],
        cwd=ROOT,
        check=True,
    )

    sys.path.insert(0, str(ROOT))
    import app
    from theme_pages import THEMES, render_page, theme_names

    # Recreate generated output so removed themes/assets disappear.
    if OUT.exists():
        shutil.rmtree(OUT, onexc=remove_readonly)

    assets = OUT / "static"
    assets.mkdir(parents=True)

    for name in ("app.js", "static-search.js", "style.css", "chat.css"):
        shutil.copy2(ROOT / "static" / name, assets / name)

    notice = ROOT / "static" / "NOTICE.txt"
    if notice.is_file():
        shutil.copy2(notice, assets / notice.name)

    if (ROOT / "LICENSE").is_file():
        shutil.copy2(ROOT / "LICENSE", assets / "LICENSE.txt")

    payload = {
        "index": app._INDEX,
        "details": {
            code: app.class_detail(code)
            for code in app.NODES
        },
    }

    (assets / "search-data.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    # Default page.
    (OUT / "index.html").write_text(
        render_page(static=True),
        encoding="utf-8",
    )

    # One page for each theme folder containing style.css.
    for name in theme_names():
        shutil.copytree(
            THEMES / name,
            OUT / "themes" / name,
        )

        page = OUT / name
        page.mkdir()

        (page / "index.html").write_text(
            render_page(name, static=True),
            encoding="utf-8",
        )

    (OUT / ".nojekyll").touch()

    print(f"Built static website: {OUT}")


if __name__ == "__main__":
    main()