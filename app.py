"""ÍSAT 2025 search: FastAPI app serving the embeddable frontend.

Data: ÍSAT 2025 (Icelandic titles and notes) with NACE Rev. 2.1 (English) in data/isat.db,
built by tools/import_nace.py. It is loaded into memory at startup and searched there.
"""

import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import ai
import classify
import limits
from theme_pages import THEMES, render_page


BASE = Path(__file__).parent
STATIC = BASE / "static"
DB = BASE / "data" / "isat.db"  # built by tools/import_nace.py

# Which sites may embed this page in an iframe, e.g. "https://hagstofa.is https://*.hagstofa.is".
FRAME_ANCESTORS = os.environ.get("FRAME_ANCESTORS", "*")

app = FastAPI(title="ÍSAT 2025 leit", docs_url="/api/docs", redoc_url=None)


@app.middleware("http")
async def no_stale_pages(request, call_next):
    # Pages and their scripts/styles change often in this prototype: browsers must check for a newer
    # version each time (a quick 304 if unchanged) instead of reusing an old copy.
    response = await call_next(request)
    kind = response.headers.get("content-type", "")
    if kind.startswith(("text/html", "text/css", "text/javascript", "application/javascript")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def embed_headers(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = f"frame-ancestors {FRAME_ANCESTORS}"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def fold(text: str) -> str:
    """Lowercase and strip accents so 'hotel' matches 'hótel' and 'thjonusta' matches 'þjónusta'."""
    text = text.lower().replace("þ", "th").replace("æ", "ae").replace("ð", "d").replace("ö", "o")
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def load():
    """Read the classification from SQLite into memory; it is small (about 1,000 rows)."""
    if not DB.exists():
        raise SystemExit(f"{DB} is missing. Build it with: python tools/import_nace.py")
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = {r["code"]: dict(r) for r in db.execute("SELECT * FROM nodes ORDER BY sort")}
    db.close()
    for r in rows.values():
        r["title"] = r["title_is"] or r["title_en"]
    return rows


NODES = load()


def to_result(r):
    return {
        "code": r["code"],
        "title": r["title"],
        "title_en": r["title_en"],
        "title_source": r["title_source"],  # 'isat2025'
        "section": r["section"],
        "section_title": NODES[r["section"]]["title"],
        "division": r["code"][:2],
        "class": r["code"][:5],
    }


# Search covers the ÍSAT 2025 sub-classes (the 5-digit level, '55.10.0'). Each entry: result, Icelandic title, Icelandic search
# words, notes (Icelandic and English, plus the English title), code, and the phrases used to
# explain a match: lists of (original, folded, lang), search words first, then notes.
def note_text(r, lang):
    """Description and includes (not excludes) of one language, as a list of phrases."""
    sentences = re.split(r"(?<=[.:;])\s+|\n+", r[f"description_{lang}"] or "")
    items = [line for item in json.loads(r[f"includes_{lang}"]) for line in item.split("\n")]
    return [p.strip("•- ") for p in [*items, *sentences] if p.strip("•- ")]


def phrases(r):
    kw = [(p, fold(p), "is") for p in (r["keywords_is"] or "").splitlines() if p]
    notes = [(p, fold(p), "is") for p in note_text(r, "is")]
    notes += [(p, fold(p), "en") for p in [r["title_en"], *note_text(r, "en")]]
    return kw, notes


_INDEX = [
    (to_result(r), fold(r["title"]), fold((r["keywords_is"] or "").replace("\n", " ")),
     fold(" ".join([r["title_en"], *note_text(r, "is"), *note_text(r, "en")])), r["code"], phrases(r))
    for r in NODES.values() if r["level"] == 5
]


def stem(term):
    """Rough Icelandic stemming: drop the ending so 'hárgreiðsla' also finds 'hárgreiðslu-'."""
    return term[: max(4, len(term) - 2)] if len(term) >= 6 else term


def match(term, text):
    """4 if a word is the term, 3 if a word starts with it, 2 if it is inside a word, else 0."""
    words = text.replace(",", " ").replace(";", " ").split()
    if term in words:
        return 4
    if any(w.startswith(term) for w in words):
        return 3
    return 2 if term in text else 0


def score(terms, title, kw_is, kw_en, code, q_raw):
    if q_raw.replace(".", "").isdigit():
        digits = q_raw.replace(".", "")
        return 100 - len(code) if code.replace(".", "").startswith(digits) else 0
    s = 0
    for t in terms:
        st = stem(t)
        best = max(
            match(t, title) * 4, match(st, title) * 3.4,  # Icelandic title
            match(t, kw_is) * 3, match(st, kw_is) * 2,    # Icelandic search words
            match(t, kw_en), match(st, kw_en) / 2,        # notes (Icelandic and English), English title
        )
        if not best:
            return 0  # every term must match something
        # Small bonus when many search words start with the term (e.g. many index entries).
        s += best + min(sum(w.startswith(st) for w in kw_is.split()), 6) * 0.25
    return s


_BY_CODE = {e[4]: e[0] for e in _INDEX}
SUBCLASSES = {}  # class -> its sub-classes: '55.10' -> ['55.10.0'], '01.13' -> ['01.13.1', '01.13.2', '01.13.9']
for _r in NODES.values():
    if _r["level"] == 5:
        SUBCLASSES.setdefault(_r["parent"], []).append(_r["code"])


def suggestions(codes, limit=6):
    """Suggestions for codes picked at the class level (the chat model) or sub-class level (keywords)."""
    subs = [s for c in codes for s in SUBCLASSES.get(c, [c])]
    return [{k: _BY_CODE[s][k] for k in SUGGESTION_KEYS} for s in list(dict.fromkeys(subs))[:limit]]


def explain(terms, title, phrase_lists):
    """Which search word or phrase matched, for terms that are not in the title.
    Returns e.g. [{"text": "vefsíðugerð", "lang": "is"}], or [] when the title explains the hit."""
    out = []
    for t in terms:
        st = stem(t)
        if match(st, title):
            continue
        for plist in phrase_lists:
            # Prefer a phrase with a word starting with the term, then any containing it; shortest first.
            found = sorted((p for p in plist if match(st, p[1])), key=lambda p: (-match(t, p[1]), len(p[0])))
            if found:
                item = {"text": found[0][0], "lang": found[0][2]}
                if item not in out:
                    out.append(item)
                break
    return out[:2]


@app.get("/api/search")
def search(q: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=100)):
    q = q.strip()
    if not q:
        return {"query": q, "total": 0, "results": []}
    terms = fold(q).split()
    hits = []
    numeric = q.replace(".", "").isdigit()
    for result, title, kw_is, kw_en, code, plist in _INDEX:
        s = score(terms, title, kw_is, kw_en, code, q)
        if s:
            hits.append((s, code, result, title, plist))
    hits.sort(key=lambda h: (-h[0], h[1]))
    results = [{**r, "matched": [] if numeric else explain(terms, title, plist)}
               for _, _, r, title, plist in hits[:limit]]
    return {"query": q, "total": len(hits), "results": results}


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=2000)


