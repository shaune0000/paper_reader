"""論文摘要的 Markdown 格式化，供 read_daily_papers 與 read_paper 共用。"""


def json_to_md(json_content, pdf_link, link=None, project_page=None, github_repo=None):
    """
    將 LLM 產生的結構化摘要轉成 Zulip 引用格式的 Markdown。

    Args:
        json_content: sumarize_paper() 回傳的 dict，含 標題/主題/摘要/分析/結論
        pdf_link: PDF 連結
        link: Hugging Face 論文頁連結
        project_page: 專案頁連結（來自 HF API 的 projectPage）
        github_repo: 原始碼連結（來自 HF API 的 githubRepo）
        除 pdf_link 外，空值（None 或 ''）的連結都不顯示

    Returns:
        str: Markdown 內容
    """
    candidates = [
        ('huggingface', link),
        ('pdf', pdf_link),
        ('project page', project_page),
        ('github', github_repo),
    ]
    links = ', '.join(f'[{label}]({url})' for label, url in candidates
                      if url or label == 'pdf')

    # LLM 偶爾會把「摘要」回成單一字串而非陣列，兩種都要能處理
    summary_points = json_content["摘要"]
    if isinstance(summary_points, str):
        summary_points = [summary_points]
    abstracts = '\n> - '.join(summary_points)

    return (
        f'> ### {json_content["標題"]}\n'
        f'> {links}\n\n'
        f'>#### 主題: {json_content["主題"]}\n\n'
        f'>#### 摘要: \n> - {abstracts}\n\n'
        f'> {json_content["分析"]}\n\n'
        f'> {json_content["結論"]}\n\n'
    )
