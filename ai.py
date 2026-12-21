"""The AI chat, on Cloudflare Workers AI.

Each turn:
1. An LLM translates the conversation into English: the decision model understands Icelandic poorly,
   especially without accents ("bakari ... braud" came out as telecom).
2. A decision model (Clef) reads the conversation and its translation and walks down the classification
   tree (classify.py). It also says whether it has enough information to choose.
3. If it is confident, the reply names the most likely classes.
4. If not, an LLM writes one follow-up question in Icelandic that would tell the likely classes apart.
   The answer becomes part of the conversation, and the next turn runs the decision model again.
After MAX_QUESTIONS follow-ups in a row the chat stops asking and shows its best guesses. The count starts
over after codes are shown, so the user can say they don't fit and the chat asks again.

Settings come from the environment or .env:
    CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN    required; without them the chat is off
    DECISION_MODEL                                 default @cf/cloudflare/clef-omni
    QUESTION_MODEL                                 default @cf/deepseek-ai/deepseek-v4.1-flash-1017
    TRANSLATE_MODEL                                default @cf/google/gemma-4-26b-a4b-it
    CHAT_DEBUG=1                                   development only, print each translated conversation 
                                                   and the scores behind the answer. Off by default.
"""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
import shutil
import textwrap
import threading

import classify

BASE = Path(__file__).parent


def _load_env():
    path = BASE / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


_load_env()
ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "")
DECISION_MODEL = os.environ.get("DECISION_MODEL", "@cf/cloudflare/clef-omni")
QUESTION_MODEL = os.environ.get("QUESTION_MODEL", "@cf/deepseek-ai/deepseek-v4.1-flash-1017")
TRANSLATE_MODEL = os.environ.get("TRANSLATE_MODEL", "@cf/google/gemma-4-26b-a4b-it")
TRANSLATE_TIMEOUT = 12  # seconds; Workers AI is sometimes very slow, and the chat can do without it
ENABLED = bool(ACCOUNT and TOKEN)
# Prints what users write, so it must stay off in production.
DEBUG = os.environ.get("CHAT_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")

MAX_QUESTIONS = 3  # follow-up questions before the chat just shows its best guesses
SHOW_MIN_PROB = 0.02  # classes shown as suggestions besides the top one (up to 3 in all)
# One code alone only when the model is sure; a wrong code that looks certain is worse than a few
# suggestions (a local newspaper got only 58.12, at 81%, though the frequency decides 58.12 vs 58.13).
SURE_PROB = 0.90
SURE_ENOUGH = 0.85


class AIError(Exception):
    pass


def _post(path, body, timeout=60, retries=1):
    """POST to Workers AI. A server error (e.g. 503 'Unknown internal error') is tried once more;
    timeouts are not, since the chat is already waiting."""
    url = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/ai/{path}"
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {TOKEN}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code >= 500 and retries:
            time.sleep(1)
            return _post(path, body, timeout, retries - 1)
        raise AIError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise AIError(str(e)) from None


def decision_ask(state, questions, model=None):
    """One request to the decision model, in the format classify.py expects."""
    model = model or DECISION_MODEL
    return _post(f"run/{model}", {"model": model.rsplit("/", 1)[-1], "state": state, "questions": questions})["result"]


def complete(messages, model=None, max_tokens=300, timeout=60):
    """One chat completion (OpenAI-compatible endpoint). Thinking is turned off where possible: it adds
    10–20 s and doesn't help with writing one question."""
    model = model or QUESTION_MODEL
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.3}
    if "kimi" in model or "deepseek" in model:
        body["chat_template_kwargs"] = {"thinking": False}
    elif "gemma" in model or "qwen" in model or "glm" in model:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    elif "gpt-oss" in model:
        body["reasoning_effort"] = "low"
        body["max_tokens"] = max_tokens + 1000  # its reasoning counts toward the limit
    data = _post("v1/chat/completions", body, timeout)
    return (data["choices"][0]["message"].get("content") or "").strip()


def transcript(history):
    """The conversation as plain text, for the decision model."""
    who = {"user": "Notandi", "assistant": "Aðstoðarmaður"}
    return "\n".join(f"{who[m['role']]}: {m['content']}" for m in history)


