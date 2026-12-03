import os
import sys

import tiktoken
from langchain_community.callbacks import get_openai_callback
from langchain_community.document_loaders import PyPDFLoader
from langchain_community.vectorstores import FAISS
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_text_splitters import CharacterTextSplitter, TokenTextSplitter
from langchain.output_parsers import StructuredOutputParser, ResponseSchema
from langchain.prompts.chat import (
    ChatPromptTemplate,
    SystemMessagePromptTemplate,
    HumanMessagePromptTemplate,
)

from dotenv import load_dotenv
load_dotenv()

from logging_config import get_logger
from pricing import Usage, LLM_MODEL, EMBEDDING_MODEL

logger = get_logger()

MODEL_NAME = LLM_MODEL

# gpt-4o-mini 的 context window 為 128k；預留輸出與 prompt 本身的空間後，
# 超過此門檻的論文改走 map-reduce 而非一次塞進單一請求。
MAX_CONTEXT_TOKENS = 100_000

# map 階段每個區塊的大小。刻意遠大於 embedding 用的 chunk（1000 字元），
# 否則一篇長論文會被切成上百段，導致 API 呼叫次數與成本失控。
MAP_CHUNK_TOKENS = 24_000


# 驗證必要的環境變數
required_env_vars = ['OPENAI_API_KEY', 'OPENAI_ORG_ID']
missing_vars = [var for var in required_env_vars if var not in os.environ or not os.environ[var]]

if missing_vars:
    error_msg = f'Missing required environment variables: {", ".join(missing_vars)}'
    logger.error(error_msg)
    logger.error('Please create a .env file with the following variables:')
    for var in missing_vars:
        logger.error(f'  {var}=your_{var.lower()}_here')
    sys.exit(1)

OPENAI_API_KEY = os.environ['OPENAI_API_KEY']
OPENAI_ORG_ID = os.environ['OPENAI_ORG_ID']
logger.info('Environment variables loaded successfully')

try:
    # gpt-6-luna 是推理模型：不送 temperature（推理模型可能拒絕），推理強度設為 low，
    # 摘要與問答不需要深度推理，也藉此控制推理 token 的費用（推理 token 以輸出單價計費）
    llm = ChatOpenAI(
        api_key=OPENAI_API_KEY,
        organization=OPENAI_ORG_ID,
        model=MODEL_NAME,
        reasoning_effort='low',
    )
    logger.info('OpenAI client initialized successfully')
except Exception as e:
    logger.error(f'Failed to initialize OpenAI client: {type(e).__name__} - {e}')
    sys.exit(1)


if not os.path.exists('./embedding_db'):
    os.mkdir('./embedding_db')


def _get_embeddings():
    return OpenAIEmbeddings(api_key=OPENAI_API_KEY, organization=OPENAI_ORG_ID)


def count_tokens(text):
    """估算文字的 token 數。"""
    return len(tiktoken.get_encoding("o200k_base").encode(text))


def _embedding_encoding():
    """text-embedding-ada-002 使用的 tokenizer。獨立成函式，方便測試替換（避免下載編碼檔）。"""
    return tiktoken.get_encoding("cl100k_base")


def count_embedding_tokens(texts):
    """計算送去 embedding 的 token 數。OpenAIEmbeddings 不回報用量，只能自己算。"""
    encoding = _embedding_encoding()
    return sum(len(encoding.encode(text)) for text in texts)


def load_paper(pdf_path):
    """
    載入 PDF。

    Returns:
        tuple: (texts, pages)
            texts — 細切的 chunk，供建立向量索引使用
            pages — 未切分的頁面，供摘要使用
    """
    loader = PyPDFLoader(pdf_path)
    pages = loader.load_and_split()
    text_splitter = CharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    texts = text_splitter.split_documents(pages)
    return texts, pages

def create_embeddings_and_db(texts):
    db = FAISS.from_documents(texts, _get_embeddings())
    return db

def save_db(db, path):
    db.save_local(path)

def load_db(path):
    return FAISS.load_local(path, _get_embeddings(), allow_dangerous_deserialization=True)


