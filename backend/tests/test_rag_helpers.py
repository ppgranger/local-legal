from rag import _vec


def test_vec_format():
    assert _vec([0.1, 0.2, 0.3]) == "[0.1,0.2,0.3]"


def test_vec_casts_ints_to_float():
    assert _vec([1, 2]) == "[1.0,2.0]"


def test_vec_empty():
    assert _vec([]) == "[]"
