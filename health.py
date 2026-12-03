"""
Admin 私訊健康檢查：授權判斷、各項檢查與狀態報告。

刻意不 import gpt4o_technical_analyst：那個模組在 import 時會檢查 OpenAI 環境變數並初始化 client，
健康檢查不應該依賴它，OpenAI 的 key 直接讀環境變數。
"""


def parse_admin_emails(raw):
    """
    解析 .env 的 ADMIN_EMAILS（以逗號分隔）。

    Returns:
        frozenset[str]: 去除空白、轉小寫後的 email；未設定或為空時為空集合
    """
    if not raw:
        return frozenset()
    return frozenset(e.strip().lower() for e in raw.split(',') if e.strip())


def is_authorized_dm(msg, bot_email, admins):
    """
    判斷訊息是否為 admin 傳給 bot 的一對一私訊。

    群組私訊即使寄件者是 admin 也拒絕：回覆會被群組內的其他人看到。
    """
    if msg.get('type') != 'private':
        return False
    sender = (msg.get('sender_email') or '').lower()
    if not sender or sender == (bot_email or '').lower():
        return False
    recipients = msg.get('display_recipient') or []
    if len(recipients) != 2:
        return False
    return sender in admins
