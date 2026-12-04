"""The German character model, counted from Tatoeba's German sentences.

The recipe of `charlm.py` (order 5, Witten-Bell, min_hist 20, 3 % number and code lines)
on other text: the German sentences of the Tatoeba project (CC BY 2.0 FR, by the Tatoeba
contributors), the export `deu_sentences_detailed.tsv.bz2` of https://tatoeba.org
(downloads page), pinned by the sha256 of the file (SOURCE_SHA256). The English model is
counted from public-domain books; this one is counted from text under a licence with a
credit condition, so it carries that credit and its own licence (LICENSE below, README of
`models/`), never the recognizer's GPL claim.

The alphabet is the 98 characters of WIDE: the recognizer's 82 (`lines.CHARS4`), the German
letters (a, o, u with umlaut, the capitals, sharp s), the German quotation marks and the euro
sign. A recognizer's base model that can write the letters reads German with it (model 7); one
with only the 82 (model 5) cannot, and the recognizer leaves the language out then (spec 001
FR-007, docs/recognizer.md, Several languages): the file is the same either way.

Text rules (recorded with the measurements in the model's `chars.json`):

- NFC, whitespace normalised; exact duplicates dropped; sentences with the stock names
  Tom, Maria, Mary (and their genitives) dropped, as the keyboard's word predictor does
  (they would lead every list);
- sentences whose id is divisible by HELD_ID are held out of the model entirely: they give
  the bits per character in `chars.json`;
- the rest is shuffled (SEED) and used up to CAP characters; four sentences in a row are
  joined into one pseudo-paragraph, so the model sees ". Der" inside running text;
- the model's alphabet is WIDE: the German quotation marks stay (a closing quote ” becomes “),
  other quotes become ', dashes -, `…` ..., `_` and `*` are removed, then a word (a run
  between spaces) with any character outside the alphabet is dropped whole, no
  transliteration (accents of other languages, symbols; the share of tokens and characters
  dropped is in `chars.json`, 0.04 % of the tokens);

`contributors` lists the Tatoeba user names of the sentences counted (the credit names
the author of a sentence, so it is given by name, one per line, with the number of
sentences); a sentence without a user name is counted under `(no user name)`.

Standard library only, as `charlm.py`.
"""

import bz2
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter
from pathlib import Path

from . import charlm as C

# the export the first model was counted from; a newer export is another file (new sha256, new model)
SOURCE_NAME = "deu_sentences_detailed.tsv.bz2"
SOURCE_URL = "https://downloads.tatoeba.org/exports/per_language/deu/deu_sentences_detailed.tsv.bz2"
SOURCE_SHA256 = "23f3016d3bc9acd3acfe84f8aa64bc40e2ba84484ce8d4e59df80b9a714f1755"

HELD_ID = 50  # id % HELD_ID == 0: held out
SEED = 20261203
CAP = 6_000_000  # characters used, before words outside the alphabet are dropped
NAMES = re.compile(r"\b(Tom|Toms|Maria|Marias|Mary|Marys)\b")
# the alphabet: the recognizer's 82 characters (lines.CHARS4), the German letters, the German
# quotation marks (low and high, single and double, guillemets) and the euro sign
WIDE_EXTRA = "äöüßÄÖÜ" + "„“‚‘»«›‹" + "€"
# mapping before the alphabet test (as English: quotes -> ', dashes -> -, _ and * removed;
# the German quotation marks are kept, a closing ” is “)
MAP = {"’": "'", "”": "“", '"': "'", "—": "-", "–": "-", "…": "...", "_": "", "*": ""}

LICENSE = """The character model chars.gclm is derived from German sentences of the Tatoeba project
(https://tatoeba.org) by the Tatoeba contributors, licensed CC BY 2.0 FR
(https://creativecommons.org/licenses/by/2.0/fr/). Source: {name}
(https://downloads.tatoeba.org/exports/per_language/deu/{name}, sha256 {sha}),
downloaded 2026-12-03.

Changes made: the sentences were counted as character sequences and filtered by the
model's 98 characters (words with other characters dropped), some stock-name sentences
were left out, and generated number and code lines were added; the file holds counts only,
no text, and no sentence can be read back from it.

Credit: "Contains statistics of German sentences by the Tatoeba contributors
(https://tatoeba.org), CC BY 2.0 FR." The contributors whose sentences were counted are
listed in CHARS-CONTRIBUTORS.

The model file is offered under CC BY 2.0 FR, the licence of its source, not under the
GPL-2.0-or-later of the recognizer that reads it; it is a data file of its own. Built with
GlassineOS/handwriting train/src/glassine_train/charlm_de.py.
"""


