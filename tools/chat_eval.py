"""Test the AI chat (ai.py) on Icelandic business descriptions. Needs Cloudflare credentials in .env.

    .venv/bin/python tools/chat_eval.py                      # both tests with the models in .env
    .venv/bin/python tools/chat_eval.py decide               # only the one-message test
    .venv/bin/python tools/chat_eval.py dialog --show        # only conversations, printing them
    .venv/bin/python tools/chat_eval.py --decision @cf/cloudflare/clef-flash --question @cf/openai/gpt-oss-120b

decide: one message each. Is the top class right, and does the chat ask only when it should?
dialog: the chat starts from a vague message; a simulated user who knows the real business answers
        its questions. Is the class right at the end, and how many questions did it take?
"""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
import ai  # noqa: E402
import app  # noqa: E402

# Message -> accepted classes. An empty list: too vague, the chat should ask.
DECIDE = [
    ("Við rekum lítið kaffihús í miðbænum og bökum kökurnar sjálf.", ["56.30", "56.11"]),
    ("Ég er pípari og tek að mér viðgerðir á lögnum í heimahúsum.", ["43.22"]),
    ("Hárgreiðslustofa með tvo stóla.", ["96.21"]),
    ("Við smíðum vefsíður og öpp fyrir lítil fyrirtæki.", ["62.10"]),
    ("Gistiheimili úti á landi með átta herbergjum.", ["55.10"]),
    ("Útgerð. Við gerum út tvo línubáta og veiðum aðallega þorsk og ýsu.", ["03.11"]),
    ("Bókhaldsþjónusta og skattframtöl fyrir einstaklinga og lítil fyrirtæki.", ["69.20"]),
    ("Ég er rafvirki og vinn mest við raflagnir í nýbyggingum.", ["43.21"]),
    ("Leigubílaakstur á höfuðborgarsvæðinu.", ["49.33"]),
    ("Við flytjum inn föt frá Danmörku og seljum þau í netverslun til almennings.", ["47.71"]),
    ("Við bjóðum ferðamönnum upp á norðurljósaferðir og jöklagöngur með leiðsögn.", ["79.12", "93.29"]),
    ("Tannlæknastofa.", ["86.23"]),
    ("Bílaverkstæði, við gerum við bremsur og skiptum um dekk.", ["95.31"]),
    ("Ég þríf heimili og skrifstofur.", ["81.21"]),
    ("Sauðfjárbú með um 400 kindur.", ["01.45"]),
    ("Lögmannsstofa sem sérhæfir sig í fasteignamálum.", ["69.10"]),
    ("Við prjónum lopapeysur og seljum þær í búðinni okkar.", ["14.10", "47.71"]),
    ("vid erum med hundasnirtingu og pössum lika hunda", ["96.99"]),  # no accents, typo
    ("bakari sem selur braud og kokur beint til vidskiptavina", ["10.71", "47.24"]),  # no accents
    ("Ég er húðlæknir og fjarlægi húðflúr með laser á eigin læknastofu.", ["86.22"]),
    ("Ég er snyrtifræðingur og fjarlægi húðflúr með laser á snyrtistofunni minni.", ["96.22"]),
    ("Ég er með fyrirtæki.", []),
    ("Við erum í þjónustu.", []),
    ("Ég sel vörur.", []),
    ("ég nota laser til að fjarlægja tattú", []),  # who does it decides: doctor, nurse or beautician
]