def _report_llm_usage(cb, usage_sink):
    """把 get_openai_callback 收集到的 LLM 用量交給呼叫端；沒有實際呼叫時不回報。"""
    if usage_sink is None or cb.prompt_tokens + cb.completion_tokens == 0:
        return
    usage_sink.append(Usage(LLM_MODEL, cb.prompt_tokens, cb.prompt_tokens_cached,
                            cb.completion_tokens))


def answer_question(db, question, paper_title, usage_sink=None):
    """
    以 RAG 回答問題。

    Args:
        usage_sink: 可選的 list；會 append 問題 embedding 與 LLM 的 pricing.Usage
            （LLM 呼叫後才出錯時也會 append，因為費用已經發生）
    """
    # 創建系統消息模板
    system_template = """你是一個專門回答有關科學論文問題的AI助手。你的任務是根據標題為《{title}》的論文提供準確且相關的信息。
        如果在給定的上下文中找不到答案，請說‘在文獻中找不到相關的訊息來回答這個問題。以台灣用語, 請始終保持專業和學術的語氣。"""

    system_message_prompt = SystemMessagePromptTemplate.from_template(system_template)

    # 創建人類消息模板
    human_template = "Context: {context}\n\問題: {question}"
    human_message_prompt = HumanMessagePromptTemplate.from_template(human_template)

    # 組合聊天提示模板
    chat_prompt = ChatPromptTemplate.from_messages([system_message_prompt, human_message_prompt])

    # 執行相似性搜索
    docs = db.similarity_search(question)
    if usage_sink is not None:
        # similarity_search 內部會把問題送去 embedding 一次
        usage_sink.append(Usage(EMBEDDING_MODEL, count_embedding_tokens([question])))
    context = "\n\n".join(doc.page_content for doc in docs)

    chain = chat_prompt | llm | StrOutputParser()
    with get_openai_callback() as cb:
        try:
            return chain.invoke({"context": context, "question": question, "title": paper_title})
        finally:
            _report_llm_usage(cb, usage_sink)


MAP_TEMPLATE = """你正在協助摘要一篇很長的科學論文，以下是論文的其中一段。
請以台灣用語條列出這一段的關鍵資訊（研究目的、方法、實驗設定、結果、限制），不要加入段落中沒有的內容。

段落內容：
{chunk}"""


def _condense_long_paper(docs):
    """
    把過長的論文先壓縮成重點，避免單次請求超出 context window。

    以 token 為單位切成大區塊後逐塊摘要（map），再把結果串接交給後續的結構化摘要（reduce）。
    """
    full_text = "\n\n".join(doc.page_content for doc in docs)
    splitter = TokenTextSplitter(
        encoding_name="o200k_base",
        chunk_size=MAP_CHUNK_TOKENS,
        chunk_overlap=200,
    )
    chunks = splitter.split_text(full_text)
    logger.info(f'Paper too long, condensing {len(chunks)} chunks before summarization')

    map_chain = ChatPromptTemplate.from_template(MAP_TEMPLATE) | llm | StrOutputParser()
    partial_summaries = map_chain.batch([{"chunk": chunk} for chunk in chunks])
    return "\n\n".join(partial_summaries)


