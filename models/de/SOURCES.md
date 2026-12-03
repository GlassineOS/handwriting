# German character model: sources and licence

<!-- SPDX-License-Identifier: CC0-1.0 -->

**Not to be merged before model 7** (the first release that reads German).

The German character model (`chars.gclm`, `docs/recognizer.md`, Characters) is counted from
the German sentences of the Tatoeba project, not from books as the English one is
(`models/README.md`, "The character model").

| | |
|---|---|
| Text | `deu_sentences_detailed.tsv.bz2`, the German export of https://tatoeba.org (downloads page), 788 134 rows |
| File pinned by | sha256 `23f3016d3bc9acd3acfe84f8aa64bc40e2ba84484ce8d4e59df80b9a714f1755` (a newer export is another file: pin it in `charlm_de.py` and release a new version) |
| Licence of the text | CC BY 2.0 FR (the downloads page: "These files are released under CC BY 2.0 FR."), by the Tatoeba contributors; credit of the author is the one condition (terms of use 6.2, 6.5) |
| Used | 124 666 sentences (about 6 M characters) after dropping duplicates and the stock names Tom, Maria, Mary; sentences with id divisible by 50 are held out for the bits per character |
| Result | counts of character sequences, no text; 1 107 124 bytes, `11608a92f45d3441ec3f57dd074411a8779805f1d10c519246d1afce605e2718` |

Licence of the model file: **CC BY 2.0 FR, the source's licence**, stated in its `CHARS-LICENSE`
(credit "Tatoeba contributors" with link, date, changes made), and a `CHARS-CONTRIBUTORS` list of the user names of the sentences counted. It is not under the
recognizer's GPL-2.0-or-later (the English model is: its text is public domain).

Making it (`train/`; the export is given, never downloaded by the trainer):

```sh
uv run glassine-train charlm --lang de --version 1 --tatoeba PATH/deu_sentences_detailed.tsv.bz2
```

The same file and commit give the same bytes (`chars.json` holds the numbers and the
source). It reads the recognizer's 82 characters: a word with an umlaut or an eszett is
not counted (7.9 % of the words, 11.2 % of the characters), as the recognizer's alphabet has
none of them.

Considered and not used: German Wikipedia (CC BY-SA 4.0 and GFDL: a share-alike model),
Leipzig corpora, OpenSubtitles, OPUS mixes (rights unclear), the Wikipedia-derived Common
Voice files (CC0 by Mozilla's own reading only). The Common Voice user-submitted sentence
collection (CC0) was used as test text only.
