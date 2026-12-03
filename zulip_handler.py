import threading
from database import (create_connection, get_paper_by_zulip_topic,
                      get_paper_summary_usage, record_usages_safely)
from formatting import format_cost_footer
from health import build_status_report, is_authorized_dm, parse_admin_emails
from gpt4o_technical_analyst import get_paper_embedding_db, answer_question
from logging_config import get_logger
import zulip
from datetime import datetime, timezone
import re
import os

logger = get_logger()

# Zulip 伺服器端的 topic 長度上限；超過會被截斷
MAX_TOPIC_LENGTH = 60

# 初始化 Zulip 客戶端
zulip_client = None


def normalize_topic(topic):
    """
    將 topic 正規化成 Zulip 實際會使用的形式。

    Zulip 會把超過 MAX_TOPIC_LENGTH 的 topic 截斷。若資料庫存的是未截斷的版本，
    get_paper_by_zulip_topic() 就永遠比對不到，該篇論文的問答功能會直接失效。
    因此發送前與寫入資料庫前都必須先經過這裡。
    """
    topic = ' '.join((topic or '').split())
    if len(topic) > MAX_TOPIC_LENGTH:
        topic = topic[:MAX_TOPIC_LENGTH].rstrip()
    return topic

try:
    # 從環境變數讀取是否禁用 SSL 驗證（用於自簽名證書）
    insecure_ssl = os.getenv('ZULIP_INSECURE_SSL', 'false').lower() == 'true'

    if insecure_ssl:
        logger.warning('⚠️  SSL verification disabled for Zulip client (ZULIP_INSECURE_SSL=true)')
        logger.warning('⚠️  This is INSECURE and should only be used for development/testing')
        zulip_client = zulip.Client(config_file=".zuliprc", insecure=True)
    else:
        zulip_client = zulip.Client(config_file=".zuliprc")

    logger.info('Zulip client initialized successfully')
except FileNotFoundError:
    logger.error('Zulip config file .zuliprc not found')
except Exception as e:
    logger.error(f'Failed to initialize Zulip client: {type(e).__name__} - {e}')
    logger.error('Hint: If using self-signed SSL certificate, set ZULIP_INSECURE_SSL=true in .env')

def _record_usages(paper_id, operation, usages):
    """連線與寫入都包在保護內：連不上資料庫只會少記紀錄，不會讓已付費的答案送不出去。"""
    if not usages:
        return
    try:
        with create_connection() as conn:
            record_usages_safely(conn, paper_id, operation, usages)
    except Exception as e:
        logger.error(f'Failed to open DB to record {operation} usage for {paper_id}: {type(e).__name__} - {e}')


def answer_with_cost(paper_id, paper_title, question):
    """
    以 RAG 回答問題，記錄 embedding / 問答用量，並在答案後附上費用行。

    順序是刻意的：先記錄新建 embedding 的用量，再查「本篇摘要」的加總，
    第一次提問時剛建好的 embedding 費用才會出現在同一則回覆中。

    Returns:
        str | None: 回覆內容；找不到 embedding db 時回傳 None。
            answer_question 的例外會往外拋（用量已先記錄）。
    """
    embedding_usage = []
    db, _ = get_paper_embedding_db(paper_id, usage_sink=embedding_usage)
    _record_usages(paper_id, 'embedding', embedding_usage)
    if not db:
        return None

    qa_usage = []
    try:
        answer = answer_question(db, question, paper_title, usage_sink=qa_usage)
    finally:
        _record_usages(paper_id, 'qa', qa_usage)

    try:
        with create_connection() as conn:
            summary_usage = get_paper_summary_usage(conn, paper_id)
        return f'{answer}\n\n{format_cost_footer(summary_usage, qa_usage)}'
    except Exception as e:
        # 費用行只是附加資訊，失敗時照樣回答
        logger.error(f'Failed to build cost footer for {paper_id}: {type(e).__name__} - {e}')
        return answer


def handle_private_message(msg, bot_email, admins):
    """
    處理私訊：admin 的一對一私訊回覆狀態報告，其餘一律不回覆。

    非 admin 只記 info log（含 bot 看到的 email）：Zulip 限制 email 可見度時，bot 看到的是
    假 email，管理者可依 log 修正 ADMIN_EMAILS。任何錯誤都不往外拋，避免監聽執行緒崩潰。

    Returns:
        bool: 是否已回覆
    """
    sender_email = msg.get('sender_email')
    if not is_authorized_dm(msg, bot_email, admins):
        logger.info(f'Ignoring private message from {sender_email!r} (not an admin one-to-one DM)')
        return False
    if zulip_client is None:
        logger.warning('Zulip client not available, cannot reply to admin DM')
        return False

    try:
        report = build_status_report()
        zulip_client.send_message({'type': 'private', 'to': [sender_email], 'content': report})
        logger.info(f'Sent status report to admin {sender_email!r}')
        return True
    except Exception as e:
        logger.error(f'Failed to send status report to {sender_email!r}: {type(e).__name__} - {e}')
        return False


