import bz2

import pytest

from glassine_train import charlm_de
from glassine_train.text import CHARS

CHARSET = CHARS + "@/&+#%_=$" + charlm_de.WIDE_EXTRA


def test_alphabet_is_the_wide_98():
    assert len(CHARSET) == 98 and len(set(CHARSET)) == 98
    assert set("äöüßÄÖÜ„“‚‘»«›‹€") <= set(CHARSET)


def test_umlaut_words_are_kept_and_a_word_with_another_accent_is_dropped_whole():
    segs, toks, nd, _, cd = charlm_de.segments("Das ist wirklich ein schöner Tag heute morgen", CHARSET)
    assert segs == ["Das ist wirklich ein schöner Tag heute morgen"]
    assert (toks, nd, cd) == (8, 0, 0)
    segs, toks, nd, _, cd = charlm_de.segments("Das ist wirklich ein kleines Café heute morgen", CHARSET)
    assert segs == ["Das ist wirklich ein kleines", "heute morgen"]
    assert (toks, nd, cd) == (8, 1, 4)


def test_german_quotes_are_kept_and_others_mapped():
    segs = charlm_de.segments("„Guten Morgen“ sagte er – laut, ‚so‘ ”ja” »nein« \"x\" ’s", CHARSET)[0]
    assert segs == ["„Guten Morgen“ sagte er - laut, ‚so‘ “ja“ »nein« 'x' 's"]


def test_codes_deterministic_and_in_charset():
    c = charlm_de.codes(500, seed=3)
    assert c == charlm_de.codes(500, seed=3)
    assert set("".join(c)) <= set(CHARSET)
    assert any("," in x for x in c) and any("Uhr" in x for x in c)
    assert any("€" in x for x in c) and not any("EUR" in x for x in c)
    assert any("EUR" in x for x in charlm_de.codes(500, seed=3, euro=False))


def test_another_export_is_refused(tmp_path):
    f = tmp_path / charlm_de.SOURCE_NAME
    f.write_bytes(bz2.compress(b"1\tdeu\tHallo Welt\tuser\t\\N\t\\N\n"))
    with pytest.raises(SystemExit):
        charlm_de.read(f)
