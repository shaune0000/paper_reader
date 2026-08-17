import os
import sys

# 讓測試能 import 專案根目錄的模組
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# database / formatting / grab_huggingface 都不需要 OpenAI 金鑰，但 gpt4o_technical_analyst
# 會在 import 時檢查環境變數。測試不碰該模組，這裡僅確保匯入路徑正確。
