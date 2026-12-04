# German character model: sources and licence

<!-- SPDX-License-Identifier: CC0-1.0 -->

**Not to be merged before model 7** (the first release that reads German).

The alphabet is 98 characters: the recognizer's 82, the German letters (a, o, u with umlaut,
the capitals, sharp s), the German quotation marks and the euro sign. A base model that can write
the letters reads German with this model (model 7 does, with 129 characters; it lacks the
guillemets `‹` `›`, which are symbols and don't count); the 82-character models (model 5) can't, and
the recognizer then leaves German out (spec 001 FR-007, `docs/recognizer.md`).

The German character model (`chars.gclm`, `docs/recognizer.md`, Characters) is counted from
the German sentences of the Tatoeba project, not from books as the English one is
(`models/README.md`, "The character model").

| | |
|---|---|
| Text | `deu_sentences_detailed.tsv.bz2`, the German export of https://tatoeba.org (downloads page), 788 134 rows |
| File pinned by | sha256 `23f3016d3bc9acd3acfe84f8aa64bc40e2ba84484ce8d4e59df80b9a714f1755` (a newer export is another file: pin it in `charlm_de.py` and release a new version) |
| Licence of the text | CC BY 2.0 FR (the downloads page: "These files are released under CC BY 2.0 FR."), by the Tatoeba contributors; credit of the author is the one condition (terms of use 6.2, 6.5) |
| Used | 124 666 sentences (about 6 M characters) after dropping duplicates and the stock names Tom, Maria, Mary (664 143 left); sentences with id divisible by 50 are held out for the bits per character |
| Result | counts of character sequences, no text; 98 characters, 1 344 512 bytes, `bcb8892b80ef979dc01b9489da05e3d9f5fd1a3ff46243056e0713c3f5c82232`; 1.97 bits per character on the held-out sentences |

Licence of the model file: **CC BY 2.0 FR, the source's licence**, stated in its `CHARS-LICENSE`
(credit "Tatoeba contributors" with link, date, changes made), and a `CHARS-CONTRIBUTORS` list of the user names of the sentences counted. It is not under the
recognizer's GPL-2.0-or-later (the English model is: its text is public domain).

Making it (`train/`; the export is given, never downloaded by the trainer):

```sh
uv run glassine-train charlm --lang de --version 1 --tatoeba PATH/deu_sentences_detailed.tsv.bz2
```

The same file and commit give the same bytes (`chars.json` holds the numbers and the
source). Words with a character outside the 98 (accents of other languages, symbols) are not
counted: 0.04 % of the words (428 of 973 120), 0.05 % of the characters.

Considered and not used: German Wikipedia (CC BY-SA 4.0 and GFDL: a share-alike model),
Leipzig corpora, OpenSubtitles, OPUS mixes (rights unclear), the Wikipedia-derived Common
Voice files (CC0 by Mozilla's own reading only). The Common Voice user-submitted sentence
collection (CC0) was used as test text only.
