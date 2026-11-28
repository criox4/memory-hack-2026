# Memory service tester

A local page for the five endpoints. Not part of the submission's runtime.

```bash
# from the repository root: the service (needs .env) and the mock world for /act
docker compose -f docker-compose.yml -f compose.extra.yml up --build -d
python3 -m world.server --port 8802 --persona data/dev/persona_a --date 2026-11-10

cd frontend && npm install && npm run dev      # open the printed URL
```

The dev server forwards `/api` to `http://localhost:8000`; set `API_TARGET` to change it. In the
`/act` tab use `http://host.docker.internal:8802` when the service runs in Docker, or
`http://localhost:8802` when it runs on your machine.
