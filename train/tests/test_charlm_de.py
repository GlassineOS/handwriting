import bz2

import pytest

from glassine_train import charlm_de
from glassine_train.text import CHARS

CHARSET = CHARS + "@/&+#%_=$"


def test_word_with_umlaut_is_dropped_whole_and_breaks_the_run():
    segs, toks, nd, _, cd = charlm_de.segments("Das ist wirklich ein schöner Tag heute morgen", CHARSET)
    assert segs == ["Das ist wirklich ein", "Tag heute morgen"]
    assert (toks, nd, cd) == (8, 1, 7)


def test_quotes_dashes_and_underscores_are_mapped():
    segs = charlm_de.segments("„Guten Morgen“ sagte er – laut", CHARSET)[0]
    assert segs == ["'Guten Morgen' sagte er - laut"]


def test_codes_deterministic_and_in_charset():
    c = charlm_de.codes(500, seed=3)
    assert c == charlm_de.codes(500, seed=3)
    assert set("".join(c)) <= set(CHARSET)
    assert any("," in x for x in c) and any("Uhr" in x for x in c)


def test_another_export_is_refused(tmp_path):
    f = tmp_path / charlm_de.SOURCE_NAME
    f.write_bytes(bz2.compress(b"1\tdeu\tHallo Welt\tuser\t\\N\t\\N\n"))
    with pytest.raises(SystemExit):
        charlm_de.read(f)
