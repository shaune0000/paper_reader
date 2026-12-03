# 以 Docker Compose 執行服務

日期：2026-12-03　狀態：已核准

## 目的

目前在 server 上用 screen 開 process 執行 `read_daily_papers.py`。改用 Docker container 管理：
程式當掉或主機重開機後會自動重啟，啟動、停止、看 log 也有統一的指令。

## 目標 / 非目標 / 反目標

- 目標：`docker compose up -d` 就能啟動常駐服務；一次性的 `read_paper.py` 也能在容器中執行。
- 非目標
  - 不改程式碼的路徑寫法。
  - 不改資料的位置與結構（使用者決定：延用目前的方式，Docker 只負責跑程式）。
  - 不做 registry 推送，也不做 CI。
- 反目標
  - image 裡不可有 `.env`、`.zuliprc` 等機密，也不可有任何資料檔。
  - 容器內寫出的資料必須落在主機上的原位置；重建容器不可遺失資料。

## 做法比較

| 做法 | 取捨 | 結論 |
|---|---|---|
| volumes 逐一對應現有的檔案與資料夾 | 程式碼與資料結構都不用動；主機上須已有 `papers.db`，否則 Docker 會建成資料夾 | **採用**（使用者決定） |
| 加環境變數，把資料集中到單一資料目錄 | 掛載較單純，但要改程式碼並搬移資料 | 不採用 |

## 設計

- `Dockerfile`
  - 基底 `python:3.12-slim`；`WORKDIR /app`。
  - 先複製 `requirements.txt` 並安裝套件（利用 build cache），再複製程式碼。
  - build 時預先下載 tiktoken 的 `cl100k_base` 與 `o200k_base` 到 image 內的 `TIKTOKEN_CACHE_DIR`，讓執行時不必連網下載。
  - 預設指令：`python read_daily_papers.py`。
- `.dockerignore`：排除以下項目，image 只放程式碼：
  - 機密：`.env`、`.zuliprc`
  - 資料：`*.db`、`paper_pdf/`、`embedding_db/`、`md/`、`log/`、`huggingface_dailypaper/`
  - 其他：`.git`、`venv`、`__pycache__`、`.superpowers`、`.claude`、`tests/`、`docs/`
- `docker-compose.yml`（專案根目錄），單一 service `paper-reader`：
  - `build: .`
  - `restart: unless-stopped`
  - `env_file: .env`
  - `environment: TZ=Asia/Taipei`
  - volumes，容器內路徑與現在相同（`/app/...`）：
    - `./papers.db:/app/papers.db`
    - `./paper_pdf:/app/paper_pdf`
    - `./embedding_db:/app/embedding_db`
    - `./md:/app/md`
    - `./log:/app/log`
    - `./huggingface_dailypaper:/app/huggingface_dailypaper`
    - `./.zuliprc:/app/.zuliprc:ro`
  - 讓 stdout 不經緩衝直接輸出（`PYTHONUNBUFFERED=1`），`docker compose logs` 才看得到即時輸出。
- 一次性執行：`docker compose run --rm paper-reader python read_paper.py --json_file <path>`；JSON 檔要放在掛載的目錄中，容器才讀得到。
- 更新 CLAUDE.md：補上 build、啟動、看 log、更新程式、一次性執行的指令，並註明主機上必須已有 `papers.db`。

## 驗證

- 在本機 `docker compose build` 成功。
- 不在本機啟動真正的服務迴圈：它會抓 HF、呼叫 OpenAI（花錢），還會寫入本機的 `papers.db`。
  改在 scratchpad 的專案副本中驗證：放入假的 `.env`、`.zuliprc` 與空的 `papers.db`，
  用 `docker compose run --rm` 執行檢查腳本，確認以下幾點：
  - 所有模組都能 import
  - 容器內寫入 `papers.db` 與 `log/` 後，主機上的對應檔案確實有變化
  - 在不連網的情況下（`--network none`），tiktoken 兩種編碼都能載入
- image 內沒有 `.env`、`.zuliprc`、`papers.db`。

## 留給實作者

- `docker compose` 指令範例的確切寫法。
