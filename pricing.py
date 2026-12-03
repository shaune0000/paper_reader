"""OpenAI 單價表與 token 用量模型，供費用記錄（usage_log）與 bot 回覆的費用行使用。"""

from dataclasses import dataclass

from logging_config import get_logger

logger = get_logger()

LLM_MODEL = 'gpt-6-luna'
EMBEDDING_MODEL = 'text-embedding-ada-002'

# USD / 1M tokens。牌價日期：2026-12-03，來源 https://openai.com/api/pricing/
# OpenAI 調價時需人工更新；不在表中的模型會被記為「費用未知」而非 0。
PRICES = {
    'gpt-6-luna': {'input': 0.10, 'cached_input': 0.01, 'output': 0.50},
    # 2027-01-14 下架；保留單價以便 usage_log 中的舊紀錄仍能計價
    'gpt-4o-mini': {'input': 0.15, 'cached_input': 0.075, 'output': 0.60},
    'text-embedding-ada-002': {'input': 0.10},
}


def compute_cost(model, input_tokens, cached_input_tokens=0, output_tokens=0):
    """
    依單價表計算費用（USD）。

    cached_input_tokens 是 input_tokens 的一部分（命中 prompt cache 的部分），以 cached 單價計。

    Returns:
        float | None: 費用；模型不在單價表時回傳 None
    """
    price = PRICES.get(model)
    if price is None:
        logger.warning(f"No price for model {model!r}; cost recorded as unknown")
        return None

    input_price = price['input']
    cached_price = price.get('cached_input', input_price)
    output_price = price.get('output', 0.0)
    uncached = input_tokens - cached_input_tokens
    return (uncached * input_price
            + cached_input_tokens * cached_price
            + output_tokens * output_price) / 1_000_000


@dataclass
class Usage:
    """一次 OpenAI 操作的 token 用量。"""
    model: str
    input_tokens: int
    cached_input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self):
        # cached 已包含在 input 內，不重複計算
        return self.input_tokens + self.output_tokens

    @property
    def cost_usd(self):
        return compute_cost(self.model, self.input_tokens,
                            self.cached_input_tokens, self.output_tokens)
