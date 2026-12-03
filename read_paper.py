import os, argparse
import json
import re
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()

from logging_config import setup_logger
from gpt4o_technical_analyst import sumarize_paper, load_paper
from database import (create_connection, create_table, insert_paper, get_paper,
                      record_paper_failure, record_usages_safely, should_skip_paper)
from formatting import json_to_md
from grab_huggingface import download_pdf, resolve_project_links
from zulip_handler import post_to_zulip, normalize_topic

#
# logger init
#

logger = setup_logger('read_paper.log')

# 論文處理失敗後的最大重試次數，超過即不再嘗試
MAX_RETRY = 3


'''
Utility Functions
'''

def extract_id_from_pdf_link(pdf_link):
    # 嘗試匹配 /NNNN.NNNNN 格式，不限於 .pdf 結尾
    match = re.search(r'/(\d+\.\d+)(?:\.pdf)?(?:\?|$)', pdf_link)
    if match:
        return match.group(1)
    
    # 如果上面的匹配失敗，嘗試匹配最後一個斜槓後的數字（不包括文件擴展名）
    match = re.search(r'/(\d+)(?:\.\w+)?(?:\?|$)', pdf_link)
    return match.group(1) if match else None

def write_md_file(paper_id, md_content):
    # 確保 ./md/ 目錄存在
    os.makedirs('./md', exist_ok=True)
    
    # 生成文件名
    file_name = f"./md/{paper_id}.md"
    
    # 寫入 Markdown 內容到文件
    with open(file_name, 'w', encoding='utf-8') as f:
        f.write(md_content)
    
    logger.info(f"已將 Markdown 內容寫入文件：{file_name}")

    return file_name

def download_pdf_if_not_exists(pdf_link, target_path):
    """下載 PDF（沿用 grab_huggingface.download_pdf 的重試邏輯）。"""
    os.makedirs(os.path.dirname(target_path), exist_ok=True)

    pdf_filename = download_pdf(pdf_link, target_path)
    if not pdf_filename:
        raise RuntimeError(f"PDF 下載失敗: {pdf_link}")
    return pdf_filename

def write_error(information):
    # 確保日誌目錄存在
    log_dir = './log'
    os.makedirs(log_dir, exist_ok=True)
    
    log_file = os.path.join(log_dir, 'error.log')
    
    # 讀取現有的錯誤日誌（如果存在）
    existing_errors = []
    if os.path.exists(log_file):
        with open(log_file, 'r', encoding='utf-8') as f:
            try:
                existing_errors = json.load(f)
            except json.JSONDecodeError:
                # 如果文件不是有效的 JSON，我們將從空列表開始
                existing_errors = []
    
    # 添加時間戳到錯誤信息
    information['timestamp'] = datetime.now().isoformat()
    
    # 將新的錯誤信息添加到現有錯誤列表中
    existing_errors.append(information)
    
    # 將更新後的錯誤列表寫入文件
    with open(log_file, 'w', encoding='utf-8') as f:
        json.dump(existing_errors, f, ensure_ascii=False, indent=2)
    
    logger.info(f"錯誤信息已寫入：{log_file}")

def _remove_broken_pdf(paper):
    """刪除疑似損壞的 PDF，讓下次重試能重新下載。"""
    local_pdf = paper.get('local_pdf', '')
    try:
        if local_pdf and os.path.exists(local_pdf):
            os.remove(local_pdf)
            logger.info(f"已刪除損壞的 PDF 文件: {local_pdf}")
    except OSError as e:
        logger.error(f"無法刪除 PDF 文件 {local_pdf}: {e}")


def _handle_failure(conn, paper, paper_id, error_type, error_msg, remove_pdf=False):
    """記錄失敗到 error.log 與資料庫，讓重試上限能真正生效。"""
    logger.error(f"Paper {paper_id}: {error_msg}")
    write_error({
        "error_type": error_type,
        "message": error_msg,
        "pdf_link": paper.get('pdf_link', 'Unknown'),
        "title": paper.get('title', 'Unknown'),
        "file_path": paper.get('local_pdf', 'Unknown'),
    })
    try:
        record_paper_failure(conn, paper, error_msg)
    except Exception as e:
        logger.error(f"無法記錄失敗狀態 {paper_id}: {type(e).__name__} - {e}")
    if remove_pdf:
        _remove_broken_pdf(paper)


