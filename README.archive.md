# This submission: personal assistant memory

Design: [MEMORY.md](MEMORY.md). Decisions and test results: [TRD.md](TRD.md). The organizers' kit
guide follows below.

## Run

```bash
cp .env.example .env     # set OPENAI_API_KEY (and OPENAI_BASE_URL if not OpenRouter)
docker compose -f docker-compose.yml -f compose.extra.yml up --build
curl http://localhost:8000/health
```

`compose.extra.yml` adds PostgreSQL; without it the service has no database. `build.sh` downloads
the embedding model at build time, and the containers need no internet apart from the model gateway
and the mock world. `POST /reset` wipes memory.

## Score locally

```bash
python3 -m world.server --port 8800
python3 -m harness.proxy --port 8787          # needs OPENROUTER_API_KEY
OPENAI_BASE_URL=http://host.docker.internal:8787/v1 OPENAI_API_KEY=proxy \
  docker compose -f docker-compose.yml -f compose.extra.yml up --build -d
python3 -m harness.run --system http://localhost:8000 --data data/dev/persona_a \
  --world http://localhost:8800/t/me --world-public http://host.docker.internal:8800/t/me \
  --judge llm --proxy http://localhost:8787 --out runs/try
```

Or run everything in Docker (service, database, mock world) with one command. It wipes memory:

```bash
./run_jobs.sh                  # offline judge; report in runs/jobs/summary.md
./run_jobs.sh --judge llm      # needs OPENROUTER_API_KEY
```

This does not go through the local gateway, so call and token budgets are not enforced; use the
commands above for that.

## Test page

A local React page for calling the five endpoints: [frontend/README.md](frontend/README.md). It is not
part of the service. Its libraries (React, Vite, Tailwind CSS, shadcn, Base UI) are listed in
`frontend/package.json`.

## Tests

