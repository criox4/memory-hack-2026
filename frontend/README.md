# Memory service tester

A local page for the five endpoints. Not part of the submission's runtime.

```bash
# from the repository root: the service (needs .env) and the mock world for /act
docker compose -f docker-compose.yml -f compose.extra.yml up --build -d
python3 -m world.server --port 8802 --persona data/dev/persona_a --date 2026-11-10

cd frontend && npm install && npm run dev      # open the printed URL
```

## What you can do

- **Send:** replay the practice history up to any message (with a stop button), send a new chat
  message, or edit raw message JSON.
- **Ask** and **Act:** pick a practice question or job; the page replays (resetting if memory is
  already past that point) and shows the result beside the reference. Jobs can first rewind the
  mock world to the same moment (`WORLD_TARGET`, default `http://localhost:8802`).
- Every response shows status, time, trace steps and the raw body, with a copy button.
- The history count is kept by this browser; the service cannot report it. After a service
  restart, use **Reset memory**.

To run the mock world in Docker too, skip the `python3 -m world.server` line, add
`-f compose.world.yml` to the compose command and pick **Docker world** in the `/act` tab. That tab
runs one job, or all practice jobs in order. Tick **Keep loaded
memory** to reuse what is already loaded: nothing is reset or sent again, only missing messages are
added. If memory is past a job's moment, relative dates in the job shift. The page tracks what it
has sent itself, so reset after wiping the database some other way.

The dev server forwards `/api` to `http://localhost:8000`; set `API_TARGET` to change it. In the
`/act` tab use `http://host.docker.internal:8802` when the service runs in Docker, or
`http://localhost:8802` when it runs on your machine.
