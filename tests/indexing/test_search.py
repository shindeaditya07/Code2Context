import pytest

from services.api.indexing import keyword_terms, rrf_fuse


def test_rrf_scores_and_orders_by_summed_reciprocal_rank() -> None:
    fused = dict(rrf_fuse([["a", "b", "c"], ["b", "d"]], k=60))
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused["a"] == pytest.approx(1 / 61)
    order = [k for k, _ in rrf_fuse([["a", "b", "c"], ["b", "d"]], k=60)]
    assert order[0] == "b"  # in both rankers
    assert set(order) == {"a", "b", "c", "d"}


def test_rrf_is_deterministic_and_keeps_first_seen_order_on_ties() -> None:
    first = rrf_fuse([["x", "y"], ["y", "x"]])
    assert first == rrf_fuse([["x", "y"], ["y", "x"]])
    assert [k for k, _ in first] == ["x", "y"]  # equal scores, ranker order decides


def test_rrf_handles_empty_rankers() -> None:
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []
    assert [k for k, _ in rrf_fuse([[], ["a"]])] == ["a"]


def test_keyword_terms_split_like_the_index_and_drop_noise() -> None:
    assert keyword_terms("OrderService.cancel") == ["order", "service", "cancel"]
    assert keyword_terms("what does the shipping_fee do?") == ["shipping", "fee"]
    assert keyword_terms("Order order ORDER") == ["order"]


def test_keyword_terms_are_safe_for_a_tsquery() -> None:
    hostile = "x' | !(& <-> :* ) ; DROP TABLE chunk; --"
    terms = keyword_terms(hostile)
    assert all(t.isalnum() and t == t.lower() for t in terms)
    assert "drop" in terms


def test_a_question_of_only_stop_words_has_no_terms() -> None:
    assert keyword_terms("what is the") == []
    assert keyword_terms("") == []