def read_paper(zulip, papers_data):

    with create_connection() as conn:

        create_table(conn)

        md_files = []
        for paper in papers_data:
            logger.info(f"start to read paper: {paper['title']}")

            paper_id = extract_id_from_pdf_link(paper['pdf_link'])

            if not paper_id:
                # 沒有 ID 就無法寫進資料庫，只能記到 error.log
                logger.warning(f"無法從 PDF 連結提取 ID: {paper['pdf_link']}")
                write_error({
                    "message": f"無法從 PDF 連結提取 ID: {paper['pdf_link']}",
                    "pdf_link": paper['pdf_link'],
                    "title": paper['title'],
                })
                continue

            paper['id'] = paper_id

            if should_skip_paper(get_paper(conn, paper_id), paper_id, MAX_RETRY):
                continue

            try:
                pdf_filename = download_pdf_if_not_exists(
                    paper['pdf_link'], f"./paper_pdf/{paper_id}.pdf")
                paper['local_pdf'] = pdf_filename

                _, docs = load_paper(pdf_filename)
                summary_usage = []
                try:
                    llm_res = sumarize_paper(docs, paper['title'], usage_sink=summary_usage)
                finally:
                    # 失敗（例如解析錯誤）時 LLM 費用也已發生，一樣要記錄
                    record_usages_safely(conn, paper_id, 'summary', summary_usage)
                logger.info(json.dumps(llm_res, ensure_ascii=False))
                # 連結只是附加資訊：查不到時 resolve_project_links 回傳 (None, None)，不會拋例外
                project_page, github_repo = resolve_project_links(paper, paper_id)
                md_content = json_to_md(llm_res, paper['pdf_link'],
                                        project_page=project_page, github_repo=github_repo)

                md_file = write_md_file(paper_id, md_content)

                paper['summary'] = json.dumps(llm_res, ensure_ascii=False)
                # 先正規化再存，確保與 Zulip 實際使用的 topic 一致，否則問答查不到論文
                zulip_topic = normalize_topic(llm_res["短標題"])
                if zulip:
                    post_to_zulip(zulip_topic, md_content)
                paper['zulip_topic'] = zulip_topic
                paper['status'] = 'completed'

                insert_paper(conn, paper)

                md_files.append(md_file)
                logger.info(f"Successfully processed paper: {paper_id}")
            except FileNotFoundError as e:
                _handle_failure(conn, paper, paper_id, "FileNotFoundError",
                                f"PDF 文件不存在: {e}")
            except KeyError as e:
                _handle_failure(conn, paper, paper_id, "KeyError",
                                f"缺少必要欄位 {e}")
            except ValueError as e:
                _handle_failure(conn, paper, paper_id, "ValueError",
                                f"資料格式錯誤: {e}", remove_pdf=True)
            except Exception as e:
                logger.exception("Full traceback:")
                _handle_failure(conn, paper, paper_id, type(e).__name__,
                                f"處理論文時發生未預期的錯誤: {type(e).__name__} - {e}",
                                remove_pdf=True)

        logger.info(f'{len(md_files)} papers have been read!!!')

        
if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Fetch daily papers and summarize content.")
    parser.add_argument('--zulip', action=argparse.BooleanOptionalAction, default=True,
                        help='是否發布到 Zulip（使用 --no-zulip 停用）')
    parser.add_argument('--json_file', type=str, help='papers file path', default=None)
    # parser.add_argument('--notify', action='store_true', help='Send analysis report to line notify')        
    # parser.add_argument('--warpcast', action='store_true', help='post analysis report to warpcast')        
    # parser.add_argument('--tickers', type=str, nargs='+', default=['BTCUSD', 'ETHUSD', 'SOLUSD'], help='A list of ticker to fetch and analyze')
    args = parser.parse_args()

    logger.info(f"Start to daily summerized papers")

    if args.json_file:
        # 使用指定的 JSON 檔案
        with open(args.json_file, 'r', encoding='utf-8') as f:
            json_output = json.load(f)

        logger.info(f'從 {args.json_file} 讀取了 {len(json_output)} 篇論文')

        read_paper(args.zulip, json_output)