Model calls are faked; a real PostgreSQL and the local embedding model are used.

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt pytest
docker run -d --name memdev-pg -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=memory -e POSTGRES_DB=memtest pgvector/pgvector:pg17
export DATABASE_URL=postgresql+psycopg://postgres:memory@127.0.0.1:55432/memtest MODEL_DIR=$PWD/.venv/models PYTHONPATH=.
.venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('nomic-ai/nomic-embed-text-v1.5-Q', cache_dir='$MODEL_DIR')"
python3 -m world.server --port 8803 --persona data/dev/persona_a --date 2026-11-10 &   # for test_agent.py
for t in test_ingest.py test_answer.py test_agent.py; do .venv/bin/python -m pytest -q $t; done
```

The tests truncate the database they are pointed at, so run the files one at a time.

## Models, APIs and services

| What | Used for |
|---|---|
| `deepseek/deepseek-v4.1-flash` | Every model call at runtime, through `OPENAI_BASE_URL` |
| `nomic-ai/nomic-embed-text-v1.5-Q` (ONNX, via `fastembed`) | Local embeddings |
| OpenAI-compatible Chat Completions API | The event gateway (OpenRouter in development) |
| Mock world over MCP (Streamable HTTP) | Tools during `/act` |
| Hugging Face | Model download at image build time only |
| `z-ai/glm-5.3` | Local scoring only (the harness's default judge) |

Images: `python:3.12-slim`, `pgvector/pgvector:pg17` (PostgreSQL with pgvector).

## Open-source libraries

Direct: `pydantic`, `json-repair`, `SQLAlchemy`, `alembic`, `psycopg`, `pgvector`, `langgraph`,
`langchain-openai`, `httpx`, `fastembed`, `bm25s`, `PyStemmer`. Development: `pytest`, `uv`.

<details><summary>Every package in the image</summary>

alembic 1.20.1, annotated-types 0.8.0, anyio 4.16.0, bm25s 0.3.17, certifi 2026.11.20,
charset-normalizer 3.5.3, click 8.5.1, distro 1.9.0, fastembed 0.9.1, filelock 4.3.2,
flatbuffers 25.12.19, fsspec 2026.9.0, h11 0.16.0, hf-xet 1.8.0, httpcore 1.0.9, httpcore2 2.16.2,
httpx 0.29.0, httpx2 2.16.2, huggingface_hub 1.33.0, idna 3.20, jiter 0.19.0, json_repair 0.64.9,
jsonpatch 1.48, jsonpointer 3.12, langchain-core 1.8.5, langchain-openai 1.8.5,
langchain-protocol 0.0.22, langgraph 1.2.24, langgraph-checkpoint 4.3.2, langgraph-prebuilt 1.1.3,
langgraph-sdk 0.4.14, langsmith 0.16.2 (installed as a dependency; tracing is not configured),
loguru 0.7.3, Mako 1.4.3, MarkupSafe 3.0.4, mmh3 5.3.1, numpy 2.5.5, onnxruntime 1.32.0,
openai 3.60.0, orjson 3.13.0, ormsgpack 1.13.1, packaging 26.4, pgvector 0.5.1, pillow 13.0.0,
psycopg 3.3.9, psycopg-binary 3.3.9, py_rust_stemmers 0.1.8, pydantic 2.14.4, pydantic_core 2.50.5,
PyStemmer 3.1.0, PyYAML 6.0.4, regex 2026.11.25, requests 2.34.2, requests-toolbelt 1.0.0,
sniffio 1.3.1, SQLAlchemy 2.1.9, tenacity 9.2.1, tiktoken 0.14.0, tokenizers 0.23.3, tqdm 4.70.1,
truststore 0.10.5, typing_extensions 4.16.0, typing-inspection 0.4.5, urllib3 2.8.0,
uuid_utils 0.20.0, websockets 17.4, xxhash 4.1.0, zstandard 0.25.0

</details>

---

# Tipstat Memory Hack 2026 - participant kit

Build the long-term memory of a personal assistant. **What** you are building is in
[PROBLEM.md](PROBLEM.md); the exact API is in [SPEC.md](SPEC.md); the rules and scoring are in
[RULES.md](RULES.md). This page gets your laptop ready, step by step.

Commands are given for **macOS** (Terminal) and **Windows** (PowerShell). Run them in order;
each step ends with a check so you know it worked.

---

## 1. Install the prerequisites

You need: **Git**, **Python 3.10+**, **Docker Desktop**, a **GitHub account**, and the AI
coding tool you plan to use, logged in.

**macOS** (with [Homebrew](https://brew.sh)):

```bash
brew install git python@3.12
brew install --cask docker          # then open Docker Desktop once and let it finish starting
```

**Windows** (PowerShell):

```powershell
winget install Git.Git
winget install Python.Python.3.12
winget install Docker.DockerDesktop # then open Docker Desktop once; it may ask to enable WSL 2 and restart
```

Close and reopen your terminal, then check:

| | macOS | Windows |
|---|---|---|
| Python | `python3 --version` (3.10 or newer) | `python --version` (3.10 or newer) |
| Git | `git --version` | `git --version` |
| Docker | `docker compose version` | `docker compose version` |

> On Windows, if `python` opens the Microsoft Store, use `py` instead of `python` everywhere below.

In Docker Desktop > Settings > Resources, give Docker **at least 4 CPUs and 8 GB of memory**.

---

## 2. Create your repository from this template

1. On this repository's GitHub page, click **Use this template** > **Create a new repository**.
2. Owner: your own account. Name: anything (e.g. `memory-hack-<yourname>`). Visibility: **Public**.
3. Clone it:

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
```

(Same commands on Windows.) This folder is your **project folder** for the whole day. Keep all
your work in it.

**Check:** `git log --oneline` shows one commit, created today.

---

## 3. Set up Hawk Eye (before you write any code)