TRANSLATE_PROMPT = """Translate this Icelandic conversation into plain English, line by line, with the labels User: and Assistant:.
The text may lack accents or have typos; translate what is meant. Don't add anything that isn't said.
Reply with the translation only.

{conversation}"""


def translate(history, model=None):
    """The conversation in English, or "" if the model fails or is too slow."""
    try:
        prompt = TRANSLATE_PROMPT.format(conversation=transcript(history))
        return complete([{"role": "user", "content": prompt}], model or TRANSLATE_MODEL,
                        max_tokens=600, timeout=TRANSLATE_TIMEOUT)
    except AIError as e:
        print(f"chat: translation failed, using Icelandic only ({e})", flush=True)
        return ""


def decision_state(history, english):
    if not english:
        return transcript(history)
    return f"Icelandic original:\n{transcript(history)}\n\nEnglish translation:\n{english}"


QUESTION_PROMPT = """Þú hjálpar fólki að finna rétt atvinnugreinanúmer (ÍSAT 2025) fyrir starfsemi sína.
Það vantar upplýsingar til að velja á milli flokkanna hér að neðan. Skrifaðu eina spurningu til notandans.

Reglur:
- Stutt og einföld: mest 15 orð, algeng orð, eðlileg íslensk málfræði.
- Spurðu um starfsemina (hvað er gert, selt eða framleitt, fyrir hverja), ekki um númer eða heiti flokka.
- Lestu hvað flokkarnir ná til og ná ekki til, og spurðu um það sem skilur þá að. Oft skiptir máli hver
  vinnur verkið (t.d. læknir, hjúkrunarfræðingur eða snyrtifræðingur), ekki bara hvers konar verk það er.
- Ekki spyrja aftur um það sem notandinn hefur þegar sagt.
- Svaraðu aðeins með spurningunni.

Dæmi um góðar spurningar:
- Hvað gerir fyrirtækið helst?
- Framleiðið þið matinn sjálf eða seljið þið hann?
- Veiðið þið fiskinn sjálf eða vinnið þið hann?
- Selurðu einstaklingum eða fyrirtækjum?
- Skrifarðu hugbúnað eða gerirðu við tölvur?
- Hver framkvæmir meðferðirnar: læknir, hjúkrunarfræðingur eða snyrtifræðingur?

Flokkar sem koma til greina:
{candidates}

Samtalið:
{conversation}"""


def follow_up(history, decision, tree, model=None):
    """An LLM writes the question that would best tell the likely classes apart."""
    lines = []
    for c in decision.ranked[:5]:
        lines.append(f"- {tree.describe(c.code, 'is')}. Líkur {c.prob:.0%}")
    if not history or len(transcript(history)) < 15:
        lines.append("(Lýsingin er mjög stutt: spurðu almennt hvað starfsemin gengur út á.)")
    prompt = QUESTION_PROMPT.format(candidates="\n".join(lines), conversation=transcript(history))
    question = complete([{"role": "user", "content": prompt}], model).strip().strip('"„“')
    if not question:
        raise AIError("empty question")
    return question

_DEBUG_PRINT_LOCK = threading.Lock()