def post_to_zulip(topic, content):
    """
    發送訊息到 Zulip stream

    Args:
        topic: 主題名稱
        content: 訊息內容

    Returns:
        發送結果或 None（若客戶端不可用）
    """
    if zulip_client is None:
        logger.warning('Zulip client not available, skipping message post')
        return None

    request = {
        "type": "stream",
        "to": "Paper_Reader",
        "topic": normalize_topic(topic),
        "content": content,
    }

    try:
        result = zulip_client.send_message(request)
        logger.info(f'[zulip] message sent: {result}')
        return result
    except Exception as e:
        logger.error(f'Failed to send message to Zulip: {type(e).__name__} - {e}')
        return None


def handle_zulip_messages():
    """
    啟動 Zulip 訊息處理執行緒
    """
    if zulip_client is None:
        logger.error('Cannot handle Zulip messages: client not initialized')
        return

    last_message_time = datetime.now(timezone.utc)

    try:
        bot_email = zulip_client.email
    except Exception as e:
        logger.error(f'Failed to get bot email: {e}')
        return

    admins = parse_admin_emails(os.getenv('ADMIN_EMAILS'))
    logger.info(f'Admin health check via DM: {len(admins)} admin(s) configured')

    def on_message(msg):
        nonlocal last_message_time

        # 检查消息是否是新的
        message_time = datetime.fromtimestamp(msg['timestamp'], timezone.utc)
        if message_time <= last_message_time:
            return

        # 更新最后处理的消息时间
        last_message_time = message_time

        if msg['type'] == 'private':
            handle_private_message(msg, bot_email, admins)
            return

        if msg['type'] == 'stream':
            content = msg['content']
            sender_email = msg['sender_email']
            stream_name = msg['display_recipient']
            topic = msg['subject']
            message_id = msg['id']  # 获取原始消息的ID
            sender_full_name = msg['sender_full_name']

            # 检查消息是否来自其他用户（不是机器人自己）
            if sender_email == bot_email:
                return

            if stream_name == 'Paper_Reader':
                logger.info(f'got a message: {msg}')
                is_quote_of_bot = '@_**PaperReaderBot' in content or '@**PaperReaderBot**' in content
                if is_quote_of_bot:
                    # 提取新的问题（去除引用部分）
                    match = re.search(r'```quote\n(.*?)\n```\n(.*)', content, re.DOTALL)
                    if match:
                        new_question = match.group(2).strip()
                    else:
                        new_question = content.split('```')[-1].strip()

                    if not new_question:
                        logger.warning(f'{topic}: 無法從訊息中解析出問題，略過')
                        return
                else:
                    logger.info(f'receive a message, but not the question for bot')
                    return
                
                with create_connection() as conn:
                    # 步骤1: 从数据库中查找匹配的论文
                    paper = get_paper_by_zulip_topic(conn, topic)                
                if not paper:
                    response = "抱歉，找不到與此主題相關的論文。"
                    logger.warning(f'{topic}: {response}')
                    return
                else:
                    # 步骤2、3: 取得 embedding db、回答問題並附上費用
                    # 只送出解析後的新問題，避免引用區塊（bot 上一則的完整摘要）汙染檢索
                    paper_title = paper['title']
                    response = answer_with_cost(paper['id'], paper_title, new_question)
                    if response is None:
                        logger.warning(f"{topic}: 無法取得此論文 '{paper_title}' 的embedding db。")
                        return

                # 构造引用回复
                # quoted_content = f"> {content}\n\n{response}"
                # 构造回复内容，包括引用和 @ 标记
                quoted_content = f"@_**{sender_full_name}** 問道：\n```quote\n{new_question}\n```\n\n{response}"

                # 发送引用回复
                try:
                    zulip_client.send_message({
                        "type": "stream",
                        "to": stream_name,
                        "subject": topic,
                        "content": quoted_content,
                        "reply_to": message_id,  # 指定回复的消息ID
                    })
                    logger.info(f'Successfully replied to question in topic: {topic}')
                except Exception as e:
                    logger.error(f'Failed to send reply to Zulip: {type(e).__name__} - {e}')

    def message_handler_wrapper():
        """
        包裝 call_on_each_message 以處理 SSL 和網路錯誤
        """
        import time

        while True:
            try:
                logger.info('Starting Zulip message handler...')
                zulip_client.call_on_each_message(on_message)
            except zulip.UnrecoverableNetworkError as e:
                logger.error(f'Zulip UnrecoverableNetworkError: {e}')
                logger.error('Hint: Check ZULIP_INSECURE_SSL setting if using self-signed certificate')
                logger.info('Retrying in 60 seconds...')
                time.sleep(60)
            except Exception as e:
                logger.error(f'Error in Zulip message handler: {type(e).__name__} - {e}')
                logger.exception('Full traceback:')
                logger.info('Retrying in 60 seconds...')
                time.sleep(60)

    try:
        thread = threading.Thread(target=message_handler_wrapper, daemon=True)
        thread.start()
        logger.info('Zulip message handler thread started successfully')
    except Exception as e:
        logger.error(f'Failed to start Zulip message handler thread: {type(e).__name__} - {e}')
