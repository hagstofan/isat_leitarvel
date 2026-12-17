"""Extract titles and the word index from the ÍSAT 2008 PDF (Hagstofa Íslands).

    python tools/extract_isat2008.py path/to/isat2008.pdf

Source: https://hagstofa.is/media/49171/isat2008.pdf (needs pdftotext from poppler-utils).
Writes, keyed by ÍSAT 2008 / NACE Rev. 2 codes:
  data/isat2008_titles.tsv   code<TAB>Icelandic title
  data/isat2008_index.tsv    term<TAB>ÍSAT 2008 code (e.g. 55.10.2)
tools/import_nace.py maps these onto NACE 2.1 codes.
"""

import re
import subprocess
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
CODE = re.compile(r"^(?:[A-U]|\d{2}(?:\.\d{1,2}(?:\.\d)?)?)$")


def text_of(pdf, *args):
    return subprocess.run(["pdftotext", *args, str(pdf), "-"], capture_output=True, text=True, check=True).stdout


def titles(lines):
    """The short code list at the start: lines like '55.1 55.10 55.10.0  Hótel og gistiheimili'."""
    out = {}
    for line in lines:
        if "Atriðisorðaskrá" in line or "Nace" in line or "%" in line:  # skip the comparison tables
            continue
        tokens = line.split()
        codes = []
        while tokens and CODE.match(tokens[0]):
            codes.append(tokens.pop(0))
        title = " ".join(tokens)
        if not codes or not title or "." * 3 in title or ". ." in title:
            continue
        if len(codes) == 1 and codes[0].isalpha():
            if not title.isupper():
                continue
            title = re.sub(r"\s+[\d\s+\-–]+$", "", title).capitalize()  # drop '55 + 56' ranges
        for code in codes:
            out.setdefault(code, title)  # first occurrence wins: the code list comes first
    return out


# Errors in the printed index, corrected here: (term, printed code) -> right code.
CORRECTIONS = {
    ("Nytjajurtir, aðrar en fjölærar, ræktun", "01.2"): "01.1",  # non-perennial is 01.1
    ("Nytjajurtir, fjölærar, ræktun", "01.1"): "01.2",            # perennial is 01.2
}
INDEX_LINE = re.compile(r"^(.*?)\s*(?:\.\s*){2,}\s*(\d{2}(?:\.{1,2}\d{1,2}(?:\.\d)?)?)\s*$")


def index(raw_lines):
    """The alphabetical index, from text in reading order: one entry per line,
    long terms wrapped onto the line above. Codes can be any level (85, 03.1, 45.19, 55.10.1)."""
    out, pending = [], []
    for line in raw_lines:
        s = line.strip()
        if not s or re.fullmatch(r"(\d+\s+)?Atriðisorðaskrá(\s+\d+)?|[A-ZÁÐÉÍÓÚÝÞÆÖ]|\d+", s):  # page headers
            continue
        m = INDEX_LINE.match(s)
        if not m:
            pending.append(s)  # first part of a wrapped term
            continue
        term = re.sub(r"\s+", " ", " ".join(pending + [m.group(1)])).strip(" .")
        code = m.group(2).replace("..", ".")  # 'Umhverfisráðgjöf ... 74..90.0'
        out.append((term, CORRECTIONS.get((term, code), code)))
        pending = []
    assert not pending, pending
    return out


def main(pdf):
    lines = text_of(pdf, "-layout").splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip() == "Atriðisorðaskrá")
    # Stop before the ÍSAT95 -> ÍSAT2008 table: it uses old ÍSAT95 codes (e.g. 15.20 was fish processing).
    table = next(i for i, l in enumerate(lines) if i > 1000 and l.strip().startswith("Samsvörunarskrá"))
    t = {c: v for c, v in titles(lines[:table]).items() if not c.isalpha()}
    # Section titles from the page headers, e.g. 'BÁLKUR I » Rekstur gististaða og veitingarekstur'.
    for line in lines[:start]:
        m = re.search(r"BÁLKUR ([A-U])\s+»\s+(\S.*?)(?:\s+\d+)?\s*$", line)
        if m:
            t.setdefault(m.group(1), m.group(2))
    # The index is the last part of the PDF (from page 353). Read it in reading order, not layout.
    first_page = 1 + text_of(pdf, "-layout").split("\f").index(next(
        p for p in text_of(pdf, "-layout").split("\f") if p.strip().startswith("Atriðisorðaskrá")))
    ix = index(text_of(pdf, "-raw", "-f", str(first_page)).splitlines())
    DATA.mkdir(exist_ok=True)
    head = "# Extracted from ÍSAT 2008, Hagstofa Íslands (https://hagstofa.is/media/49171/isat2008.pdf).\n"
    (DATA / "isat2008_titles.tsv").write_text(head + "".join(f"{c}\t{v}\n" for c, v in t.items()))
    (DATA / "isat2008_index.tsv").write_text(head + "".join(f"{term}\t{c}\n" for term, c in ix))
    print(f"{len(t)} titles, {len(ix)} index entries -> data/isat2008_*.tsv")


if __name__ == "__main__":
    main(sys.argv[1])
