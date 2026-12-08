import struct

import numpy as np
import pytest

from glassine_train import genstats as gs


def writers(seed=1, n=6):
    r = np.random.RandomState(seed)
    out = []
    for _ in range(n):
        out.append(dict(
            loo_c={"a": r.uniform(0.2, 0.6, 40), "b": r.uniform(0.2, 0.6, 5), "q": np.array([0.3])},
            loo_d={"a": r.uniform(0.4, 1.0, 40), "b": r.uniform(0.4, 1.0, 5), "q": np.array([0.7])},
            heights={"a": list(r.uniform(0.8, 1.2, 6)), "q": [1.0] if _ == 0 else []},
            dots=[(0.4 + r.uniform(0, 0.1), r.uniform(-0.1, 0.1), 0.15, r.uniform() < 0.3) for _ in range(5)]))
    return out


def test_pool_and_round_trip(tmp_path):
    ws = writers()
    ents, glob, dots = gs.pool(ws)
    assert set(ents) == {ord("a"), ord("b")} | {ord("q")}
    # "a" has 240 distances: its own statistics; "b" 30 (>= MIN_LETTERS): its own; "q" has no distances: the global ones
    allc = np.concatenate([np.concatenate([w["loo_c"][c] for w in ws]) for c in "abq"])
    assert glob[0] == pytest.approx(allc.mean())
    assert ents[ord("q")][:2] == pytest.approx(glob[:2])
    assert ents[ord("q")][4] == 0.0 and ents[ord("a")][4] > 0.8       # 36 heights of "a"; "q" has one: no height
    p = tmp_path / "g.ghq"
    gs.write_ghq(p, ents, glob, dots)
    e2, g2, d2 = gs.read_ghq(p)
    assert e2 == ents and g2 == pytest.approx(glob) and d2 == pytest.approx(dots)
    assert p.stat().st_size == 80 + 48 * len(ents)


def test_too_few_dots():
    with pytest.raises(ValueError):
        gs.pool_dots([dict(dots=[(0.4, 0, 0.1, True)])])


def test_refuses_other_files(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(b"GHGN" + b"\0" * 100)
    with pytest.raises(ValueError):
        gs.read_ghq(p)
    p.write_bytes(gs.MAGIC + struct.pack("<III", 9, 0, 0) + b"\0" * 64)
    with pytest.raises(ValueError):
        gs.read_ghq(p)
