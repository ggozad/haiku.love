# haiku.love

An open-source app builder that runs on small, open-weight models.

## Development

```bash
uv sync
uv run pytest
```

`uv run python -m haiku.love.server` serves a chat agent over AG-UI at
`http://127.0.0.1:8000/agent`. `--model` (or `HAIKU_LOVE_MODEL`) names a model
in `haiku.love.yaml`, `qwen` by default, for the chat and the builder. `--host`
and `--port` set where it listens. The agent talks with the user and builds the
app with its `build_app` tool, which sends the app as AG-UI state,
`{"app": ...}`. A build that fails reaches the agent with the builder's last
errors.

The server keeps chat sessions in one SQLite file, `HAIKU_LOVE_SESSIONS`
(`sessions.db` in the working directory by default): `GET/POST /api/sessions`,
`GET/PATCH/DELETE /api/sessions/{id}`, and `GET /api/sessions/{id}/app`, which
downloads the session's app as JSON.

The frontend is in `frontend/`:

```bash
cd frontend
pnpm install
pnpm dev
pnpm test
```

`http://localhost:3000/` is a chat with the builder: each message builds an
app, and the app opens beside the chat. Next forwards `/api/agent` to
`HAIKU_LOVE_AGENT_URL`, `http://127.0.0.1:8000/agent` by default, read when the
frontend is built or `pnpm dev` starts.

`http://localhost:3000/preview` lists the eval's reference apps and the test
apps, and opens an App pasted as JSON (the `app` of a row in
`evals/results/*.jsonl`). Handlers run on Monty's WebAssembly build in the
browser. The preview has no host functions: a handler that calls one fails
with `NameError`.

`docker compose up --build` runs the builder and the production frontend: the
chat at `http://127.0.0.1:30904/` and the preview at
`http://127.0.0.1:30904/preview`. The builder uses `HAIKU_LOVE_MODEL` (`qwen` by
default) from the mounted `haiku.love.yaml`, and `.env` when it exists, for
`LOGFIRE_TOKEN`. Only the frontend publishes a port.

## Evaluation

```bash
uv run python -m evals.build --model gemma --cases counter,todo,signup   # a sample
uv run python -m evals.build --model gemma                              # every case
uv run python -m evals.build --model gemma-express                      # the surface in A2UI Express
uv run python -m evals.pair evals/results/<treated>.jsonl evals/results/<baseline>.jsonl
```
