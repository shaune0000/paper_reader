import json
import os
import time
import hashlib
from datetime import date, datetime
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
load_dotenv()

from logging_config import get_logger

logger = get_logger()

HF_PAPERS_URL = "https://huggingface.co/papers"
HF_API_PAPER_URL = "https://huggingface.co/api/papers/{paper_id}"

if not os.path.exists('./huggingface_dailypaper'):
    os.mkdir('./huggingface_dailypaper')

if not os.path.exists('./paper_pdf'):
    os.mkdir('./paper_pdf')

def fetch_huggingface_dailypapers(url = HF_PAPERS_URL):
    """
    從 Hugging Face 抓取每日論文頁面

    Returns:
        tuple: (raw_text, output_file, hash) 或 (None, None, None) 如果失敗
    """
    t = date.today()
    output_file = None
    raw_text = None
    hash = None

    try:
        # Send a GET request to the URL
        response = requests.get(url, timeout=30)

        # Check if the request was successful
        if response.status_code == 200:
            # Get the raw text content
            raw_text = response.text

            hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
            output_file = f"./huggingface_dailypaper/{t}-huggingface_papers-{hash}.txt"
            # Save the raw text to a file
            with open(output_file, 'w', encoding='utf-8') as file:
                file.write(raw_text)

            logger.info(f"Raw text content has been saved to {output_file}")
        else:
            logger.error(f"Failed to retrieve the webpage. Status code: {response.status_code}")

    except requests.exceptions.Timeout:
        logger.error(f"Timeout while fetching {url}")
    except requests.exceptions.RequestException as e:
        logger.error(f"Request error while fetching {url}: {e}")
    except IOError as e:
        logger.error(f"Failed to write file {output_file}: {e}")
    except Exception as e:
        logger.error(f"Unexpected error in fetch_huggingface_dailypapers: {type(e).__name__} - {e}")
        logger.exception("Full traceback:")

    return raw_text, output_file, hash

def download_pdf(url, filename):
    if os.path.exists(filename):
        logger.info(f'pdf已存在: {filename}')
        return filename

    status_code = 0
    retry = 0
    max_retries = 10

    while status_code != 200 and retry < max_retries:
        try:
            response = requests.get(url, timeout=30)
            status_code = response.status_code
            if status_code == 200:
                with open(filename, 'wb') as f:
                    f.write(response.content)
                logger.info(f"Downloaded: {filename}")
                return filename
            else:
                logger.warning(f"Failed to download: {url} with status: {status_code} (attempt {retry + 1}/{max_retries})")
                retry += 1
                if retry < max_retries:
                    time.sleep(1)
        except requests.exceptions.RequestException as e:
            logger.error(f"Download error for {url}: {e} (attempt {retry + 1}/{max_retries})")
            retry += 1
            if retry < max_retries:
                time.sleep(1)

    if status_code != 200:
        logger.error(f"Failed to download {url} after {max_retries} attempts")
        return ''

    return filename

def fetch_paper_metadata(paper_id):
    """
    從 Hugging Face 官方 API 取得單篇論文的完整 metadata。

    網頁本身是 SSR + client hydration 混合，作者清單、摘要、upvotes 多半不在靜態 HTML
    中（實測：作者僅約 3/11 篇可抓、摘要 0/11），因此改由 API 補齊這些欄位。

    Args:
        paper_id: arXiv 論文 ID，例如 "2608.14290"

    Returns:
        dict: API 回傳的 metadata，失敗時回傳 None
    """
    url = HF_API_PAPER_URL.format(paper_id=paper_id)
    try:
        response = requests.get(url, timeout=15)
        if response.status_code == 200:
            return response.json()
        logger.warning(f"HF API returned {response.status_code} for paper {paper_id}")
    except requests.exceptions.RequestException as e:
        logger.warning(f"HF API request failed for paper {paper_id}: {e}")
    except ValueError as e:
        logger.warning(f"HF API returned invalid JSON for paper {paper_id}: {e}")
    return None


def resolve_project_links(paper, paper_id):
    """
    取得論文的 project page 與 GitHub repo 連結，供 read_paper.py 的 JSON 模式使用。

    JSON 條目已帶任一欄位就直接採用；否則向 HF API 補查。連結只是附加資訊，
    查不到或發生任何錯誤都回傳 (None, None)，絕不讓論文處理因此失敗。

    Returns:
        tuple: (project_page, github_repo)
    """
    if 'project_page' in paper or 'github_repo' in paper:
        return paper.get('project_page'), paper.get('github_repo')

    try:
        metadata = fetch_paper_metadata(paper_id)
    except Exception as e:
        logger.warning(f"Failed to resolve project links for paper {paper_id}: {type(e).__name__} - {e}")
        return None, None

    if not isinstance(metadata, dict):
        logger.warning(f"No HF metadata for paper {paper_id}; project links omitted")
        return None, None
    return metadata.get('projectPage'), metadata.get('githubRepo')


