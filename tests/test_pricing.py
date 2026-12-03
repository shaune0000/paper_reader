import pytest

from pricing import Usage, compute_cost


def test_llm_cost_with_cached_input():
    # 1M input（其中 400k 命中 cache）+ 1M output
    assert compute_cost('gpt-4o-mini', 1_000_000, 400_000, 1_000_000) == pytest.approx(
        0.6 * 0.15 + 0.4 * 0.075 + 0.60)


def test_embedding_cost():
    assert compute_cost('text-embedding-ada-002', 30_000) == pytest.approx(0.003)


def test_unknown_model_cost_is_none():
    """不認得的模型不可回傳 0，否則帳會默默少算。"""
    assert compute_cost('gpt-9', 100, 0, 100) is None


def test_usage_totals_exclude_double_counting_cached():
    """cached 已包含在 input 內，總 token 不可重複計算。"""
    u = Usage('gpt-4o-mini', input_tokens=100, cached_input_tokens=40, output_tokens=20)

    assert u.total_tokens == 120
    assert u.cost_usd == pytest.approx((60 * 0.15 + 40 * 0.075 + 20 * 0.60) / 1e6)


def test_gpt_6_luna_cost():
    assert compute_cost('gpt-6-luna', 1_000_000, 400_000, 1_000_000) == pytest.approx(
        0.6 * 0.10 + 0.4 * 0.01 + 0.50)


def test_legacy_gpt_4o_mini_still_priced():
    """usage_log 裡的舊紀錄仍要能計價。"""
    assert compute_cost('gpt-4o-mini', 1_000_000) == pytest.approx(0.15)