Hawk Eye is the small activity tracker every participant runs. It reads the conversation history
your AI coding tools already save, **for this project folder only**, after you agree, and sends it
to the organizers signed and tamper-evident. It installs nothing into your tools and changes none
of their files. Nothing from before you set it up is ever collected, so **set it up before you
start working**.

You need the **invitation code** from your Hawk Eye email. It works once.

**macOS** - pick the file for your chip (Apple menu > About This Mac: "Apple M…" = `arm64`, "Intel" = `amd64`):

```bash
mkdir -p ~/hawk-eye && cd ~/hawk-eye
curl -fLO https://hawk-eye.tipstat.com/releases/hawk-eye-collector-darwin-arm64     # Intel: ...-darwin-amd64
curl -fsSL https://hawk-eye.tipstat.com/releases/SHA256SUMS | grep darwin-arm64      # published checksum
shasum -a 256 hawk-eye-collector-darwin-arm64                                        # must print the SAME value
mv hawk-eye-collector-darwin-arm64 hawk-eye-collector && chmod +x hawk-eye-collector
./hawk-eye-collector
```

**Windows** (PowerShell):

```powershell
mkdir $HOME\hawk-eye -Force; cd $HOME\hawk-eye
Invoke-WebRequest https://hawk-eye.tipstat.com/releases/hawk-eye-collector.exe -OutFile hawk-eye-collector.exe
(Invoke-WebRequest https://hawk-eye.tipstat.com/releases/SHA256SUMS).Content -split "`n" | Select-String "\.exe"
(Get-FileHash .\hawk-eye-collector.exe -Algorithm SHA256).Hash.ToLower()          # must print the SAME value
.\hawk-eye-collector.exe
```

The program is not code-signed, so macOS or Windows may warn you. **Only run it if the two
checksums match.** On Windows SmartScreen, choose *More info* > *Run anyway*. On macOS, a file
downloaded with a browser instead of `curl` needs `xattr -d com.apple.quarantine hawk-eye-collector` first.

It then asks you, in order:

1. your **invitation code**;
2. your **project folder** - the repository you cloned in step 2 (not your home folder);
3. to read the notice and type **`I AGREE`**.

It switches on every supported AI tool and starts collecting in the background; you can close the
window. Now open your AI coding tool **inside your project folder**, send it one message, and check:

```bash
./hawk-eye-collector verify      # Windows: .\hawk-eye-collector.exe verify
```

**Check:** it reports **READY**, and `status` shows your prompt arriving. If not, find an organizer.

Supported tools: **Claude Code, Codex CLI, OpenCode, Gemini CLI, GitHub Copilot CLI, Cline CLI**
(Aider: typed prompts only). Cursor and web chats are not read automatically - use a supported
tool. Useful later: `status`, `stop`, `start` (it does not restart by itself after a reboot), and
`submit` (step 9).

---

## 4. Set your coding tool to an allowed model

Coding models are limited so the competition is fair (RULES.md section 4):

- **Allowed:** Claude Sonnet and Haiku; GPT Luna and Terra (use these in Codex) and `-mini` / `-nano`;
  Gemini Flash; open models (DeepSeek, Qwen, Llama, Mistral/Codestral, Kimi, GLM).
- **Not allowed:** Claude Opus and Fable, GPT Sol and Astra, o-series, Gemini Pro, Grok 4+.
  Codex may select Sol by default - change it first.

Set the model explicitly now - tools on "auto" or a default plan can pick a top-tier one. Hawk Eye
records which model wrote every reply. And remember: **the memory design must be yours** - the AI
writes code, you make the design decisions.

---

## 5. Add your API key

At kickoff you get one API key. It is for your **system's** runtime model calls
(`deepseek/deepseek-v4.1-flash`), not for your coding tool.

```bash
cp .env.example .env            # Windows: copy .env.example .env
```

Open `.env` in an editor and paste the key after `OPENAI_API_KEY=`. `.env` is git-ignored: never
commit it.

---

## 6. Check your machine

```bash
python3 scripts/smoke_test.py   # Windows: python scripts\smoke_test.py
```

It starts a local mock world, checks its tools over plain HTTP and MCP, checks the LLM gateway's
rules, and runs the starter through the whole evaluation harness. **Check:** `ALL PASSED`. The
starter scores about 0 - `memory.py` is empty on purpose.

---

## 7. The development loop

Three terminals, all in your project folder (Windows: `python` instead of `python3`).

**A - the mock world** (Slack, calendar, email, docs, tasks, reminders, contacts for the practice
persona, over MCP and plain HTTP):

```bash
python3 -m world.server --port 8800 --persona data/dev/persona_a --date 2026-11-03
```

**B - your system** (serves `memory.py` on port 8000; reads `.env`):

```bash
python3 server.py
```

**C - the evaluation harness**, the same one we score you with:

```bash
python3 hello_world.py http://localhost:8800          # once: lists the tools, calls one
python3 -m harness.run --system http://localhost:8000 --data data/dev/persona_a \
    --world auto --judge offline --out runs/try1
