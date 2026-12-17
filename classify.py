"""Pick an ÍSAT 2025 class with a decision model (Clef on Workers AI), the way ../kev_test/nace.py does with Kev.

It walks down the tree: section → division → group → class. At each level the model chooses among the
children of the few branches still open (a small beam), all in one request. A last request compares
the finalist classes side by side, and one more asks whether the text gives enough to choose.

`ask(state, questions)` sends one request; questions are Clef's typed questions (choice / noul).
"""

import json
from dataclasses import dataclass, field

INSTRUCTIONS = ("The text is a person describing their business, possibly in a conversation with follow-up "
                "questions and answers, in Icelandic with an English translation. What is the business's main "
                "economic activity? Pick the best match.")
# Asked about the finalists, not in the abstract: a clear description ("I remove tattoos with a laser")
# can still leave the class open, when the classes differ by something the text doesn't say (who does it).
ENOUGH_Q = ("The person's business could belong to one of these activity classes:\n{candidates}\n\n"
            "Classes are told apart by details such as who performs the work (e.g. a doctor, a nurse or a "
            "beautician), what is made or sold, and to whom. Does the text say enough to tell which ONE of "
            "these classes applies, without asking the person anything more?")

# Plain-language section descriptions: the official titles are too abstract for a decision model
# (from ../kev_test/nace.py, where they lifted section accuracy from 3/7 to 10/10).
SECTIONS = {
    "A": "farming, forestry, fishing, aquaculture",
    "B": "mining, quarrying, oil and gas extraction",
    "C": "manufacturing: factories, food production, bakeries, breweries, making products",
    "D": "electricity, gas, steam and heat supply, power plants",
    "E": "water supply, sewerage, waste collection, recycling",
    "F": "construction: building, renovation, plumbing, electricians, roads",
    "G": "wholesale and retail trade: shops, supermarkets, grocery stores, online stores, car dealers, selling goods",
    "H": "transport and storage: shipping, airlines, trucking, taxis, couriers, warehouses, boat trips",
    "I": "accommodation and food service: hotels, guesthouses, restaurants, cafés, bars",
    "J": "publishing, broadcasting and content: books, newspapers, video games, film, TV, radio, music",
    "K": "telecom and IT: software development, IT consulting, hosting, data centres, telecom",
    "L": "financial and insurance: banks, insurance, investment funds",
    "M": "real estate: renting, buying, selling and managing property",
    "N": "professional, scientific and technical: law, accounting, consulting, engineering, "
         "architecture, advertising, research, vets",
    "O": "administrative and support: travel agencies, tour operators, rental, staffing, cleaning, security",
    "P": "public administration and defence",
    "Q": "education: schools, universities, training courses",
    "R": "health and social work: hospitals, doctors, dentists, care homes",
    "S": "arts, sports and recreation: theatre, museums, sports clubs, gyms, gambling",
    "T": "other services: hairdressers, beauty salons, car repair, repair of computers and "
         "personal goods, associations",
    "U": "households as employers",
    "V": "extraterritorial organisations",
}

BEAM = 3          # branches kept open per level
FINALISTS = 8     # classes compared in the last request
MIN_PROB = 0.01

# When to ask the person for more (tuned with tools/chat_eval.py).
ASK_MIN_CONF = 0.40      # top class below this
ASK_MIN_MARGIN = 0.10    # top two classes closer than this
ASK_MIN_ENOUGH = 0.60    # the model doubts the text is enough


@dataclass
class Candidate:
    code: str
    prob: float
    path: list = field(default_factory=list)  # [(code, step probability)]


@dataclass
class Decision:
    ranked: list
    enough: float
    reasons: list
    by_notes: list = field(default_factory=list)
    by_titles: list = field(default_factory=list)
    finalists: list = field(default_factory=list)

    @property
    def needs_more(self):
        return bool(self.reasons)


class Tree:
    def __init__(self, nodes):
        """nodes: code -> row with level, parent, title (Icelandic), title_en."""
        self.nodes = nodes
        self.children = {}
        for code, r in nodes.items():
            self.children.setdefault(r["parent"] or "", []).append(code)

    def label(self, code):
        r = self.nodes[code]
        if r["title"] != r["title_en"]:
            return f"{code} {r['title']} ({r['title_en']})"
        return f"{code} {r['title_en']}"

    def options(self, parent):
        """Choice criteria for the children of `parent`: option label -> description."""
        kids = self.children.get(parent, [])
        if parent == "":
            return {self.label(c): SECTIONS.get(c, self.nodes[c]["title_en"]) for c in kids}
        return {self.label(c): self.nodes[c]["title_en"] for c in kids}

    def describe(self, code, lang="en"):
        """Title with the includes and excludes notes: English for the decision model, Icelandic for
        the question writer (English notes where ÍSAT 2025 has none)."""
        r = self.nodes[code]
        notes = lang if lang == "en" or r.get("includes_is", "[]") != "[]" or r.get("excludes_is", "[]") != "[]" else "en"
        words = {"en": ("Includes", "Excludes", "see"), "is": ("Nær til", "Nær ekki til", "sjá")}[lang]
        inc = "; ".join(i.replace("\n", ", ") for i in json.loads(r.get(f"includes_{notes}") or "[]"))
        exc = "; ".join(x["text"].replace("\n", ", ") + (f" ({words[2]} {' '.join(x['refs'])})" if x["refs"] else "")
                        for x in json.loads(r.get(f"excludes_{notes}") or "[]"))
        out = f"{code} {r['title_en']}" if lang == "en" else f"{code} {r['title']} ({r['title_en']})"
        if inc:
            out += f". {words[0]}: {inc[:500]}"
        if exc:
            out += f". {words[1]}: {exc[:400]}"
        rules = " ".join((r.get("rules_en") or "").replace("IMPLEMENTATION RULE", "").split())
        if rules:  # e.g. newspapers appear at least four times a week, periodicals less often
            out += f". {'Rule' if lang == 'en' else 'Regla (á ensku)'}: {rules[:500]}"
        return out

    def is_catch_all(self, code):
        t = self.nodes[code]["title_en"]
        return "n.e.c." in t or t.startswith("Other ")


