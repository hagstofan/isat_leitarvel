# Custom themes

The default search page uses system fonts and includes no bundled webfonts.

## Add a theme

Create `themes/<name>/style.css`.

Folder names must start with a lowercase letter and contain only lowercase
letters, digits, hyphens or underscores. The names `api`, `static` and
`themes` are reserved.

For example, `themes/blue/style.css` creates the page `/blue/`.

The theme stylesheet loads after the shared stylesheets. Override the existing CSS variables or selectors to change the design.

Fonts and images belong inside the theme folder. URLs in the stylesheet are relative to that stylesheet.

The entire theme folder is published, including any licence files.
The person supplying and publishing the theme is responsible for its fonts, images, permissions and required notices. The application's MIT licence does not relicense theme assets.

The Python application discovers theme folders automatically. Static hosting requires rebuilding the site, which GitHub Actions does on push.

Removing a theme folder and rebuilding removes that version from the static output.