```

(On Windows PowerShell, put the `harness.run` command on one line.) Read `runs/try1/summary.md`:
your score, every miss, every failed check. Build `memory.py` and your `/act` agent, run again,
repeat. `--world auto` starts a private mock world for each run, so terminal A is only needed when
you want to explore the tools yourself.

`--judge offline` is a crude keyword judge that needs no key. `--judge llm` uses the real LLM judge
(set `JUDGE_MODEL` and `OPENROUTER_API_KEY` in `.env`; it spends from your key).

**Optional - be held to the real budgets locally.** The gateway we evaluate through is included:

```bash
python3 -m harness.proxy --port 8787          # needs OPENROUTER_API_KEY=<your key> in .env
# run your system with OPENAI_BASE_URL=http://localhost:8787/v1 (PowerShell first:
#   $env:OPENAI_BASE_URL="http://localhost:8787/v1"), then add to harness.run:
#   --proxy http://localhost:8787
```

It enforces the 8,000 input cap (counted over everything the model reads, tool schemas included) and
the per-message, per-question and per-job budgets from RULES.md.

---

## Use any language or framework

Your choice. The harness only sees your HTTP API on port 8000, so the language, the framework and
the storage are all yours: plain Python, LangChain / LangGraph, Google ADK, the OpenAI Agents SDK,
LlamaIndex, Pydantic AI, TypeScript, Go... (Finished memory *products* are the one exception -
RULES.md section 6.) The setups below were tested end to end against our gateway and mock world.

**The model.** Point any OpenAI-compatible client at `OPENAI_BASE_URL` with `OPENAI_API_KEY`,
model `deepseek/deepseek-v4.1-flash`, using **Chat Completions**:

```python
import os
BASE, KEY, MODEL = os.environ["OPENAI_BASE_URL"], os.environ["OPENAI_API_KEY"], os.environ["MODEL"]

# OpenAI SDK
from openai import OpenAI
client = OpenAI(base_url=BASE, api_key=KEY)

# LangChain / LangGraph
from langchain_openai import ChatOpenAI
llm = ChatOpenAI(model=MODEL, base_url=BASE, api_key=KEY)

# LiteLLM, and Google ADK through it (ADK's default Gemini route is unreachable at evaluation)
from google.adk.models.lite_llm import LiteLlm
model = LiteLlm(model=f"openai/{MODEL}", api_base=BASE, api_key=KEY)

