import json

from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import gpt4o_technical_analyst as analyst

VALID = '```json\n' + json.dumps({"標題": "t", "短標題": "s", "主題": "m", "摘要": ["a"],
                                   "分析": "x", "結論": "y"}, ensure_ascii=False) + '\n```'


class RecordingLLM(GenericFakeChatModel):
    """記下送給模型的完整 prompt。"""
    prompts: list = []

    def _generate(self, messages, *args, **kwargs):
        self.prompts.append('\n'.join(m.content for m in messages))
        return super()._generate(messages, *args, **kwargs)


def _prompt(monkeypatch):
    llm = RecordingLLM(messages=iter([AIMessage(content=VALID)]), prompts=[])
    monkeypatch.setattr(analyst, 'llm', llm)
    monkeypatch.setattr(analyst, 'count_tokens', lambda text: 1)
    analyst.sumarize_paper([Document(page_content='x')], 't')
    return llm.prompts[0]


def test_prompt_pins_field_lengths_to_previous_style(monkeypatch):
    """gpt-6-luna 若無明確篇幅限制會寫得很長，Zulip 上必須點「顯示更多」才看得完。
    限制以 gpt-4o-mini 時期的輸出為準：主題為關鍵詞、摘要 5 點短句、分析與結論各一小段。"""
    prompt = _prompt(monkeypatch)

    assert '3 到 5 個關鍵詞' in prompt
    assert '5 點' in prompt and '每點不超過 35 字' in prompt
    assert '分析' in prompt and '150 字以內' in prompt
    assert '結論' in prompt and '100 字以內' in prompt


def test_prompt_no_longer_asks_for_rich_detail(monkeypatch):
    """「提供正確且豐富的訊息」會把新模型推向冗長輸出。"""
    assert '豐富' not in _prompt(monkeypatch)