def extract_papers_from_html(html_content):
    """
    從每日論文頁面的 HTML 取出論文 ID 與標題。

    只解析 HTML 中最穩定的部分（<article> 內 h3 的 /papers/{id} 連結），其餘欄位
    交由 fetch_paper_metadata() 從 API 取得。

    Returns:
        list[dict]: 每篇含 id / title / link / pdf_link / comments
    """
    soup = BeautifulSoup(html_content, 'html.parser')

    papers = []
    for article in soup.find_all('article'):
        title_elem = article.find('h3')
        if not (title_elem and title_elem.a and title_elem.a.get('href')):
            continue

        link = f"https://huggingface.co{title_elem.a['href']}"
        paper_id = urlparse(link).path.split('/')[-1]
        if not paper_id:
            continue

        # 單篇 API 不提供留言數，只能從頁面取得
        comments_elem = article.find('a', href=lambda x: x and '#community' in x)
        try:
            comments = int(comments_elem.text.strip()) if comments_elem else 0
        except ValueError:
            comments = 0

        papers.append({
            'id': paper_id,
            'title': title_elem.a.text.strip(),
            'link': link,
            'pdf_link': f"https://arxiv.org/pdf/{paper_id}.pdf",
            'comments': comments,
        })

    return papers


def parse_html_to_json(html_content):
    """
    解析每日論文頁面並以 API metadata 補齊各欄位。

    此函式為純解析（不會下載 PDF）；PDF 下載改由呼叫端在實際需要處理該篇論文時觸發。
    """
    soup = BeautifulSoup(html_content, 'html.parser')
    page_title = soup.title.string if soup.title else "Daily Papers - Hugging Face"

    papers = extract_papers_from_html(html_content)
    if not papers:
        logger.error("No papers found in HTML; page structure may have changed")

    published_dates = []
    for paper in papers:
        metadata = fetch_paper_metadata(paper['id'])
        if metadata:
            paper['title'] = metadata.get('title') or paper['title']
            paper['authors'] = [a.get('name') for a in metadata.get('authors', []) if a.get('name')]
            paper['publishedAt'] = metadata.get('submittedOnDailyAt') or metadata.get('publishedAt')
            paper['summary'] = metadata.get('summary')
            paper['upvotes'] = metadata.get('upvotes', 0)
            paper['project_page'] = metadata.get('projectPage')
            paper['github_repo'] = metadata.get('githubRepo')
            if paper['publishedAt']:
                published_dates.append(paper['publishedAt'][:10])
        else:
            # API 不可用時保留 HTML 抓到的最小欄位集，主流程只需要 id/title/link/pdf_link
            logger.warning(f"Falling back to HTML-only metadata for paper {paper['id']}")
            paper.setdefault('authors', [])
            paper.setdefault('publishedAt', None)
            paper.setdefault('summary', None)
            paper.setdefault('upvotes', 0)
            paper.setdefault('comments', 0)
            paper.setdefault('project_page', None)
            paper.setdefault('github_repo', None)

    date = max(published_dates) if published_dates else str(datetime.now().date())

    return {
        "pageTitle": page_title,
        "date": date,
        "papers": papers
    }

def parse_data_to_json(data, hash):
    
    # data 可以是 HTML 字串本身，也可以是存放 HTML 的檔案路徑
    html_content = data
    try:
        with open(data, 'r', encoding='utf-8') as file:
            html_content = file.read()
    except (OSError, ValueError):
        # 不是可開啟的路徑（含字串過長觸發的 ValueError），視為 HTML 內容
        html_content = data

    # 解析HTML并生成JSON
    json_output = parse_html_to_json(html_content)

    t = date.today()    
    output_file = f"./huggingface_dailypaper/{t}-huggingface_papers-{hash}.json"
    json_output['output_file'] = output_file

    # 将JSON写入文件
    with open(output_file, 'w', encoding='utf-8') as file:
        file.write(json.dumps(json_output, ensure_ascii=False, indent=2))

    print("JSON file has been created successfully.")

    return json_output, output_file
    
