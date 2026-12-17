"""Download NACE Rev. 2.1 from the EU Publications Office and build data/isat.db.

    python tools/import_nace.py             use the cached download if there is one
    python tools/import_nace.py --refresh   download again

Source: EU Vocabularies (http://data.europa.eu/ux2/nace2.1), via the public SPARQL endpoint.
Icelandic titles and notes: ÍSAT 2025 (Hagstofa Íslands), from data/isat2025_descriptions.csv.
English titles and notes are kept next to them, so English words can be searched too.
Search words: data/keywords_is.tsv plus the ÍSAT 2008 word index, mapped to the new codes.
"""

import csv

import json
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "nace21_raw.json"
ISAT2025 = DATA / "isat2025_descriptions.csv"  # ÍSAT 2025 titles and notes, down to sub-classes
KEYWORDS_IS = DATA / "keywords_is.tsv"
ISAT2008_TITLES = DATA / "isat2008_titles.tsv"  # from tools/extract_isat2008.py
ISAT2008_INDEX = DATA / "isat2008_index.tsv"
CORR_RAW = DATA / "nace2_nace21_corr_raw.json"     # official NACE 2 -> 2.1 correspondence table
INDEX_MAP = DATA / "isat2008_index_map.tsv"        # hand-reviewed decisions for split classes
DICTIONARY_TSV = DATA / "dictionary.tsv"           # written by this script, for review
DB = DATA / "isat.db"

ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
QUERY = """
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX xkos: <http://rdf-vocabulary.ddialliance.org/xkos#>
SELECT ?code ?parent ?label ?core ?add ?exc ?rules (GROUP_CONCAT(DISTINCT ?old; separator=" ") AS ?nace2)
WHERE {
  ?c skos:inScheme <http://data.europa.eu/ux2/nace2.1/nace2.1>; skos:notation ?code;
     skos:prefLabel ?label FILTER(lang(?label) = "en")
  OPTIONAL { ?c skos:broader ?b . ?b skos:notation ?parent }
  OPTIONAL { ?c xkos:coreContentNote ?core FILTER(lang(?core) = "en") }
  OPTIONAL { ?c xkos:additionalContentNote ?add FILTER(lang(?add) = "en") }
  OPTIONAL { ?c xkos:exclusionNote ?exc FILTER(lang(?exc) = "en") }
  OPTIONAL { ?c skos:scopeNote ?rules FILTER(lang(?rules) = "en") }
  OPTIONAL { ?c skos:closeMatch ?m FILTER(STRSTARTS(STR(?m), "http://data.europa.eu/ux2/nace2/"))
             BIND(STRAFTER(STR(?m), "/nace2/") AS ?old) }
}
GROUP BY ?code ?parent ?label ?core ?add ?exc ?rules
"""

