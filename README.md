# ÍSAT 2025 search tools

A prototype search engine for the ÍSAT 2025 activity classification. Use it as a standalone page or embed it in another website through an iframe.

The supplied data contains **662 Icelandic subclasses**, based on **651 NACE Rev. 2.1 classes**. Search results use Icelandic titles and codes such as `55.10.0`. English NACE titles and explanatory notes are available alongside the Icelandic material.

The project supports two deployment modes:

| | Python application | Static website |
|---|---|---|
| Search runs in | Python backend | Browser JavaScript |
| Classification data | SQLite, loaded into memory | Generated JSON, downloaded once |
| Chat | AI-assisted, with a keyword fallback | Disabled |
| Hosting | A Python web server | GitHub Pages or another static host |

Both versions provide keyword search, classification details, code references, clipboard copying and iframe integration. The Python application additionally provides an HTTP API and chat through Cloudflare Workers AI. Without AI credentials, its chat uses a simpler keyword fallback.

This is a prototype for testing. Its suggestions can be wrong and do not constitute an official classification decision. The frontend displays a prototype notice once per session when storage is available, otherwise on every load.

## Run the Python application locally

Create and activate a Python environment using virtualenv, Conda or your preferred tool. Python 3.12 is used for deployment. The commands below assume your environment is active and Python is available as `python`.

Run these commands from the project root after cloning or extracting the repository. The required CSV, TSV and cached JSON data files are included in this version; the SQLite database is generated locally.

### Windows PowerShell

