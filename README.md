# Personal assistant memory

Long-term memory for a personal assistant, and the agent that acts on it. It receives a person's
history one message at a time, answers questions about it, forgets on request and carries out jobs
in a mock world.

- Design: [MEMORY.md](MEMORY.md)
- Decisions and test results: [TRD.md](TRD.md)
- Task and rules: [PROBLEM.md](PROBLEM.md), [SPEC.md](SPEC.md), [RULES.md](RULES.md)
- The previous README, including the organizers' kit guide: [README.archive.md](README.archive.md)

## 1. Prerequisites

| For | You need |
|---|---|
| Running the service | Docker with Compose (give it at least 4 CPUs and 8 GB), an OpenRouter or gateway key |
| Scoring and the mock world | Python 3.10+, `curl` |
| Tests | [uv](https://docs.astral.sh/uv/), Python 3.12 |
| Test page | Node.js 22+ |

## 2. Configure

```bash
cp .env.example .env     # set OPENAI_API_KEY (and OPENAI_BASE_URL if not OpenRouter)
```

| Variable | Used for |
|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY` | Every runtime model call |
| `MODEL` | `deepseek/deepseek-v4.1-flash`, the only model allowed at runtime |
| `OPENROUTER_API_KEY` | Optional: the local gateway and the LLM judge |
| `JUDGE_MODEL` | Optional: the judge model (default `z-ai/glm-5.3`) |
| `PORT` | Optional: host port of the service (default 8000) |

`.env` is git-ignored. Never commit it.

## 3. Run

```bash
docker compose -f docker-compose.yml -f compose.extra.yml up --build -d
curl http://localhost:8000/health        # {"ok": true}
```

`compose.extra.yml` adds PostgreSQL with pgvector; the service has no database without it.
`build.sh` downloads the embedding model while the image builds. At run time the containers need
only the model gateway and, during `/act`, the mock world.

```bash
docker compose -f docker-compose.yml -f compose.extra.yml logs -f memory   # logs
docker compose -f docker-compose.yml -f compose.extra.yml down             # stop
```

## 4. Use the API

| Endpoint | Body | Returns |
|---|---|---|
| `GET /health` | | `{"ok": true}` |
| `POST /reset` | `{}` | Wipes all memory |
| `POST /message` | `{"message": {...}}` | One chat or app event, in time order |
| `POST /answer` | `{"question": "..."}` | `answer`, `evidence`, `trace` |
| `POST /act` | `{"request", "mcp_url", "tools_url"}` | `reply`, `trace` |

```bash
curl -X POST localhost:8000/reset -d '{}'
curl -X POST localhost:8000/message -d '{"message": {"id": "m001", "ts": "2026-11-03T19:50:00+05:30",
  "type": "chat", "turns": [{"role": "user", "content": "My locker number is 214."}]}}'
curl -X POST localhost:8000/answer -d '{"question": "What is my locker number?"}'
```

"Now" is the timestamp of the latest message. Message formats are in [SPEC.md](SPEC.md).

## 5. Run jobs against the mock world

**Mock world in Docker** (`compose.world.yml`, local use only):

```bash
docker compose -f docker-compose.yml -f compose.extra.yml -f compose.world.yml up --build -d
curl -X POST localhost:8000/act -d '{"request": "Remind me on Thursday morning to call mom.",
  "mcp_url": "http://world:8802/t/me/mcp", "tools_url": "http://world:8802/t/me/tools"}'
```

**Mock world on your machine:**

```bash
python3 -m world.server --port 8800 --persona data/dev/persona_a --date 2026-11-03
```

With the service in Docker, pass `http://host.docker.internal:8800/t/me/mcp` and `.../t/me/tools`.

## 6. Score locally

**One command** (service, database and mock world in Docker). It wipes memory and uses real model
calls:

```bash
./run_jobs.sh                  # offline keyword judge; report in runs/jobs/summary.md
./run_jobs.sh --judge llm      # set OPENROUTER_API_KEY first: without it the run fails at grading
```

It scores the practice questions and jobs, each at its own moment. Extra arguments go to
`harness.run`. Call and token budgets are not enforced this way.

**With the real budgets enforced**, through the local gateway:

```bash
python3 -m world.server --port 8800           # terminal 1
python3 -m harness.proxy --port 8787          # terminal 2, needs OPENROUTER_API_KEY
OPENAI_BASE_URL=http://host.docker.internal:8787/v1 OPENAI_API_KEY=proxy \
  docker compose -f docker-compose.yml -f compose.extra.yml up --build -d
python3 -m harness.run --system http://localhost:8000 --data data/dev/persona_a \
  --world http://localhost:8800/t/me --world-public http://host.docker.internal:8800/t/me \
  --judge llm --proxy http://localhost:8787 --out runs/try
```

## 7. Test page

A local React page to replay the practice history, ask questions and run one job or all of them,
with an option to keep loaded memory. See [frontend/README.md](frontend/README.md).

```bash
cd frontend && npm install && npm run dev
```

It is not part of the service. Its libraries (React, Vite, Tailwind CSS, shadcn, Base UI) are listed
in `frontend/package.json`.

## 8. Tests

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

## 9. Check the submission

With the service running:

```bash
python3 scripts/check_submission.py . --live http://localhost:8000
```

Do not edit `Dockerfile` or `docker-compose.yml`.

## 10. Submit

1. Commit your work.
2. Export the coding sessions last, then commit them. Do not commit if it reports problems.

   ```bash
   python3 prompt_history/export.py
   ```

3. Push to `main`.
4. Run `./hawk-eye-collector submit` ([setup](README.archive.md#3-set-up-hawk-eye-before-you-write-any-code)).
5. Fill in the submission form with the repo URL and `git rev-parse HEAD`.

## Layout

| Path | What |
|---|---|
| `server.py`, `memory.py` | HTTP service and its four operations |
| `ingest.py`, `retrieve.py`, `answer.py` | Storing and updating, search, answering |
| `forget.py`, `privacy.py` | Deletion and outbound blocking |
| `agent.py`, `gateway.py`, `guards.py` | The `/act` loop, tool calls and write checks |
| `models.py`, `db.py`, `migrations/` | Database schema |
| `llm.py`, `embed.py`, `schemas.py`, `common.py` | Model calls and budgets, embeddings, input types, helpers |
| `test_*.py` | Tests |
| `frontend/` | Test page |
| `data/`, `world/`, `harness/`, `scripts/` | Provided by the organizers: practice data, mock world, scoring, checks |
| `prompt_history/` | Coding-assistant sessions |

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
