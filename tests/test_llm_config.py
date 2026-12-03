import gpt4o_technical_analyst as analyst
from pricing import LLM_MODEL


def test_llm_uses_gpt_6_luna_with_low_reasoning():
    assert LLM_MODEL == 'gpt-6-luna'
    assert analyst.llm.model_name == 'gpt-6-luna'
    assert analyst.llm.reasoning_effort == 'low'


def test_llm_request_omits_temperature():
    """推理模型可能拒絕 temperature；請求參數中不可出現。"""
    assert 'temperature' not in analyst.llm._default_params