SCHEMA = """
CREATE TABLE nodes (
  code TEXT PRIMARY KEY,      -- 'I', '55', '55.1', '55.10', '55.10.0'
  level INTEGER NOT NULL,     -- 1 section, 2 division, 3 group, 4 class, 5 ÍSAT 2025 sub-class
  parent TEXT,
  section TEXT NOT NULL,
  sort INTEGER NOT NULL,      -- order in the official listing
  title_en TEXT NOT NULL,
  title_is TEXT NOT NULL,     -- ÍSAT 2025 title
  title_source TEXT,          -- 'isat2025'
  keywords_is TEXT,           -- extra Icelandic search words and phrases, one per line
  description_is TEXT,        -- ÍSAT 2025 notes: text that isn't a bullet
  includes_is TEXT NOT NULL,  -- JSON list (includes and also-includes)
  excludes_is TEXT NOT NULL,  -- JSON list of {text, refs}
  description_en TEXT,        -- NACE 2.1 notes in English, same structure (a sub-class has its class's)
  includes_en TEXT NOT NULL,
  excludes_en TEXT NOT NULL,
  rules_en TEXT,              -- implementation rules
  nace2 TEXT                  -- matching NACE Rev. 2 codes, space separated
);
CREATE INDEX nodes_parent ON nodes(parent);
CREATE TABLE dictionary (     -- the ÍSAT 2008 word index, mapped to NACE 2.1
  term TEXT NOT NULL,         -- e.g. 'Hundasnyrting'
  isat2008 TEXT NOT NULL,     -- code in ÍSAT 2008, e.g. '96.09.0' (sometimes a group or division)
  nace2 TEXT,                 -- the NACE Rev. 2 code it belongs to, e.g. '96.09'
  codes TEXT,                 -- NACE 2.1 code(s), space separated, main one first; NULL if none
  method TEXT NOT NULL,       -- direct | default | reviewed | none (see build_dictionary)
  isat2025 TEXT               -- ÍSAT 2025 sub-class(es), space separated
);
CREATE INDEX dictionary_codes ON dictionary(codes);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""

CODE = r"(?:[A-U]|\d{2}(?:\.\d{1,2})?)"



CORR_QUERY = """
PREFIX xkos: <http://rdf-vocabulary.ddialliance.org/xkos#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?src (GROUP_CONCAT(DISTINCT ?tgt; separator=" ") AS ?targets) WHERE {
  <http://data.europa.eu/ux2/nace2/NACE2_NACE2.1> xkos:madeOf ?a . ?a xkos:sourceConcept ?s . ?s skos:notation ?src .
  OPTIONAL { ?a xkos:targetConcept ?t . ?t skos:notation ?tgt } }
