"""集中管理日誌設定。

各模組原本各自呼叫 logging.getLogger()，但只有 read_daily_papers 會加上 handler，
導致 read_paper 執行時所有模組的日誌全部消失。統一由這裡提供 logger 名稱與設定。
"""

import logging
import os
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

LOGGER_NAME = "Huggingface daily papers"

LOG_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'log')


def get_logger():
    """取得共用 logger（不設定 handler，供各模組匯入使用）。"""
    return logging.getLogger(LOGGER_NAME)


def setup_logger(log_filename='daily_papers.log', level=logging.INFO):
    """
    設定共用 logger 的 handler，供進入點在啟動時呼叫一次。

    Args:
        log_filename: log 檔名（放在 ./log/ 下，每日輪替）
        level: 日誌等級

    Returns:
        logging.Logger
    """
    Path(LOG_DIR).mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)

    # 清除現有的 handlers（避免重複）
    if logger.handlers:
        logger.handlers.clear()

    formatter = logging.Formatter('%(asctime)s|%(name)s|%(levelname)s|%(message)s')

    file_handler = TimedRotatingFileHandler(os.path.join(LOG_DIR, log_filename),
                                            when='midnight', interval=1)
    file_handler.setLevel(level)
    file_handler.suffix = "%Y%m%d"
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    return logger