def print_decision_table(decision, tree, questions_asked=0):
    final = {c.code: c.prob for c in decision.ranked}
    titles = {c.code: c.prob for c in decision.by_titles}
    notes = {c.code: c.prob for c in decision.by_notes}
    paths = {c.code: c.prob for c in decision.finalists}

    # Include every finalist, in final ranking order where available.
    codes = list(dict.fromkeys(
        c.code
        for candidates in (
            decision.ranked,
            decision.finalists,
            decision.by_titles,
            decision.by_notes,
        )
        for c in candidates
    ))

    headers = ["Rank", "Code", "Activity", "Path", "Titles*", "Notes", "Final*"]
    terminal_width = shutil.get_terminal_size(fallback=(120, 24)).columns
    title_width = max(20, min(52, terminal_width - 72))
    ranks = {c.code: str(i) for i, c in enumerate(decision.ranked, 1)}

    def percent(values, code):
        return f"{values[code]:.2%}" if code in values else "--"

    rows = []
    for code in codes:
        node = tree.nodes.get(code, {})
        title = " ".join(
            (node.get("title") or node.get("title_en") or code).split()
        )
        wrapped = textwrap.wrap(title, width=title_width) or [""]

        rows.append([
            ranks.get(code, "--"),
            code,
            wrapped[0],
            percent(paths, code),
            percent(titles, code),
            percent(notes, code),
            percent(final, code),
        ])

        for line in wrapped[1:]:
            rows.append(["", "", line, "", "", "", ""])

    widths = [
        max([len(headers[i])] + [len(row[i]) for row in rows])
        for i in range(len(headers))
    ]

    def row_line(row):
        cells = [
            value.ljust(widths[i]) if i in (1, 2)
            else value.rjust(widths[i])
            for i, value in enumerate(row)
        ]
        return "| " + " | ".join(cells) + " |"

    border = "+-" + "-+-".join("-" * width for width in widths) + "-+"

    title_winner = (
        decision.by_titles[0].code if decision.by_titles else "--"
    )
    notes_winner = (
        decision.by_notes[0].code
        if decision.by_notes else "not requested"
    )
    changed = bool(
        decision.by_titles
        and decision.by_notes
        and title_winner != decision.by_notes[0].code
    )

    asking = decision.needs_more and questions_asked < MAX_QUESTIONS
    action = "Ask a follow-up question" if asking else "Return suggestions"
    if decision.needs_more and not asking:
        action += " (follow-up limit reached)"

    lines = [
        "",
        (
            f"AI classification: {len(codes)} finalists; "
            f"follow-ups so far {questions_asked}/{MAX_QUESTIONS}"
        ),
        border,
        row_line(headers),
        border,
        *[row_line(row) for row in rows],
        border,
        (
            f"Sufficiency: {decision.enough:.2%} "
            f"(ask below {classify.ASK_MIN_ENOUGH:.0%})"
        ),
        (
            f"Original title winner: {title_winner}; "
            f"notes winner: {notes_winner}; "
            f"notes override: {'yes' if changed else 'no'}"
        ),
        f"Action: {action}",
        "Reasons: " + (
            "; ".join(decision.reasons)
            or "No clarification threshold triggered"
        ),
        (
            "Path = hierarchy score; Notes = raw notes-model score; "
            "* = blended with path score."
        ),
        "-- = score not returned or comparison not requested.",
        "",
    ]

    with _DEBUG_PRINT_LOCK:
        print("\n".join(lines), flush=True)

def answer(history, tree, questions_asked=0):
    """One chat turn. questions_asked: follow-up questions in a row so far (since codes were last shown).
    Returns (reply, codes, debug info); no codes means the reply is a question."""
    english = translate(history)
    if DEBUG:
        print(
            f"\nEnglish translation: {english or '[unavailable; using Icelandic only]'}",
            flush=True,
        )
    decision = classify.decide(
        decision_ask,
        tree,
        decision_state(history, english),
    )

    if DEBUG:
        print_decision_table(decision, tree, questions_asked)

    info = {
        "ranked": [
            (c.code, round(c.prob, 3))
            for c in decision.ranked
        ],
        "by_notes": [
            (c.code, round(c.prob, 3))
            for c in decision.by_notes
        ],
        "enough": round(decision.enough, 3),
        "reasons": decision.reasons,
        "english": english,
    }
    if decision.needs_more and questions_asked < MAX_QUESTIONS:
        return follow_up(history, decision, tree), [], info

    top = decision.ranked[0]
    sure = (top.prob >= SURE_PROB and decision.enough >= SURE_ENOUGH
            and (not decision.by_notes or decision.by_notes[0].code == top.code))
    codes = [top.code] if sure else [top.code] + [c.code for c in decision.ranked[1:3] if c.prob >= SHOW_MIN_PROB]
    if decision.needs_more:
        reply = ("Ég er ekki alveg viss, en þessi númer koma helst til greina. "
                 "Smelltu á númer til að skoða hvað það nær yfir.")
    elif len(codes) == 1:
        reply = "Þetta númer passar líklega best. Smelltu á það til að skoða hvað það nær yfir."
    else:
        reply = ("Fyrsta númerið passar líklega best, en hin gætu líka átt við. "
                 "Smelltu á númer til að skoða hvað það nær yfir.")
    return reply, codes, info