class ChatRequest(BaseModel):
    session: str = Field(max_length=64)
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


class ChatStart(BaseModel):
    captcha: str = Field("", max_length=4096)  # Turnstile token, when the captcha is on


def limit_reached(reason, ip):
    print(f"chat: limit for {ip}: {reason}", flush=True)
    return JSONResponse({"error": "limit"}, status_code=429)


@app.get("/api/chat/status")
def chat_status(request: Request):
    """Whether this user can start a chat now, and the captcha's site key (empty when it's off)."""
    return {"available": limits.available(limits.client_ip(request)), "captcha_site_key": limits.TURNSTILE_SITE_KEY}


if os.environ.get("CLIENT_IP_DEBUG"):
    @app.get("/api/debug/ip")
    def debug_ip(request: Request):
        """The address the limits would count this request under, and the headers it could come from."""
        return {
            "client_ip": limits.client_ip(request),
            "from": limits.CLIENT_IP_FROM,
            "connection": request.client.host if request.client else None,
            "x-forwarded-for": request.headers.get("x-forwarded-for"),
            "cf-connecting-ip": request.headers.get("cf-connecting-ip"),
            "true-client-ip": request.headers.get("true-client-ip"),
        }


@app.post("/api/chat/start")
def chat_start(req: ChatStart, request: Request):
    """Check the captcha and the limits; returns {"session"} for /api/chat, or 429 when a limit is hit."""
    ip = limits.client_ip(request)
    try:
        return {"session": limits.start(ip, req.captcha)}
    except limits.LimitError as e:
        return limit_reached(e.reason, ip)


