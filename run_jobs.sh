#!/bin/sh
# Start the service, PostgreSQL and the mock world in Docker, then score the practice set with the
# organizers' harness (questions and jobs). It WIPES the service's memory. Uses real model calls (.env).
#   ./run_jobs.sh                  offline keyword judge
#   ./run_jobs.sh --judge llm      LLM judge (needs OPENROUTER_API_KEY in .env)
# Extra arguments go to harness.run.
set -e
cd "$(dirname "$0")"
export COMPOSE_FILE=docker-compose.yml:compose.extra.yml:compose.world.yml
url="http://localhost:${PORT:-8000}"

docker compose up --build -d
curl -sf --retry 60 --retry-delay 1 --retry-all-errors -o /dev/null "$url/health"
curl -sf --retry 30 --retry-delay 1 --retry-all-errors -o /dev/null http://localhost:8802/health
python3 -m harness.run --system "$url" --data data/dev/persona_a \
  --world http://localhost:8802/t/me --world-public http://world:8802/t/me \
  --judge offline --out runs/jobs "$@"
echo "Report: runs/jobs/summary.md (unless --out was changed). Stop with: COMPOSE_FILE=$COMPOSE_FILE docker compose down"
