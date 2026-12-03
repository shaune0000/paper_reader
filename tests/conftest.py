import os
import sys

# 讓測試能 import 專案根目錄的模組
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# gpt4o_technical_analyst 在 import 時會檢查 OpenAI 環境變數，缺少就 sys.exit。
# 測試從不呼叫真正的 API（LLM 一律以假模型替換），這裡只提供假值讓模組能被 import，
# 即使沒有 .env 也能執行。setdefault 不會覆寫真正的設定。
os.environ.setdefault('OPENAI_API_KEY', 'test-key')
os.environ.setdefault('OPENAI_ORG_ID', 'test-org')
