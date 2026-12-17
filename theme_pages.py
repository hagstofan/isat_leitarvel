"""One page template, optionally styled by a user-supplied theme folder."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
THEMES = ROOT / "themes"
THEMES.mkdir(exist_ok=True)


def theme_names():
    return sorted(
        path.name
        for path in THEMES.iterdir()
        if path.is_dir()
        and re.fullmatch(r"[a-z][a-z0-9_-]*", path.name)
        and path.name not in {"api", "static", "themes"}
        and (path / "style.css").is_file()
    )


def render_page(theme=None, *, static=False):
    if theme is not None and theme not in theme_names():
        raise ValueError("Unknown theme")

    template = ROOT / "static" / "index.html"
    if theme:
        custom_template = THEMES / theme / "index.html"
        if custom_template.is_file():
            template = custom_template

    html = template.read_text(encoding="utf-8")
    base = "../" if theme else "./"
    html = html.replace("<head>", f'<head>\n  <base href="{base}">', 1)

    stylesheet = (
        f'<link rel="stylesheet" href="themes/{theme}/style.css">'
        if theme else ""
    )
    if "<!-- THEME -->" in html:
        html = html.replace("<!-- THEME -->", stylesheet)
    else:
        html = html.replace("</head>", f"  {stylesheet}\n</head>", 1)

    if static:
        marker = '<script src="static/app.js"></script>'
        if marker not in html:
            raise RuntimeError("Missing app.js script tag in template")
        html = html.replace(
            marker,
            '<script src="static/static-search.js"></script>\n  ' + marker,
        )

    return html