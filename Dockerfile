FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache

WORKDIR /app

# 先只複製 requirements.txt，程式碼變動時可沿用已安裝套件的 build cache
COPY requirements.txt .
RUN pip install -r requirements.txt

# tiktoken 第一次使用編碼時會連網下載；build 時先下載好，執行時不必連網
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base'); tiktoken.get_encoding('o200k_base')"

# 只有程式碼進 image；資料、log、機密都由 docker-compose.yml 以 volumes 從主機對應進來
COPY *.py ./

CMD ["python", "read_daily_papers.py"]