# (first message, what the business really is, accepted classes)
DIALOG = [
    ("ég nota laser til að fjarlægja tattú", "Ég er snyrtifræðingur með eigin snyrtistofu og fjarlægi húðflúr "
     "með laser. Enginn læknir kemur að þessu.", ["96.22"]),
    ("ég nota laser til að fjarlægja tattú", "Ég rek stofu sem fjarlægir húðflúr með laser. Hjúkrunarfræðingar "
     "framkvæma meðferðirnar en læknir hefur yfirumsjón með starfseminni.", ["86.94", "86.99"]),
    ("Ég er með lítið fyrirtæki.", "Ég rek hárgreiðslustofu á Akureyri með einum starfsmanni.", ["96.21"]),
    ("Við erum í matvælum.", "Við rekum bakarí sem bakar brauð og kökur og selur í eigin búð.", ["10.71", "47.24"]),
    ("Ég er í byggingargeiranum.", "Ég er rafvirki og legg raflagnir í ný hús.", ["43.21"]),
    ("Við erum í ferðaþjónustu.", "Við rekum lítið gistiheimili með sex herbergjum og morgunmat.", ["55.10"]),
    ("Ég sel vörur.", "Ég sel notuð föt og fylgihluti í netverslun til einstaklinga.", ["47.79", "47.71"]),
    ("Við erum í sjávarútvegi.", "Við rekum fiskvinnslu sem flakar og frystir þorsk til útflutnings.", ["10.20"]),
    ("Ég vinn við tölvur.", "Ég er sjálfstætt starfandi forritari og skrifa hugbúnað fyrir fyrirtæki eftir pöntun.", ["62.10"]),
    ("Við erum í flutningum.", "Við rekum sendibíla sem flytja vörur fyrir fyrirtæki innanlands.", ["49.41"]),
    ("Ég er í heilbrigðisþjónustu.", "Ég er sjúkraþjálfari með eigin stofu.", ["86.95", "86.99"]),
    ("Þetta er þjónusta við bíla.", "Við rekum bílaþvottastöð.", ["96.99", "95.31"]),
]

USER_PROMPT = """Þú leikur notanda sem er að leita að atvinnugreinanúmeri fyrir fyrirtækið sitt.
Það sem þú veist um fyrirtækið: {truth}
Svaraðu spurningu aðstoðarmannsins stutt og eðlilega á íslensku, eins og venjuleg manneskja (1–2 setningar).
Segðu aðeins það sem spurt er um. Ekki nefna atvinnugreinanúmer.

Samtalið:
{conversation}

Svar þitt:"""


def hit(codes, want):
    return bool(codes) and codes[0] in want


def decide_case(text, want, decision, question):
    t = time.time()
    try:
        history = [{"role": "user", "content": text}]
        state = ai.decision_state(history, ai.translate(history))
        d = ai.classify.decide(lambda s, q: ai.decision_ask(s, q, decision), app.TREE, state)
    except Exception as e:
        return {"text": text, "want": want, "error": str(e)[:200]}
    ranked = [(c.code, round(c.prob, 2)) for c in d.ranked[:3]]
    return {"text": text, "want": want, "ranked": ranked, "asks": d.needs_more, "reasons": d.reasons,
            "enough": round(d.enough, 2), "seconds": round(time.time() - t, 1)}


def run_decide(decision, question, show):
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(lambda c: decide_case(*c, decision, question), DECIDE))
    clear = [r for r in rows if r["want"] and "error" not in r]
    vague = [r for r in rows if not r["want"] and "error" not in r]
    top1 = sum(hit([c for c, _ in r["ranked"]], r["want"]) for r in clear)
    top3 = sum(any(c in r["want"] for c, _ in r["ranked"]) for r in clear)
    confident_right = sum(not r["asks"] and hit([c for c, _ in r["ranked"]], r["want"]) for r in clear)
    confident_wrong = sum(not r["asks"] and not hit([c for c, _ in r["ranked"]], r["want"]) for r in clear)
    asked_vague = sum(r["asks"] for r in vague)
    errors = sum("error" in r for r in rows)
    print(f"decide  top1 {top1}/{len(clear)}  top3 {top3}/{len(clear)}  "
          f"answered right without asking {confident_right}  answered wrong without asking {confident_wrong}  "
          f"asked on vague {asked_vague}/{len(vague)}  errors {errors}")
    if show:
        for r in rows:
            if "error" in r:
                print("  ERROR", r["text"], r["error"])
                continue
            mark = "✓" if (hit([c for c, _ in r["ranked"]], r["want"]) if r["want"] else r["asks"]) else "✗"
            print(f"  {mark} {r['text'][:55]:55} want {r['want']} got {r['ranked']} "
                  f"{'ASK ' + '; '.join(r['reasons']) if r['asks'] else ''}")
    return rows