def norm(p: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", p)).strip()


def segments(p: str, charset: str, minlen: int = 12):
    """kept words in runs: a word with a character outside the alphabet is dropped whole and
    breaks the run. Returns (segments, words, words dropped, characters, characters dropped)."""
    q = "".join(MAP.get(c, c) for c in p)
    toks = [t for t in q.split(" ") if t]
    segs, cur, nd, cd = [], [], 0, 0
    for t in toks:
        if all(c in charset for c in t):
            cur.append(t)
        else:
            nd += 1
            cd += len(t)
            if cur:
                segs.append(" ".join(cur))
                cur = []
    if cur:
        segs.append(" ".join(cur))
    segs = [s for s in segs if len(s) >= minlen and not s.isupper()]
    return segs, len(toks), nd, sum(map(len, toks)), cd


def codes(n: int, seed: int = 1, euro: bool = True) -> list[str]:
    """German number and code lines: decimal comma, dates d.m.y, Uhr, EUR or the euro sign, area codes"""
    r = C._Draw(seed)
    num = lambda lo, hi: str(lo + r.below(hi - lo + 1))
    UNITS = ["km", "m", "cm", "mm", "kg", "g", "l", "ml", "h", "min", "s", "kB", "MB", "GB", "qm", "t"]
    UP = C.UPPER
    cur = " €" if euro else " EUR"
    out = []
    for _ in range(n):
        k = r.below(12)
        if k == 0:
            s = num(0, 10 ** (1 + r.below(6)))
        elif k == 1:
            s = num(0, 999) + "," + num(0, 99)
        elif k == 2:
            s = r.pick([num(1, 500) + "," + "%02d" % r.below(100) + cur, num(1, 9) + "." + num(100, 999) + "," + "%02d" % r.below(100)])
        elif k == 3:
            s = "%d:%02d" % (r.below(24), r.below(60)) + r.pick(["", " Uhr", " Uhr"])
        elif k == 4:
            d, m, y = num(1, 28), num(1, 12), num(1900, 2099)
            s = r.pick([f"{d}.{m}.{y}", f"{int(d):02d}.{int(m):02d}.{y}", f"{d}.{m}.{y[2:]}", f"{y}-{int(m):02d}-{int(d):02d}"])
        elif k == 5:
            s = num(1700, 2099)
        elif k == 6:
            s = num(1, 100) + "."
        elif k == 7:
            s = num(1, 999) + r.pick(["", " "]) + r.pick(UNITS)
        elif k == 8:
            area = "0" + num(10, 999)
            s = r.pick([f"({area}) ", area + " ", area + "/", "+49 " + num(10, 999) + " ", ""]) + num(100, 999) + r.pick([" ", "-", ""]) + num(1000, 9999)
        elif k == 9:
            s = r.pick([num(10000, 99999), r.pick(UP) + r.pick(UP) + "-" + r.pick(UP) + r.pick(UP) + " " + num(1, 9999)])
        elif k == 10:
            s = "".join(r.pick(UP) for _ in range(1 + r.below(3))) + r.pick(["-", " "]) + "".join(r.pick(UP) for _ in range(r.below(3))) + r.pick([" ", ""]) + num(1, 9999)
        else:
            s = "".join(r.pick(UP + "0123456789") for _ in range(3 + r.below(6)))
        out.append(s.strip())
    return out


def read(path: Path):
    """[(id, text, user)] of the German rows, after checking the file's sha256"""
    sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if sha != SOURCE_SHA256:
        raise SystemExit(f"{path}: sha256 {sha} differs from charlm_de.SOURCE_SHA256 "
                         f"(another export; a newer file is a new model: pin it here)")
    rows = []
    for ln in bz2.open(path, "rt", encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) >= 4 and f[1] == "deu":
            rows.append((int(f[0]), norm(f[2]), "" if f[3] == "\\N" else f[3]))
    return rows


def build(src: Path, out: Path, order: int = C.ORDER, min_hist: int = C.MIN_HIST, codes_share: float = C.CODES) -> dict:
    """chars.gclm, chars.json, CHARS-LICENSE and CHARS-CONTRIBUTORS in out/ from the pinned export"""
    from .text import CHARS
    charset = CHARS + "@/&+#%_=$" + WIDE_EXTRA  # lines.CHARS4 (the recognizer's 82 characters) and the German ones
    rows = read(src)
    seen, keep = set(), []
    for i, t, u in rows:
        if t in seen or not t or NAMES.search(t):
            continue
        seen.add(t)
        keep.append((i, t, u))
    held = [t for i, t, _ in keep if i % HELD_ID == 0]
    train = [(t, u) for i, t, u in keep if i % HELD_ID != 0]
    random.Random(SEED).shuffle(train)
    tot, sel = 0, []
    for t, u in train:
        if tot >= CAP:
            break
        sel.append((t, u))
        tot += len(t) + 1

    def paras(sents, k=4):
        return [" ".join(sents[i:i + k]) for i in range(0, len(sents), k)]

    tr, te = [], []
    tt = nd = tc = cd = 0
    for p in paras([t for t, _ in sel]):
        segs, a, b, c, d = segments(p, charset)
        tt, nd, tc, cd = tt + a, nd + b, tc + c, cd + d
        tr.extend(segs)
    for p in paras(held):
        te.extend(segments(p, charset)[0])
    nchar = sum(map(len, tr))
    extra, n = [], 0
    for c in codes(int(nchar * codes_share / 6) + 1):
        if n >= nchar * codes_share:
            break
        extra.append(c)
        n += len(c) + 1
    data = C.encode(C.prune(C.count(tr + extra, order), min_hist), charset, order)
    out.mkdir(parents=True, exist_ok=True)
    (out / "chars.gclm").write_bytes(data)
    m = C.Model(data)
    info = {"format": "gclm", "version": C.VERSION, "order": order, "min_hist": min_hist,
            "smoothing": "witten-bell", "charset_symbols": len(charset), "bytes": len(data),
            "contexts": len(m.es) - 1, "successors": len(m.succ), "sha256": hashlib.sha256(data).hexdigest(),
            "segments": len(tr), "characters": nchar, "code_lines": len(extra), "code_characters": n,
            "held_segments": len(te), "held_characters": sum(map(len, te)),
            "held_bits_per_char": round(C.bits_per_char(m, te), 4),
            "tatoeba_rows": len(rows), "after_dedupe_and_name_filter": len(keep),
            "held_sentences": len(held), "train_sentences_used": len(sel), "cap_chars": CAP,
            "tokens": tt, "tokens_dropped": nd, "share_tokens_dropped": round(nd / tt, 4),
            "chars_in_dropped_tokens_share": round(cd / tc, 4),
            "source": {"name": SOURCE_NAME, "url": SOURCE_URL, "sha256": SOURCE_SHA256,
                       "licence": "CC BY 2.0 FR, by the Tatoeba contributors"}}
    (out / "chars.json").write_text(json.dumps(info, indent=1) + "\n")
    (out / "CHARS-LICENSE").write_text(LICENSE.format(name=SOURCE_NAME, sha=SOURCE_SHA256))
    who = Counter(u or "(no user name)" for _, u in sel)
    (out / "CHARS-CONTRIBUTORS").write_text(
        "Tatoeba contributors whose German sentences were counted (user name, sentences), by name:\n"
        + "".join(f"{u}\t{k}\n" for u, k in sorted(who.items(), key=lambda x: x[0].lower())))
    return info


FILES = ["chars.gclm", "chars.json", "CHARS-LICENSE", "CHARS-CONTRIBUTORS"]


def release(src: Path, out: Path, version: int, order: int = C.ORDER, min_hist: int = C.MIN_HIST):
    """glassine-handwriting-chars-de-VERSION.tar.gz (and .sha512) in out/, as charlm.release"""
    from .release import pack
    name = f"glassine-handwriting-chars-de-{version}"
    stage = out / name
    info = build(src, stage, order, min_hist)
    path, sha = pack(stage, name, out, FILES)
    return info, path, sha
