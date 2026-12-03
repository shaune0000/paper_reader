import os, argparse
import time, json, random
from dotenv import load_dotenv
load_dotenv()

from logging_config import setup_logger
from grab_huggingface import fetch_huggingface_dailypapers, parse_data_to_json, download_pdf
from gpt4o_technical_analyst import sumarize_paper, load_paper
from database import (create_connection, create_table, insert_paper, get_paper,
                      record_paper_failure, record_usages_safely, should_skip_paper)
from formatting import json_to_md
from zulip_handler import post_to_zulip, handle_zulip_messages, normalize_topic
from health import mark_cycle_done

# 論文處理失敗後的最大重試次數，超過即不再嘗試
MAX_RETRY = 3

#
# logger init
#
logger = setup_logger('daily_papers.log')


'''
Utility Functions
'''

def random_sleep():
    """
    隨機睡眠，從環境變數讀取睡眠時間範圍
    預設：30-60 分鐘
    """
    # 從環境變數讀取，預設 30-60 分鐘（1800-3600 秒）
    min_sleep = int(os.getenv('MIN_SLEEP_SECONDS', '1800'))
    max_sleep = int(os.getenv('MAX_SLEEP_SECONDS', '3600'))

    # 驗證範圍合理性
    if min_sleep < 0 or max_sleep < 0:
        logger.warning(f'Invalid sleep time range ({min_sleep}-{max_sleep}), using default (1800-3600)')
        min_sleep, max_sleep = 1800, 3600
    if min_sleep > max_sleep:
        logger.warning(f'MIN_SLEEP_SECONDS ({min_sleep}) > MAX_SLEEP_SECONDS ({max_sleep}), swapping values')
        min_sleep, max_sleep = max_sleep, min_sleep

    sleep_time = random.randint(min_sleep, max_sleep)
    logger.info(f"Sleeping for {sleep_time} seconds ({sleep_time//60} minutes) before next update.")
    time.sleep(sleep_time)


def _record_failure(conn, paper, paper_id, error_message):
    logger.error(f"Failed to process paper {paper_id}: {error_message}")
    try:
        record_paper_failure(conn, paper, error_message)
    except Exception as e:
        logger.error(f"Additionally failed to record failure for {paper_id}: {type(e).__name__} - {e}")


def update_paper(zulip):
    """
    更新論文：從 Hugging Face 抓取、解析、處理論文

    Args:
        zulip: 是否發送到 Zulip

    Returns:
        bool: 本輪是否成功取得並處理了論文清單（個別論文失敗不影響）。
            抓取或解析失敗時回傳 False，健康檢查的「上一輪更新」才不會掩蓋停擺。
    """
    with create_connection() as conn:

        create_table(conn)

        raw_text, _, hash = fetch_huggingface_dailypapers()

        # 檢查是否成功獲取資料
        if raw_text is None or hash is None:
            logger.error("Failed to fetch data from Hugging Face, skipping this update cycle")
            return False

        try:
            json_output, _ = parse_data_to_json(raw_text, hash)
        except Exception as e:
            logger.error(f"Failed to parse Hugging Face data: {type(e).__name__} - {e}")
            logger.exception("Full traceback:")
            return False

        # 檢查解析結果
        if not json_output or 'papers' not in json_output:
            logger.error("No papers found in parsed data")
            return False

        logger.info(f'update huggingface: {json_output["date"]} with papers: {len(json_output.get("papers", []))}')

        for paper in json_output['papers']:
            paper_id = paper.get('id', 'unknown')

            if should_skip_paper(get_paper(conn, paper_id), paper_id, MAX_RETRY):
                continue

            try:
                # PDF 於此處按需下載：只有真正要處理的論文才下載，
                # 且下載失敗會走進下方的失敗記錄流程而非被靜默略過
                pdf_path = download_pdf(paper['pdf_link'], f"./paper_pdf/{paper_id}.pdf")
                if not pdf_path:
                    raise RuntimeError(f"PDF download failed: {paper['pdf_link']}")
                paper['local_pdf'] = pdf_path

                _, docs = load_paper(pdf_path)
                summary_usage = []
                try:
                    llm_res = sumarize_paper(docs, paper['title'], usage_sink=summary_usage)
                finally:
                    # 失敗（例如解析錯誤）時 LLM 費用也已發生，一樣要記錄
                    record_usages_safely(conn, paper_id, 'summary', summary_usage)
                logger.info(json.dumps(llm_res, ensure_ascii=False))
                res = json_to_md(llm_res, paper['pdf_link'], link=paper['link'],
                                 project_page=paper.get('project_page'),
                                 github_repo=paper.get('github_repo'))

                paper['summary'] = json.dumps(llm_res, ensure_ascii=False)
                # 先正規化再存，確保與 Zulip 實際使用的 topic 一致，否則問答查不到論文
                zulip_topic = normalize_topic(f'{json_output["date"]} {llm_res["短標題"]}')
                if zulip:
                    post_to_zulip(zulip_topic, res)
                paper['zulip_topic'] = zulip_topic
                paper['status'] = 'completed'

                insert_paper(conn, paper)
                logger.info(f"Successfully processed paper: {paper_id}")
            except KeyError as e:
                _record_failure(conn, paper, paper_id, f"Missing required field: {e}")
            except ValueError as e:
                _record_failure(conn, paper, paper_id, f"Invalid data format: {e}")
            except Exception as e:
                logger.exception("Full traceback:")
                _record_failure(conn, paper, paper_id, f"{type(e).__name__} - {e}")

        return True


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Fetch daily papers and summarize content.")
    parser.add_argument('--zulip', action=argparse.BooleanOptionalAction, default=True,
                        help='是否發布到 Zulip（使用 --no-zulip 停用）')
    # parser.add_argument('--notify', action='store_true', help='Send analysis report to line notify')        
    # parser.add_argument('--warpcast', action='store_true', help='post analysis report to warpcast')        
    # parser.add_argument('--tickers', type=str, nargs='+', default=['BTCUSD', 'ETHUSD', 'SOLUSD'], help='A list of ticker to fetch and analyze')
    args = parser.parse_args()

    logger.info(f"Start to daily summerized papers")

    if args.zulip:
        logger.info('enable zulip message handler')
        handle_zulip_messages()

    while True:
        try:
            if update_paper(args.zulip):
                mark_cycle_done()
                logger.info('Update cycle completed successfully')
        except KeyboardInterrupt:
            logger.info("Received keyboard interrupt, shutting down gracefully...")
            break
        except Exception as e:
            logger.error(f"Error in update cycle: {type(e).__name__} - {e}")
            logger.exception("Full traceback:")
            logger.info("Continuing to next update cycle after error...")

        logger.info('Sleeping for next update')
        try:
            random_sleep()
        except Exception as e:
            logger.error(f"Error during sleep: {type(e).__name__} - {e}")
            logger.info("Using default sleep time...")
            time.sleep(1800)  # 預設 30 分鐘

