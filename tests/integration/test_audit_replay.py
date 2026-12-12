import pytest

from research.audit.replay import rating, score


def test_duplicate_and_line_scoring():
    row = dict(repo="demo", query="who", file="a.py", line=20, hits=[["a.py", 1, 2], ["a.py", 18, 20]])
    assert score([row, row]) == dict(n=1, first=0, top3=1, mrr3=.5)
    with pytest.raises(ValueError):
        score([row, dict(row, line=9)])
    inputs = dict.fromkeys("patches clean checks first top3 rejection impact cycles recall freshness isolation languages performance".split(), 1)
    assert rating(**inputs) == 10
    inputs["checks"] = None
    assert rating(**inputs) is None