GROUP BY ?src
"""


def sparql(query):
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query})
    req = urllib.request.Request(url, headers={"Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        rows = json.load(r)["results"]["bindings"]
    return [{k: v["value"] for k, v in row.items()} for row in rows]


def cached(path, query, refresh):
    if refresh or not path.exists():
        DATA.mkdir(exist_ok=True)
        path.write_text(json.dumps(sparql(query), ensure_ascii=False, indent=0))
    return json.loads(path.read_text())


def same_title(a, b):
    norm = lambda t: " ".join(re.sub(r"[^\w\s]", " ", t.lower()).split())
    return norm(a) == norm(b)


def level(code):
    return 1 if code.isalpha() else {2: 2, 4: 3, 5: 4}[len(code)]


def bullets(note):
    """Split a note into (plain text, bullet items), dropping the 'This class includes:' lead-ins."""
    text, items = [], []
    for line in (note or "").splitlines():
        line = line.strip()
        if not line or re.match(r"^This (?:section|division|group|class) (?:also )?(?:includes|excludes)\s*:?$", line):
            continue
        if line.startswith("- "):
            items.append(line[2:].strip())
        elif line.startswith("•") and items:
            items[-1] += "\n" + line.lstrip("• ").strip()  # sub-point of the previous item
        else:
            text.append(line)
    return "\n".join(text), items


IS_HEADING = re.compile(r"^(?:til þess\w* \w+ (?:telst|teljast)(?: einnig| ekki)?(?: starfsemi)?"
                        r"|this \w+ (?:also )?(?:in|ex)cludes)\s*:$", re.I)


def bullets_is(note):
    """Split an ÍSAT 2025 note into (plain text, bullet items), dropping 'Til þessarar greinar telst:'.
    Sub-points are lines starting with '•', or plain lines after an item that ends with ':'.
    A line in lower case after a heading or an item is an item with its dash missing."""
    text, items, sub, in_list = [], [], False, False
    for line in (note or "").splitlines():
        line = line.strip()
        if not line:
            sub = False
            continue
        if IS_HEADING.match(line):
            sub, in_list = False, True
        elif line.startswith("-"):
            items.append(line.lstrip("- ").strip())
            sub, in_list = line.endswith(":"), True
        elif items and (sub or line.startswith("•")):
            items[-1] += "\n" + line.lstrip("• ").strip()
        elif in_list and line[0].islower():
            items.append(line)
            sub = line.endswith(":")
        else:
            text.append(line)
            in_list = False
    return "\n".join(text), items


def exclusion_is(item, known):
    """'hrísgrjónarækt, sjá 01.12' -> text 'hrísgrjónarækt', refs ['01.12'], also on sub-points.
    Ranges ('sjá 46.2–46.9'), wordings like 'viðeigandi grein' and unknown codes stay in the text."""
    # Also 'sjá deild 55', 'sjá flokk 01.1 og 01.2', 'sjá samsvarandi grein í flokki 01.1'.
    pat = rf",?\s*\(?sjá,? (?:[^\d,()]*? )?({CODE}(?:(?:,| og| eða) {CODE})*)\)?\.?$"
    lines, refs = [], []
    for line in item.split("\n"):
        m = re.search(pat, line)
        if m and all(c in known for c in re.findall(CODE, m.group(1))):
            refs += re.findall(CODE, m.group(1))
            line = line[: m.start()].rstrip(" ,;")
        lines.append(line)
    return {"text": "\n".join(lines), "refs": list(dict.fromkeys(refs))}


def read_isat2025():
    """code -> row, sections to sub-classes. A class's notes are on its sub-class ('55.10.0'), and are
    copied to the class too; split classes (01.13 -> 01.13.1, .2, .9) have none."""
    with ISAT2025.open(encoding="utf-8", newline="") as f:
        rows = [r for r in csv.reader(f, delimiter=";") if r]
    out = {}
    for _, code, _, lvl, title, inc, also, exc, _ in rows:
        clean = lambda x: "" if x.strip() == "NULL" else x
        out[code] = {"level": int(lvl), "title": title.strip(), "inc": clean(inc), "also": clean(also), "exc": clean(exc)}
    for code, r in out.items():
        if r["level"] == 5 and code.endswith(".0"):
            out[code[:5]].update({k: r[k] for k in ("inc", "also", "exc")})
    return out


def exclusion(item):
    """'hotels, see 55.10' -> text 'hotels', refs ['55.10']. Refs to divisions/sections stay in the text."""
    m = re.search(rf",?\s*\(?see ({CODE}(?:(?:,| and| or) {CODE})*)\)?\.?$", item)
    if not m:
        return {"text": item, "refs": []}
    return {"text": item[: m.start()].rstrip(" ,;"), "refs": re.findall(CODE, m.group(1))}


def dotted(old):
    """NACE Rev. 2 URIs use '5510'; show it as '55.10'."""
    return f"{old[:2]}.{old[2:]}" if old.isdigit() and len(old) > 2 else old


def strip_code(label, code):
    return label[len(code):].strip() if label.startswith(code) else label


def read_tsv(path):
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "\t" in line and not line.startswith("#"):
                code, value = line.split("\t", 1)
                out[code.strip()] = value.strip()
    return out


def read_tsv_pairs(path):
    if not path.exists():
        return []
    return [tuple(l.split("\t", 1)) for l in path.read_text().splitlines() if "\t" in l and not l.startswith("#")]


def build_dictionary(corr_rows, new_codes):
    """Map every ÍSAT 2008 index term to NACE 2.1.

    direct:   the old code maps to one new code in the official correspondence table
    default:  the old class is split; the term follows the reviewed default for that class
    reviewed: the old class is split; the term has its own reviewed decision
    none:     no NACE 2.1 equivalent (e.g. 99.99.9 'Óþekkt starfsemi', an Icelandic-only code)
    """
    targets = {r["src"]: r.get("targets", "").split() for r in corr_rows}
    defaults, overrides = {}, {}
    for line in INDEX_MAP.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if parts[0].startswith("= "):
            defaults[parts[0][2:].strip()] = parts[1].split()
        else:
            overrides[(parts[0], parts[1])] = parts[2].split()

    out, problems = [], []
    for term, code in read_tsv_pairs(ISAT2008_INDEX):
        old = code[:5] if len(code) == 7 else code  # sub-class -> NACE 2 class; groups etc. as they are
        tg = targets.get(old)
        if (term, old) in overrides:
            new, method = overrides[(term, old)], "reviewed"
        elif old in defaults:
            new, method = defaults[old], "default"
        elif tg and len(tg) == 1:
            new, method = tg, "direct"
        elif not tg:
            new, method = [], "none"
        else:
            problems.append(f"{term} ({code}): split into {' '.join(tg)}, no decision in {INDEX_MAP.name}")
            continue
        problems += [f"{term} ({code}): unknown NACE 2.1 code {c}" for c in new if c not in new_codes]
        out.append((term, code, old, " ".join(new) or None, method))
    unused = set(overrides) - {(t, c[:5] if len(c) == 7 else c) for t, c in read_tsv_pairs(ISAT2008_INDEX)}
    problems += [f"{INDEX_MAP.name}: no index entry '{t}' in {o}" for t, o in sorted(unused)]
    if problems:
        raise SystemExit("Dictionary problems:\n  " + "\n  ".join(problems))
    return out, defaults, targets


def build(rows, corr_rows):
    isat2025 = read_isat2025()
    keywords_is = read_tsv(KEYWORDS_IS)
    old_is = read_tsv(ISAT2008_TITLES)

    by_code = {r["code"]: r for r in rows}

    def section_of(code):
        while level(code) > 1:
            code = by_code[code]["parent"]
        return code

    def sort_key(code):
        r = by_code[code]
        return (section_of(code), "" if level(code) == 1 else code)

    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    nace2_of = {c: [dotted(o) for o in (r.get("nace2") or "").split()] for c, r in by_code.items()}

    dictionary, defaults, targets = build_dictionary(corr_rows, set(by_code))
    missing = sorted(set(by_code) - set(isat2025))
    if missing:
        raise SystemExit(f"{ISAT2025.name} has no entry for: {' '.join(missing)}")
    subs = {}  # class -> its ÍSAT 2025 sub-classes ('55.10' -> ['55.10.0'])
    for c, r in isat2025.items():
        if r["level"] == 5:
            subs.setdefault(c[:5], []).append(c)

    # Search words per class: the dictionary terms, plus the 2008 sub-class titles (mapped the same way).
    # A word from a 2008 sub-class that still exists in ÍSAT 2025 (e.g. 01.13.2) is pinned to it;
    # the other words of a split class go on all its sub-classes.
    extra, pins = {}, {}
    for term, old, _, codes, _ in dictionary:
        for c in (codes or "").split():
            extra.setdefault(c, []).append(term)
            if old in subs.get(c, []):
                pins[(c, term)] = old
    for old, title in old_is.items():
        if len(old) == 7:
            tg = defaults.get(old[:5]) or targets.get(old[:5], [])
            if len(tg) == 1 or old[:5] in defaults:
                extra.setdefault(tg[0], []).append(title)  # main successor only
                if old in subs.get(tg[0], []):
                    pins[(tg[0], title)] = old
    for code, words in keywords_is.items():  # keywords_is.tsv may name a class or a sub-class
        if len(code) == 7:
            for w in words.split():
                extra.setdefault(code[:5], []).append(w)
                pins[(code[:5], w)] = code
        else:
            extra.setdefault(code, []).extend(words.split())

    def notes_is(new):
        desc, inc = bullets_is(new["inc"])
        also_text, also = bullets_is(new["also"])
        exc_text, exc = bullets_is(new["exc"])
        desc = "\n".join(t for t in (desc, also_text, exc_text) if t)
        return (desc or None, json.dumps(inc + also, ensure_ascii=False),
                json.dumps([exclusion_is(e, by_code) for e in exc], ensure_ascii=False))

    sort = 0
    for code in sorted(by_code, key=sort_key):
        r, new = by_code[code], isat2025[code]
        title = strip_code(r["label"], code)
        title_is = new["title"]
        if level(code) == 1:  # sections are in capitals in the sources
            title, title_is = title.capitalize(), title_is.capitalize()
        # Keep the old ÍSAT 2008 name searchable when it differs, but only on the old class's
        # main successor (not on classes that just took over a small part of it).
        for old in nace2_of[code]:
            main = (defaults.get(old) or targets.get(old) or [None])[0]
            if old in old_is and level(code) == 4 and main == code and not same_title(old_is[old], title_is):
                extra.setdefault(code, []).append(old_is[old])
        words = list(dict.fromkeys(extra.get(code, [])))
        desc, inc = bullets(r.get("core"))
        add_text, add = bullets(r.get("add"))
        _, exc = bullets(r.get("exc"))
        desc = "\n".join(t for t in (desc, add_text) if t) or None
        en = (desc, json.dumps(inc + add, ensure_ascii=False), json.dumps([exclusion(e) for e in exc], ensure_ascii=False))
        nace2 = " ".join(map(dotted, (r.get("nace2") or "").split())) or None
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (code, level(code), r.get("parent"), section_of(code), sort, title, title_is, "isat2025",
                    "\n".join(words) or None, *notes_is(new), *en, r.get("rules"), nace2))
        sort += 1
        # The ÍSAT 2025 sub-classes. NACE stops at classes, so the English title and notes are the class's.
        for sub in subs.get(code, []):
            sub_words = [w for w in words if pins.get((code, w), sub) == sub]
            db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (sub, 5, code, section_of(code), sort, title, isat2025[sub]["title"], "isat2025",
                        "\n".join(sub_words) or None, *notes_is(isat2025[sub]), *en, r.get("rules"), nace2))
            sort += 1

    def isat_codes(term, codes):
        out = []
        for c in (codes or "").split():
            out += [pins[(c, term)]] if (c, term) in pins else subs.get(c, [c])  # groups etc. stay
        return " ".join(out) or None

    dictionary = [(*row, isat_codes(row[0], row[3])) for row in dictionary]
    db.executemany("INSERT INTO dictionary VALUES (?,?,?,?,?,?)", dictionary)
    DICTIONARY_TSV.write_text(
        "# ÍSAT 2008 word index mapped to NACE Rev. 2.1 and ÍSAT 2025. Generated by tools/import_nace.py; edit "
        f"{INDEX_MAP.name} instead.\n# term\tisat2008\tnace2\tnace21\tmethod\tisat2025\n"
        + "".join("\t".join(x or "" for x in row) + "\n" for row in dictionary))
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("source", "NACE Rev. 2.1, EU Vocabularies, http://data.europa.eu/ux2/nace2.1"),
        ("note", "Icelandic titles and notes: ÍSAT 2025 (Hagstofa Íslands). English: NACE Rev. 2.1."),
    ])
    db.commit()
    db.close()
    tmp.replace(DB)

    unknown = {c for c in keywords_is if c not in by_code and c not in isat2025}
    if unknown:
        print(f"  keywords_is.tsv has unknown codes: {', '.join(sorted(unknown))}")
    methods = {}
    for row in dictionary:
        methods[row[4]] = methods.get(row[4], 0) + 1
    n_subs = sum(len(v) for v in subs.values())
    print(f"{len(by_code)} entries and {n_subs} ÍSAT 2025 sub-classes -> {DB.relative_to(ROOT)}; "
          f"titles and notes from {ISAT2025.name}")
    print(f"dictionary: {len(dictionary)} terms ({', '.join(f'{k} {v}' for k, v in sorted(methods.items()))}) "
          f"-> {DICTIONARY_TSV.relative_to(ROOT)}")

if __name__ == "__main__":
    refresh = "--refresh" in sys.argv
    build(cached(RAW, QUERY, refresh), cached(CORR_RAW, CORR_QUERY, refresh))