def simulate_user(history, truth):
    prompt = USER_PROMPT.format(truth=truth, conversation=ai.transcript(history))
    return ai.complete([{"role": "system", "content": prompt},
                        {"role": "user", "content": "Svaraðu síðustu spurningu aðstoðarmannsins."}],
                       "@cf/google/gemma-4-26b-a4b-it", max_tokens=200)


def dialog_case(first, truth, want, decision, question):
    history = [{"role": "user", "content": first}]
    turns = []
    try:
        for _ in range(ai.MAX_QUESTIONS + 1):
            t = time.time()
            reply, codes, info = answer(history, decision, question)
            turns.append({"reply": reply, "codes": codes, "info": info, "seconds": round(time.time() - t, 1)})
            history.append({"role": "assistant", "content": reply})
            if codes:
                break
            history.append({"role": "user", "content": simulate_user(history, truth)})
    except Exception as e:
        return {"first": first, "want": want, "error": str(e)[:200], "history": history}
    final = turns[-1]["codes"]
    return {"first": first, "want": want, "codes": final, "questions": len(turns) - 1, "history": history,
            "seconds": sum(t["seconds"] for t in turns)}


def answer(history, decision, question):
    """ai.answer with the models chosen on the command line."""
    state = ai.decision_state(history, ai.translate(history))
    d = ai.classify.decide(lambda s, q: ai.decision_ask(s, q, decision), app.TREE, state)
    asked = sum(m["role"] == "assistant" for m in history)  # every assistant turn here is a question
    info = {"ranked": [(c.code, round(c.prob, 2)) for c in d.ranked[:3]], "reasons": d.reasons}
    if d.needs_more and asked < ai.MAX_QUESTIONS:
        return ai.follow_up(history, d, app.TREE, question), [], info
    codes = [d.ranked[0].code] + [c.code for c in d.ranked[1:3] if c.prob >= ai.SHOW_MIN_PROB]
    return "(tillögur)", codes, info


def run_dialog(decision, question, show):
    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(lambda c: dialog_case(*c, decision, question), DIALOG))
    ok = [r for r in rows if "error" not in r]
    top1 = sum(hit(r["codes"], r["want"]) for r in ok)
    top3 = sum(any(c in r["want"] for c in r["codes"]) for r in ok)
    qs = [r["questions"] for r in ok]
    print(f"dialog  top1 {top1}/{len(rows)}  shown {top3}/{len(rows)}  "
          f"questions avg {sum(qs) / max(len(qs), 1):.1f}  errors {len(rows) - len(ok)}")
    if show:
        for r in rows:
            mark = "✓" if "error" not in r and hit(r["codes"], r["want"]) else "✗"
            print(f"\n  {mark} want {r['want']} got {r.get('codes')} {r.get('error', '')}")
            for m in r["history"]:
                print(f"     {'N' if m['role'] == 'user' else 'A'}: {m['content']}")
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("tests", nargs="*", default=["decide", "dialog"])
    p.add_argument("--decision", default=ai.DECISION_MODEL)
    p.add_argument("--question", default=ai.QUESTION_MODEL)
    p.add_argument("--show", action="store_true", help="print every case")
    p.add_argument("--out", help="save the results as JSON")
    a = p.parse_args()
    print(f"decision model {a.decision}, question model {a.question}")
    results = {}
    if "decide" in a.tests:
        results["decide"] = run_decide(a.decision, a.question, a.show)
    if "dialog" in a.tests:
        results["dialog"] = run_dialog(a.decision, a.question, a.show)
    if a.out:
        Path(a.out).write_text(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