# OpenAI Agents SDK: pass a Chat Completions model object (a bare "deepseek/..." name is read
# as a provider prefix), and switch tracing off (it would try to reach OpenAI)
from openai import AsyncOpenAI
from agents import OpenAIChatCompletionsModel, set_tracing_disabled
model = OpenAIChatCompletionsModel(model=MODEL, openai_client=AsyncOpenAI(base_url=BASE, api_key=KEY))
set_tracing_disabled(True)
```

**The tools.** In `/act` you get `mcp_url` and `tools_url`. Use MCP with your framework's client -
tested: `langchain-mcp-adapters` (`MultiServerMCPClient`, transport `streamable_http`), ADK's
`McpToolset` with `StreamableHTTPConnectionParams`, the Agents SDK's `MCPServerStreamableHttp` - or
plain HTTP (`GET {tools_url}?apps=slack,calendar` for OpenAI-format schemas). Load only the tools a
job needs: every schema counts against your 8,000 per-call cap.

**Gotchas:**
- No Responses API (`/v1/responses`), no remote embeddings: run embedding models locally.
- The container is offline at evaluation: switch off anything that phones home - LangSmith
  tracing, Agents SDK tracing, LiteLLM's model-price download (`LITELLM_LOCAL_MODEL_COST_MAP=True`).
- The gateway drops request fields it doesn't forward and refuses `models`, `plugins`, `provider`,
  `transforms`, `prompt` and `functions` - use `tools`. Handle HTTP 413 (over 8,000) and 429 (budget).

---

## 8. Check it runs the way we will run it

```bash
docker compose up --build -d                                  # your stack on port 8000, in the background
python3 scripts/check_submission.py . --live http://localhost:8000
```

- Put your Python dependencies in `requirements.txt` and system packages in `apt-packages.txt`.
- Download embedding/reranker models in **`build.sh`** (create it): it runs once at build time
  with internet; at evaluation the container is **offline**.
- Extra services (Qdrant, Postgres...) go in `compose.extra.yml`, along with any `depends_on` or extra
  environment for the `memory` service. Docker does not load that file by itself; if you have one, run
  `docker compose -f docker-compose.yml -f compose.extra.yml up --build` (we run it that way).
- **Do not edit** `Dockerfile` or `docker-compose.yml`.

**Check:** the checker reports no FAIL (the `prompt_history` check passes once you add your
sessions). Build it early - a first build at 16:30 is how people lose.

---

## 9. Submit (by 17:00)

1. Fill in `MEMORY.md` (your design, about a page) and add your coding-assistant sessions to
   `prompt_history/` (see the README inside it). In `README.md`, add a short section saying how to run
   your project and every library, public API and model you used.
2. Commit and push.
3. Run `./hawk-eye-collector submit` from your project folder (Windows: `.\hawk-eye-collector.exe submit`).
4. Fill in the **submission form** (link shared at kickoff) with your repo URL and your final
   commit: `git rev-parse HEAD`.

Leave Hawk Eye running until it says collection has stopped. After the event:
`hawk-eye-collector uninstall`, then delete the file.

---

## What's in this repository

| Path | What | Yours to edit? |
|---|---|---|
| `memory.py` | Your memory system (empty on purpose) | yes - this is the work |
| `server.py` | HTTP wrapper around `memory.py` | rarely |
| `requirements.txt`, `apt-packages.txt`, `build.sh`, `compose.extra.yml` | Your dependencies, model downloads, extra services | yes |
| `MEMORY.md`, `prompt_history/` | Your design write-up and coding sessions | yes - required |
| `Dockerfile`, `docker-compose.yml` | How we build and run you | **no** (checked) |
| `data/dev/persona_a/` | The practice persona | read it |
| `world/` | The mock world (MCP + HTTP) | no |
| `harness/` | The evaluation harness, judge and LLM gateway | no |
| `scripts/` | Smoke test and submission checker | no |
| `PROBLEM.md`, `SPEC.md`, `RULES.md` | What, how, and the rules | read them |
| `AGENTS.md`, `CLAUDE.md` | The rules, for your AI coding tool to read | no |

Questions on the day: ask an organizer. If anything here contradicts what an organizer tells you,
the organizer wins.