def _code(label):
    return label.split(" ", 1)[0]


def decide(ask, tree, state):
    cands = [Candidate("", 1.0)]
    leaves = []
    for level in range(1, 5):
        questions, owners, nxt = {}, {}, []
        for c in cands:
            kids = tree.children.get(c.code, [])
            if len(kids) == 1:  # only one way down: no need to ask
                nxt.append(Candidate(kids[0], c.prob, c.path + [(kids[0], 1.0)]))
                continue
            q = f"pick_{c.code or 'root'}".replace(".", "_")
            questions[q] = {"type": "choice", "instructions": INSTRUCTIONS, "criteria": tree.options(c.code)}
            owners[q] = c
        if questions:
            for q, a in ask(state, questions)["answers"].items():
                c = owners[q]
                for label, p in a.get("probabilities", {}).items():
                    code = _code(label)
                    nxt.append(Candidate(code, c.prob * p, c.path + [(code, p)]))
        nxt.sort(key=lambda x: -x.prob)
        # Keep the global top few, plus the best child of every branch still open, so a big section
        # (Manufacturing has 24 divisions) doesn't lose to a vague "n.e.c." code elsewhere.
        width = FINALISTS if level == 4 else BEAM
        kept = [x for x in nxt if x.prob >= MIN_PROB][:width] or nxt[:1]
        parents = {x.path[-2][0] if len(x.path) > 1 else "" for x in kept}
        for x in nxt:
            parent = x.path[-2][0] if len(x.path) > 1 else ""
            if parent not in parents:
                kept.append(x)
                parents.add(parent)
        if level == 4:
            leaves = kept
        cands = kept

    # Final pick: the finalists side by side, so branches compete fairly. Blend in a little of the
    # path probability (in nace.py, 0.3 did best).
    by_code = {c.code: c for c in leaves}
    # The choice sees only titles. "Enough?" is a separate request, because its notes would sway the
    # choice: 96.99's "tattooing studios" pulled "we remove tattoos" away from 96.22.
    if len(leaves) > 1:
        final = {"type": "choice", "instructions": INSTRUCTIONS,
                 "criteria": {tree.label(c.code): tree.nodes[c.code]["title_en"] for c in leaves}}
        answer = ask(state, {"final": final})["answers"]["final"]
        probs = {_code(k): p for k, p in answer["probabilities"].items()}
    else:
        probs = {leaves[0].code: 1.0}
    # Second request, with the notes: is the text enough, and which class do the notes point to?
    # The notes hold rules the titles don't (96.22 is beauty care "not performed by health staff"),
    # but they also pull on single words. When the two choices disagree, the case is ambiguous.
    candidates = "\n".join(f"- {tree.describe(c.code)}" for c in leaves)
    qs = {"enough": {"type": "noul", "instructions": ENOUGH_Q.format(candidates=candidates)}}
    if len(leaves) > 1:
        qs["by_notes"] = {"type": "choice", "instructions": INSTRUCTIONS + " Use the notes on what each class "
                          "includes and excludes, including who performs the work.",
                          "criteria": {tree.label(c.code): tree.describe(c.code) for c in leaves}}
    answers = ask(state, qs)["answers"]
    enough = float(answers["enough"]["noul"])
    noted = {_code(k): p for k, p in answers["by_notes"]["probabilities"].items()} if "by_notes" in answers else {}
    by_notes = [Candidate(c, p, by_code[c].path) for c, p in sorted(noted.items(), key=lambda kv: -kv[1]) if c in by_code]
    def blend(choice):
        mix = {c: p * by_code[c].prob ** 0.3 for c, p in choice.items() if c in by_code}
        z = sum(mix.values()) or 1.0
        return [Candidate(c, p / z, by_code[c].path) for c, p in sorted(mix.items(), key=lambda kv: -kv[1])]

    ranked = blend(probs)
    by_titles = ranked
    # When the two choices disagree, trust the one that read the notes: after "a nurse does it", the
    # titles still say beauty care (96.22) but the notes say nursing (86.94).
    if by_notes and ranked and by_notes[0].code != ranked[0].code:
        ranked = blend(noted)
    return Decision(
        ranked,
        enough,
        reasons(ranked, enough),
        by_notes,
        by_titles=by_titles,
        finalists=leaves,
    )

def reasons(ranked, enough):
    r = []
    top = ranked[0]
    if top.prob < ASK_MIN_CONF:
        r.append(f"low confidence ({top.code} {top.prob:.0%})")
    if len(ranked) > 1 and top.prob - ranked[1].prob < ASK_MIN_MARGIN:
        r.append(f"close call: {top.code} {top.prob:.0%} vs {ranked[1].code} {ranked[1].prob:.0%}")
    if enough < ASK_MIN_ENOUGH:
        r.append(f"not enough information ({enough:.0%})")
    return r
