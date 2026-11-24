# haiku.love

An open-source app builder that runs on small, open-weight models.

## Development

```bash
uv sync
uv run pytest
```

`uv run python -m haiku.love.server` serves a chat agent over AG-UI at
`http://127.0.0.1:8000/v1/chat/stream`. `--model` (or `HAIKU_LOVE_MODEL`) names a model
in `haiku.love.yaml`, `qwen` by default, for the chat and the builder. `--host`
and `--port` set where it listens. A session holds one app. The agent talks
with the user and makes and changes that app with its `change_app` tool, which
hands the builder the request, after the current app when there is one, and
sends the new app as AG-UI state, `{"app": ...}`. A change that fails reaches
the agent with the builder's last errors. Each request shows the agent an
outline of the app, its data in the user's preview and the buttons the user
pressed since their last message. `use_app` fills inputs and presses buttons in
the app on the user's screen: the browser takes the steps in the preview, which
is locked meanwhile, and answers within 30 s with the data after each step.

The server keeps chat sessions in one SQLite file, `HAIKU_LOVE_SESSIONS`
(`sessions.db` in the working directory by default): `GET/POST /api/sessions`,
`GET/PATCH/DELETE /api/sessions/{id}`, and `GET /api/sessions/{id}/app`, which
downloads the session's app as JSON. The browser writes the preview's data and
the user's presses to `PUT /api/sessions/{id}/live/{app_id}`, and answers
`use_app` on `POST /api/sessions/{id}/steps/{command}`. A chat run names its session as AG-UI's
`threadId` and sends one new user message: the history and the app come from
the store, and the turn is stored when the run completes.

The frontend is in `frontend/`:

```bash
cd frontend
pnpm install
pnpm dev
pnpm test
```

`http://localhost:3000/` is the chat: describe an app, answer the agent's
questions, and the app it builds opens beside the conversation. Ask for changes
in the same session and the changed app replaces it, with its own initial data.
Each session holds one app. The session menu starts, switches, renames and
deletes sessions, and downloads a session's app. The frontend forwards
`/api/backend/*` to `HAIKU_LOVE_BACKEND_URL` (`http://127.0.0.1:8000` by
default), read on each request.

`http://localhost:3000/preview` lists the eval's reference apps and the test
apps, and opens an App pasted as JSON (the `app` of a row in
`evals/results/*.jsonl`). Handlers run on Monty's WebAssembly build in the
browser. The preview has no host functions: a handler that calls one fails
with `NameError`.

`docker compose up --build` runs the builder and the production frontend: the
chat at `http://127.0.0.1:30904/` and the preview at
`http://127.0.0.1:30904/preview`. The builder uses `HAIKU_LOVE_MODEL` (`qwen` by
default) from the mounted `haiku.love.yaml`, and `.env` when it exists, for
`LOGFIRE_TOKEN`. Sessions live on the `sessions` volume. Only the frontend
publishes a port.

## Evaluation

```bash
uv run python -m evals.build --model gemma --cases counter,todo,signup   # a sample
uv run python -m evals.build --model gemma                              # every case
uv run python -m evals.build --model gemma-express                      # the surface in A2UI Express
uv run python -m evals.pair evals/results/<treated>.jsonl evals/results/<baseline>.jsonl
```

Each case in `evals/cases.yaml` describes an app, plays a script through the
built app and checks the resulting state. A case in the `edits` tier names a
`start` app in `evals/reference/` and describes a change to it: the builder
gets the start app, then the change.