def sumarize_paper(docs, paper_title, usage_sink=None):
    """
    產生結構化的繁體中文摘要。

    Args:
        docs: load_paper() 回傳的 pages
        paper_title: 論文標題
        usage_sink: 可選的 list；會 append 本次摘要（含 map 階段）的 LLM pricing.Usage。
            解析失敗等例外發生時也會 append，因為 LLM 已經回應、費用已經發生

    Returns:
        dict: 含 標題/短標題/主題/摘要/分析/結論
    """
    response_schemas = [
        ResponseSchema(name="標題", description="文本標題"),
        ResponseSchema(name="短標題", description="40個字元內的短標題"),
        ResponseSchema(name="主題", description="3 到 5 個關鍵詞，以頓號分隔，不要寫成句子"),
        ResponseSchema(name="摘要", description="剛好 5 點，每點不超過 35 字的短句", type="List[string]"),
        ResponseSchema(name="分析", description="一段簡短分析，150 字以內"),
        ResponseSchema(name="結論", description="一段結論或建議，100 字以內"),
    ]
    output_parser = StructuredOutputParser.from_response_schemas(response_schemas)
    format_instructions = output_parser.get_format_instructions()

    system_template = """
        你是一個專業的科學家、文檔分析助手並閱讀了很多論文。
        你的任務是閱讀提供的文本，並以台灣用語生成一個結構化的摘要和分析。
        你能夠精準地分析、列表及總結這篇論文的內容。
        所有的資訊都是基於這篇論文"{title}"的內容而闡述。

        % 回應的語氣:

        - 你的回答應該以積極的語氣給出並固執己見
        - 你的語氣應該嚴肅，帶有一絲機智和諷刺
        - 你的回答淺顯易懂，必要時會舉出列子

        % 回應的規格:

        - 回應簡潔、清晰，只保留最關鍵的資訊
        - 特別注意與標題 "{title}" 相關的內容
        - 不要用表情符號回應

        % 篇幅限制（嚴格遵守，讀者要在聊天室中不展開就能看完）:

        - 主題：3 到 5 個關鍵詞，以頓號分隔，不要寫成句子
        - 摘要：剛好 5 點，每點不超過 35 字，不要列出詳細數據或公式
        - 分析：一段，150 字以內
        - 結論：一段，100 字以內
        - 下方「回應的內容」是思考方向，挑最重要的寫進上述篇幅，不必逐項涵蓋

        % 回應的內容:

        - 列出論文的目的
        - 討論論文方法
        - 分析改進項目或是提出貢獻內容
        - 未來還能夠朝哪個方向前進
        - 提出此篇論文是否存在矛盾論點
        - 結論是否有更值得探索的議題

        % 回應格式:
            {format_instructions}

    """

    system_message_prompt = SystemMessagePromptTemplate.from_template(
        system_template, input_variables=["title", "format_instructions"])

    human_template = "請分析並總結以下文本:\n\n{text}"
    human_message_prompt = HumanMessagePromptTemplate.from_template(human_template)

    chat_prompt = ChatPromptTemplate.from_messages([system_message_prompt, human_message_prompt])

    chain = chat_prompt | llm | StrOutputParser()

    # callback 同時涵蓋 map 階段 batch() 的執行緒池呼叫與最終的結構化摘要
    with get_openai_callback() as cb:
        try:
            paper_text = "\n\n".join(doc.page_content for doc in docs)
            if count_tokens(paper_text) > MAX_CONTEXT_TOKENS:
                paper_text = _condense_long_paper(docs)

            summary = chain.invoke({
                "text": paper_text,
                "title": paper_title,
                "format_instructions": format_instructions,
            })
            return output_parser.parse(summary)
        finally:
            _report_llm_usage(cb, usage_sink)

def get_paper_embedding_db(paper_id, usage_sink=None):
    """
    取得論文的向量資料庫，不存在時從 PDF 建立。

    Args:
        usage_sink: 可選的 list；新建向量庫成功時 append embedding 的 pricing.Usage
            （載入既有向量庫不花錢，不 append）

    Returns:
        tuple: (db, texts)；找不到 PDF 時回傳 (None, None)
    """
    db_path = f"./embedding_db/{paper_id}.db"

    if os.path.exists(db_path):
        logger.info(f"Loading existing vector database for {paper_id}")
        return load_db(db_path), None

    pdf_path = f'./paper_pdf/{paper_id}.pdf'
    if not os.path.exists(pdf_path):
        logger.warning(f"Cannot build vector database, PDF not found: {pdf_path}")
        return None, None

    logger.info(f"Creating new vector database for {paper_id}")
    texts, _ = load_paper(pdf_path)
    db = create_embeddings_and_db(texts)
    if usage_sink is not None:
        usage_sink.append(Usage(EMBEDDING_MODEL,
                                count_embedding_tokens([t.page_content for t in texts])))
    save_db(db, db_path)
    return db, texts