TREE = classify.Tree({c: r for c, r in NODES.items() if r["level"] <= 4})  # the model decides on classes
SUGGESTION_KEYS = ("code", "title", "section", "section_title")


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """Help the user find a code from a free-text description of the business.

    A decision model picks the class, and an LLM asks a follow-up question when it needs more (see ai.py).
    Without Cloudflare credentials, or if a model call fails, falls back to keyword suggestions.
    Needs a session from /api/chat/start. Response: {"reply", "suggestions": [{code, title, section,
    section_title}], "last": true when this chat has no messages left}, or 429 when a limit is hit.
    """
    ip = limits.client_ip(request)
    try:
        session = limits.message(req.session)
    except limits.SessionError:
        return JSONResponse({"error": "session"}, status_code=401)  # e.g. after a restart: start a new one
    except limits.LimitError as e:
        return limit_reached(e.reason, ip)
    out = None
    if ai.ENABLED:
        try:
            reply, codes, info = ai.answer([m.model_dump() for m in req.messages], TREE, session["questions"])
            #print(f"chat: {info}", flush=True)
            out = {"reply": reply, "suggestions": suggestions(codes)}
        except ai.AIError as e:
            print(f"chat: model failed, using keyword fallback ({e})", flush=True)
    out = out or keyword_chat(req)
    # Follow-up questions in a row: starts over once codes are shown.
    session["questions"] = 0 if out["suggestions"] else session["questions"] + 1
    out["last"] = limits.last_message(req.session)
    return out


def keyword_chat(req: ChatRequest):
    """Fallback without a model: a follow-up question, or the classes that best match the words."""
    user_turns = [m.content for m in req.messages if m.role == "user"]
    text = " ".join(user_turns)
    words = [w for w in re.findall(r"\w+", text) if len(w) >= 4]

    if len(user_turns) == 1 and len(words) < 4:
        return {"reply": "Takk! Geturðu lýst starfseminni aðeins nánar? Til dæmis hvað þið seljið, framleiðið "
                         "eða gerið, og hvort viðskiptavinirnir séu fyrirtæki eða einstaklingar.",
                "suggestions": []}

    # Rough stand-in for a model: search each word and add up the scores.
    # Words that match many classes ('fyrir', 'líka') count for less than rare ones ('kaffihús').
    totals = {}
    for w in words:
        terms = fold(w).split()
        hits = [(code, sc) for _, title, kw_is, kw_en, code, _ in _INDEX
                if (sc := score(terms, title, kw_is, kw_en, code, w))]
        for code, sc in hits:
            totals[code] = totals.get(code, 0) + sc / len(hits)
    best = sorted(totals, key=lambda c: -totals[c])[:3]
    if not best:
        return {"reply": "Ég fann ekkert sem passar. Geturðu lýst því með öðrum orðum hvað starfsemin gengur út á?",
                "suggestions": []}
    reply = ("Miðað við lýsinguna gætu þessi númer átt við. Smelltu á númer til að skoða það nánar."
             if len(best) > 1 else "Þetta númer gæti átt við. Smelltu á það til að skoða nánar.")
    if len(user_turns) == 1:
        reply += " Ef ekkert þeirra passar, segðu mér meira um hvað starfsemin felur í sér."
    return {"reply": reply, "suggestions": suggestions(best)}


@app.get("/api/class/{code}")
def class_detail(code: str):
    """One entry with its notes: ÍSAT 2025 in Icelandic, or NACE 2.1 in English where ÍSAT 2025 has none."""
    r = NODES.get(code)
    if not r:
        raise HTTPException(404, "Unknown code")
    ref = lambda c: {"code": c, "title": NODES[c]["title"]} if c in NODES else None
    has_is = r["description_is"] or r["includes_is"] != "[]" or r["excludes_is"] != "[]"
    lang = "is" if has_is else "en"
    path, p = [], r["parent"]
    while p:
        path.insert(0, ref(p))
        p = NODES[p]["parent"]
    return {
        **to_result(r),
        "level": r["level"],
        "path": path,
        "notes_lang": lang,
        "description": r[f"description_{lang}"] or "",
        "includes": json.loads(r[f"includes_{lang}"]),
        "excludes": [{"text": x["text"], "refs": [ref(c) for c in x["refs"] if c in NODES]}
                     for x in json.loads(r[f"excludes_{lang}"])],
        "rules": r["rules_en"],
        "nace2": (r["nace2"] or "").split(),
    }


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index():
    return render_page()


@app.get("/{theme}/", response_class=HTMLResponse)
def themed_index(theme: str):
    try:
        return render_page(theme)
    except ValueError:
        raise HTTPException(404, "Unknown theme") from None



app.mount("/themes", StaticFiles(directory=THEMES), name="themes")
app.mount("/static", StaticFiles(directory=STATIC), name="static")