```powershell
$env:PYTHONUTF8 = "1"
python -m pip install -r requirements.txt
python tools/import_nace.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

UTF-8 mode is set because several data files are read without an explicit encoding.

### Linux or WSL

```bash
export PYTHONUTF8=1
python -m pip install -r requirements.txt
python tools/import_nace.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). API documentation is at [http://127.0.0.1:8000/api/docs](http://127.0.0.1:8000/api/docs). Stop the server with Ctrl+C.

The importer uses the included JSON caches unless they are missing or `--refresh` is supplied. Rebuilding from the supplied files does not need an EU data download. Package installation and AI chat require their respective external services.

## Build the static website

Use an active Python environment with the project's requirements installed. Run these commands from the project root:

```bash
python -m pip install -r requirements.txt
python -X utf8 tools/build_static.py
```

The builder:

1. Rebuilds `data/isat.db` using the existing importer.
2. Exports the prepared search index and classification details to JSON.
3. Copies the frontend and styles.
4. Generates the default page, and one page for each custom theme, in `dist/`.

The build uses Python and the existing application modules. No Cloudflare credentials are needed. The generated website runs entirely through static files.

| Generated path | Purpose |
|---|---|
| `dist/index.html` | Default page |
| `dist/<name>/index.html` | Page for a custom theme, if any |
| `dist/themes/<name>/` | Files of a custom theme, if any |
| `dist/static/search-data.json` | Search index and details for every classification level |
| `dist/static/` | JavaScript, styles and the code licence |

The first search downloads the JSON. Subsequent searches and detail views reuse it in memory. Search follows the same matching and scoring rules as the Python implementation. Chat is disabled, including chat-status and captcha requests.

Preview the generated website through a local HTTP server:

```bash
python -m http.server 8001 --bind 127.0.0.1 --directory dist
```

Open [http://127.0.0.1:8001/](http://127.0.0.1:8001/). A custom theme is at `/<name>/`.

Stop the preview server with Ctrl+C. Serve the files through HTTP rather than opening `index.html` directly.

Rebuild after changing the data or frontend. `dist/` is generated output and is excluded by `.gitignore`. GitHub Actions builds it automatically for deployment.

## Pages and API

| Page | Python application | Static website |
|---|---|---|
| Default | `/` | `./` |
| Custom theme, if added | `/<name>/` | `<name>/` |

Static paths are relative to the website's base URL, including the repository path when hosted as a GitHub Pages project site.

The pages share `static/app.js` and accept the embedding options below. Adding `?q=hótel` opens a page with that search filled in. Clicking a result opens its hierarchy, English title, notes, code references and copy/select control.

In static mode, `static/static-search.js` supplies search results and details from the exported JSON. In Python mode, the frontend calls the API.

### Custom themes

The repository ships only the default design, which uses system fonts. To add another, create `themes/<name>/style.css`. It loads after the shared stylesheets and can override their CSS variables and selectors. A theme folder can also hold its own fonts and images, and an optional `index.html` that replaces the page template.

The Python application discovers theme folders automatically; the static website must be rebuilt. `.gitignore` excludes theme folders, so a theme is only included in the GitHub Actions build if you commit it with `git add -f themes/<name>` or change that rule. Everything in a theme folder is published. See [themes/README.md](themes/README.md) for naming rules and responsibility for fonts and images.

### API (Python application only)

The following endpoints are provided by FastAPI. They are not part of the static website.

| Method and path | Purpose |
|---|---|
| `GET /api/search?q=hotel&limit=20` | Return `{query, total, results}`; query length ≤200, limit 1–100 |
| `GET /api/class/55.10.0` | Detail for an entry at any level, including `level`, `path`, `description`, `includes`, `excludes`, `notes_lang`, `rules` and `nace2`; unknown codes return 404 |
| `GET /api/chat/status` | Return `{available, captcha_site_key}` |
| `POST /api/chat/start` | Check captcha and startup limits; return `{session}` |
| `POST /api/chat` | Process one message with its submitted history; return `{reply, suggestions, last}` |
| `GET /api/health` | Return `{ok: true}` |
| `GET /api/docs` | Interactive OpenAPI documentation |

Chat history stays in the page while the chat is closed and reopened, and is cleared on reload. Each chat message sends the conversation history to the server; the server session tracks counters rather than storing the conversation history.

### Chat request sequence

Start a session by posting JSON to `/api/chat/start`:

```json
{"captcha": ""}
```

Use an empty captcha value when Turnstile is disabled; otherwise supply a valid widget token. A successful response contains a session ID:

```json
{"session": "SESSION_ID"}
```

Then post to `/api/chat`, including the session ID on every request:

```json
{
  "session": "SESSION_ID",
  "messages": [
    {"role": "user", "content": "Ég rek hárgreiðslustofu."}
  ]
}
```

For subsequent turns, include previous user messages and assistant replies in `messages`, followed by the new user message. The API allows 1–40 history entries, each containing a `user` or `assistant` role and content of up to 2,000 characters.

Suggestions contain `{code, title, section, section_title}`. `last: true` means the session's message allowance is exhausted.

| Status | Meaning |
|---|---|
| `401` with `{"error":"session"}` | Session not found, for example after a restart; start a new session |
| `429` with `{"error":"limit"}` | Chat/message limit reached, or captcha verification failed; details are logged |
| `422` | Request validation failed, including a missing session field or oversized history |

## Using the search

- **Notice.** Every page opens with a dialog, "Frumgerð: Þessi leitarvél er ekki tilbúin og einungis ætluð til prófunar.", that must be closed ("Ég skil" or Escape) before the page can be used. It is shown once per browser session (`sessionStorage`; where that is blocked, e.g. in some iframes, it shows every time). Embedded, it covers the iframe only. The code is `testNotice` in `static/app.js`, the styles are in `static/chat.css`.
- **Results** show the code, the Icelandic title and the section. When the match isn't in the title, a light line under it shows what matched (an Icelandic search word or note, or an English one marked `EN`), e.g. "↳ **vef**síðugerð" under 62.10.
- **Clicking a result** opens it with a short animation: where it sits in the tree, its English title, the matching NACE 2 code, what it includes and excludes (click a code to jump to it) and a button that copies or picks the code ("Afrita" / "Velja"; no button with `copy=0` and without `select=1`). Clicking outside it, or Escape, closes it.
- **Ask AI.** Under the results is a box: "Fannstu ekki rétta númerið? Lýstu starfseminni og fáðu aðstoð gervigreindar." Its "Spyrja gervigreind" button opens a chat over the page (on a white background), where the user describes the business. The chat either asks a follow-up question or suggests codes; clicking a code closes the chat and opens that code in the results. The conversation is kept when the chat is closed and opened again, until the page is reloaded. Replies come from `POST /api/chat`.
- **Chat size when embedded:** an iframe no taller than the screen is filled top to bottom. After a long search the iframe can be much taller than the window; then the chat is placed in the part of the iframe that is visible in the host page (measured with `IntersectionObserver`, which works across domains), at most about one screen high. A page in an iframe on another domain can't read the host window's height, so the screen's available height minus 160px stands in for it. Chat styles are in `static/chat.css`, shared by all pages; a custom theme can set `--accent`.

## Configure AI chat

Create `.env` in the project root, or set environment variables before starting the app. Existing environment variables take precedence over `.env`. `.env` is excluded by `.gitignore`.

```dotenv
CLOUDFLARE_ACCOUNT_ID=your-account-id
CLOUDFLARE_API_TOKEN=your-api-token
```

The following are the defaults in `ai.py`; they can be overridden. Availability and account access must be checked in the deployment environment.

| Variable | Default | Purpose |
|---|---|---|
| `TRANSLATE_MODEL` | `@cf/google/gemma-4-26b-a4b-it` | Translate the conversation into English |
| `DECISION_MODEL` | `@cf/cloudflare/clef-omni` | Rank classification options and assess whether more information is needed |
| `QUESTION_MODEL` | `@cf/deepseek-ai/deepseek-v4.1-flash-1017` | Write one follow-up question in Icelandic |
| `CHAT_DEBUG` | unset (off) | Development only: `1` prints each translated conversation and its classification scores to the server log. |

The code sends settings intended to reduce or disable reasoning for supported model families. The precise request options depend on the model name.

## How keyword search works

Search runs in memory over the 662 level-5 subclasses. It does not use embeddings or an AI model.

1. Lowercase the query and fold Icelandic characters and accents: `hotel` matches `Hótel`, and `thjonusta` matches `þjónusta`.
2. Also try a shortened form of each folded term of six or more characters, dropping its last two characters while retaining at least four.
3. For each query term, take its best weighted match across the fields below. Whole-word matches score more than prefixes, which score more than substrings; shortened forms receive lower weights.
4. Require every query term to match somewhere. For example, `hótel reykjavík` returns no results with the supplied data.
5. Add a small bonus for matching keyword prefixes, sum the term scores and sort by score, then by code. Return 20 results by default.

| Search field | Weight for the original term |
|---|---|
| Icelandic display title | ×4 |
| Icelandic search words | ×3 |
| English title, Icelandic and English descriptions and inclusion notes | ×1 |

The separately stored **exclusion lists and implementation rules are not searched**. Exclusions are available in the detail view and in the AI classification context. Some plain text from source notes is combined into descriptions during import.

A numeric query uses code-prefix matching instead of text scoring. `5510` and `55.10` both find `55.10.0`; `56` finds the subclasses under division 56, subject to the result limit. Non-title matches are explained beneath the result, with English phrases marked `EN`.

## How AI classification works

The AI chooses at the four-digit NACE class level. The application then expands those classes to Icelandic five-digit subclasses.

1. **Translate the submitted conversation.** The translator receives the history supplied by the frontend. Its English output is combined with the Icelandic original for the decision model. Translation failures handled as `AIError` use the original alone. Translation requests have a 12-second timeout per attempt.
2. **Walk down the hierarchy.** The decision model considers section → division → group → class. At intermediate levels, the nominal beam width is three; at class level it is eight. The best child of every surviving parent is also retained, so these are not hard limits. A node with one child is followed without a model question.
3. **Compare the finalists by title.** Class scores are blended with their path scores using `choice_score × path_score ** 0.3`, then normalised.
4. **Check the finalists using notes.** A separate request estimates whether the text is sufficient and ranks the finalists with English inclusion/exclusion notes and implementation rules. Notes are truncated when building this context. If the leading class differs from the title-based ranking, the notes-based ranking is blended with path scores and replaces it.
5. **Ask or suggest.** Ask one question when the leading score is below 40%, the gap between the top two scores is below 10 percentage points, or the sufficiency score is below 60%. The question writer receives up to five candidates, their Icelandic notes where available, English fallback notes and the conversation.
6. **Stop after three consecutive AI questions.** Show the best available suggestions. Once suggestions are returned, the consecutive-question count resets.

Scores are model outputs and ranking heuristics, not validated probabilities of a correct official code. An early discarded branch cannot be recovered later in the same classification turn.

### How many suggestions are shown?

`ai.py` explicitly selects only the top class when its score is at least 90%, sufficiency is at least 85%, and its top class matches the notes ranking, if one exists. Otherwise it selects the top class and up to two alternatives with scores of at least 2%.

Two implementation details matter:

- A single class can still be returned below the stricter thresholds if no alternative reaches 2%.
- Agreement is checked against the final ranking after any notes override. The original title-based ranking is retained for debug output, but is not used by this single-class check.

Selected classes are expanded to their Icelandic subclasses, deduplicated and capped at **six displayed codes in total**. For example, class `68.20` expands to `68.20.1`, `68.20.2` and `68.20.3`. If expansion exceeds the cap, later codes are omitted.

### Failures and keyword fallback

The HTTP helper retries server responses with status 500 or higher once, after one second. It does not retry HTTP 4xx responses or timeouts. There is no overall time limit for a complete chat turn.

When credentials are absent, or an AI request raises `AIError` outside the handled translation step, `/api/chat` uses `keyword_chat`. This searches words of at least four characters from the user's messages, combines their weighted search scores and reduces the influence of words matching many subclasses. A short initial description triggers a fixed request for more detail. This is a simpler fallback and does not implement the AI confidence or three-question rules. Unexpected errors outside `AIError` are not covered by the model fallback.

## Data and rebuilding

ÍSAT 2025 has five levels:

| Level | Example | Meaning |
|---|---|---|
| Section | `I` | Rekstur gististaða og veitingarekstur |
| Division | `55` | Rekstur gististaða |
| Group | `55.1` | Hótel |
| Class | `55.10` | Hótel; NACE class level |
| Subclass | `55.10.0` | Hótel; Icelandic code level |

The supplied build contains 22 sections, 87 divisions, 287 groups, 651 classes and 662 subclasses. The dictionary contains 4,348 ÍSAT 2008 index terms.

| File | Role |
|---|---|
| `data/isat2025_descriptions.csv` | Included Icelandic titles and notes; UTF-8, semicolon-separated, nine columns, no header |
| `data/nace21_raw.json` | Included cache of English NACE Rev. 2.1 titles, notes, rules and links to Rev. 2 |
| `data/nace2_nace21_corr_raw.json` | Included cache of the official Rev. 2 → Rev. 2.1 correspondence table |
| `data/isat2008_titles.tsv`, `data/isat2008_index.tsv` | Included extracted ÍSAT 2008 titles and index terms used as search vocabulary |
| `data/isat2008_index_map.tsv` | Reviewed defaults and term-specific mappings for the old index |
| `data/keywords_is.tsv` | Additional Icelandic search words |
| `data/dictionary.tsv` | Generated mapping for review; rewritten by the importer |
| `data/isat.db` | Generated SQLite database; excluded by `.gitignore` |

Run `python tools/import_nace.py` with the project's Python interpreter to rebuild. Add `--refresh` to download both EU JSON datasets again from the Publications Office SPARQL endpoint. This does not download or refresh the Icelandic CSV.

The CSV columns are: undotted code, displayed code, section, level, title, includes, also includes, excludes and order. The importer reads titles and notes from this file; the hierarchy and build order for sections through classes come from the NACE cache.

Icelandic class notes are copied from the corresponding `.0` subclass where present. The nine split classes have no Icelandic notes in the supplied data. Detail views fall back to English notes when an entry has no Icelandic description, inclusion or exclusion content. Subclasses inherit their parent class's English title, notes and rules.

Dictionary mapping methods are `direct`, `default`, `reviewed` and `none`. The official correspondence table is supplemented by the decisions in `isat2008_index_map.tsv`. The importer rejects unresolved splits, unknown mapped codes and unused term overrides. Edit source mappings and rebuild rather than editing `dictionary.tsv` directly. Terms pinned to an unchanged Icelandic subclass are attached only to it; other class-level terms can apply to several subclasses.

`tools/extract_isat2008.py` can regenerate the old titles and index from an ÍSAT 2008 PDF. The PDF is not included and is not needed for a normal build from the supplied files.


## Data status and licence

**The ÍSAT 2025 data in this repository is a draft.** Titles, notes and codes may change, and it should not be treated as the official published classification.

The MIT licence in [LICENSE](LICENSE) covers the code, not the ÍSAT data. For the licence that applies to the ÍSAT data, see [hagstofa.is](https://hagstofa.is) or contact Hagstofa Íslands (Statistics Iceland). This also applies to the ÍSAT data included in the built website and the release ZIP.

See [data/README.md](data/README.md) for the source of each file.


## Limits and captcha

Limits apply to both AI chat and its keyword fallback. They count session starts and accepted message requests, rather than model tokens or spending.

| Variable | Default | Meaning |
|---|---|---|
| `CHAT_PER_HOUR` | `10` | New sessions per IP over the last hour |
| `CHAT_PER_DAY` | `30` | New sessions per IP over the last 24 hours |
| `CHAT_MESSAGES` | `20` | Requests allowed per session |
| `CHAT_DAILY_TOTAL` | `2000` | New sessions across all IPs per server calendar day |

Counters and sessions are in process memory: restarting clears them, and multiple workers do not share them. Visitors sharing one public IP also share its startup limits. Sessions are eligible for cleanup three hours after creation, but expired entries are removed during status/start cleanup rather than on every message request.

| Setting | Default | Purpose |
|---|---|---|
| `CLIENT_IP_FROM` | `direct` | `direct`: request client address; `cloudflare`: `CF-Connecting-IP`; `forwarded`: selected `X-Forwarded-For` entry |
| `TRUSTED_PROXIES` | `1` | In `forwarded` mode, select the nth entry from the end |
| `CLIENT_IP_DEBUG` | unset | A nonempty value enables `/api/debug/ip` for deployment checks |
| `TURNSTILE_SITE_KEY` | unset | Public widget key; paired with the secret key to enable verification |
| `TURNSTILE_SECRET_KEY` | unset | Secret key for server-side Turnstile verification |

Only use header-based IP modes behind the corresponding trusted proxy setup.

To enable captcha, configure a Turnstile widget for the application's hostname and set both keys before restarting. Test successful and rejected verification in the actual deployment. The code alone does not establish that captcha is enabled or tested on a live service.

## Embedding

Both versions support iframe embedding, automatic height messages and code-selection messages. Use the appropriate page URL from [Pages and API](#pages-and-api).

For the Python application, `FRAME_ANCESTORS` controls which sites may embed the app; its default is `*`. Static hosting headers are controlled by the hosting service.

Chat is always disabled in the static website. The `ai=0` option below applies to the Python application; a URL parameter cannot enable chat in static mode.

The default page and themed pages support these query parameters:

| Parameter | Default | Effect |
|---|---|---|
| `title=0` | shown | Hide the page heading |
| `examples=0` | shown | Hide example searches |
| `note=0` | shown | Hide the static prototype note; the session notice still applies |
| `select=1` | off | Send a selected code to the parent page |
| `copy=0` | copying on | Disable clipboard copying; with selection off, remove the pick button |
| `ai=0` | shown after a search | Hide the chat entry point; the server endpoints remain available |
| `q=hotel` | empty | Run an initial search |

The iframe posts `{type: "isat-search:height", height}` for resizing and, with `select=1`, `{type: "isat-search:select", code}` when a result is selected. The parent can listen as follows; replace the example origin with your deployment's origin:

```html
<iframe id="isat"
        src="https://search.example.org/?select=1"
        title="ÍSAT 2025 leit"
        style="width:100%;height:420px;border:0"></iframe>
<script>
  const frame = document.getElementById("isat");
  const origin = new URL(frame.src).origin;
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow || event.origin !== origin) return;
    if (event.data?.type === "isat-search:height") {
      const height = event.data.height;
      if (Number.isFinite(height) && height > 0) frame.style.height = `${height}px`;
    }
    if (event.data?.type === "isat-search:select") {
      console.log("Valið:", event.data.code);
    }
  });
</script>
```

## External services and logs

- **Python keyword search:** queries are sent to the application server and evaluated there. This search path does not call an AI provider.
- **Static keyword search:** the browser downloads the classification JSON and evaluates searches locally. Search and detail views make no API or AI requests.
- **AI chat:** conversation text, its translation and candidate classification context are sent to Cloudflare Workers AI.
- **AI debug output (off by default):** conversation text is not printed to the server log unless `CHAT_DEBUG=1` is set. Use for develeopmnt only, never on a public service. When it is on, completed classifications print a terminal table containing all finalists, hierarchy scores, title-based scores, notes-based scores and final scores. Sufficiency, ranking overrides, the next action and clarification reasons are printed below it. The English translation is printed separately.
- **Server logs:** limit messages include the IP used for counting. Additional HTTP/access logging depends on the server and hosting configuration.
- **Python-only integrations:** enabling Turnstile loads its script from Cloudflare and performs external verification. The interactive `/api/docs` page uses the default Swagger UI CDN assets.
- **Data imports:** the importer uses the included EU JSON caches. Missing caches or an explicit `--refresh` require downloading EU data.

## Deployment

### Static website: GitHub Pages

The workflow in `.github/workflows/pages.yml` ("Build and publish static search") builds and publishes the static website:

1. Check out the repository and configure Python 3.12.
2. Install `requirements.txt`.
3. Run `python -X utf8 tools/build_static.py`.
4. Upload `dist/` as a downloadable workflow artifact named `static-search`.
5. On `main`, deploy the website to GitHub Pages, if Pages is enabled with GitHub Actions as its source. Otherwise this step is skipped.
6. On a `v*` tag, publish the website as a ZIP file in a GitHub release (see below).

The workflow runs on pushes to `main` and on `v*` tags, and can also be started manually.

One-time repository setup:

1. Open **Settings → Pages**.
2. Under **Build and deployment → Source**, select **GitHub Actions**.

Commit the application source, frontend, workflow, requirements and required files in `data/`. The build generates the database and static output. Keep `dist/` out of Git.

After pushing to `main`, open **Actions → Build and publish static search** to follow the build and deployment. When Pages is enabled, a successful run provides the deployed website URL.

To redeploy, push another change to `main`, or use **Actions → Build and publish static search → Run workflow**. No Cloudflare credentials are required for the static build.

See the [GitHub Pages workflow documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).

### Static website: release ZIP

Push a version tag to publish the built website as `static-search.zip` in a GitHub release:

```bash
git tag v0.2.0
git push origin v0.2.0
```

If the release already exists, its ZIP file is replaced. The contents of the ZIP file can be uploaded to any static host.

### Static website: other hosts

Build locally:

```bash
python -X utf8 tools/build_static.py
```

Publish the **contents of `dist/`** as the website root. The generated files use relative paths and support deployment beneath a repository or other URL subpath.

### Deploying the Python application

Deploy the FastAPI application when chat or the HTTP API is required.

Build commands:

```bash
python -m pip install -r requirements.txt
python -X utf8 tools/import_nace.py
```

Example startup command for a Linux shell, using the host's `PORT` value when provided:

```bash
python -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"
```

Set Cloudflare credentials and any optional Turnstile settings through the hosting service's environment configuration. Configure `CLIENT_IP_FROM` for the actual proxy arrangement described under **Limits and captcha**.

The Python application loads the database at startup. After changing classification data, rebuild the database and restart or redeploy the application.

## Validation and contributions

The supplied data should produce 651 classes, 662 subclasses and 4,348 dictionary entries.

After changing data or search behaviour:

- Rebuild the database and static website.
- Compare result ordering, totals and match explanations between the Python and static versions.
- Try Icelandic and English terms, accented and unaccented text, multiword queries and numeric code prefixes.
- Check the default page and any custom themes, expanded details, code-reference links, copying and iframe selection.
- Check static hosting both at a domain root and beneath a URL subpath.
- Confirm that static mode makes no API or AI requests.

Search preparation is exported from Python, but browser scoring is implemented separately in `static/static-search.js`. Keep that implementation consistent with the search functions in `app.py`.

For AI evaluation, with credentials configured, run:

```bash
python tools/chat_eval.py decide --show
python tools/chat_eval.py dialog --show
```

The evaluation calls external models and may incur charges. It includes 25 single-message cases and 12 simulated conversations; `--decision`, `--question` and `--out` override the models or save results.

The dialogue evaluator has its own answer-selection wrapper, so it does not fully exercise `ai.answer`, session limits, subclass expansion or the frontend. Historical results are not a current accuracy guarantee. The Pages workflow builds and deploys the static site; it does not run AI evaluation.

For shared development, use a feature branch and open a pull request against the agreed integration branch. Include the reason for the change and the relevant validation.

Keep `.env`, generated databases, `dist/` and local demo assets out of commits. Regenerate `data/dictionary.tsv` when changing its sources and review the generated changes.

Keyword search uses heuristic stemming. The Python application's additional limitations include missed candidate branches, uncalibrated AI confidence, a six-code suggestion cap, in-memory limits and incomplete end-to-end AI evaluation.
