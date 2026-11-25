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
is locked meanwhile, and answers with the data after each step. No step starts
after 120 s: a step already running finishes within its handler's budget, and
the browser answers with the steps taken and "ran out of time".

An app declares its grants, `{"files": true, "fetch": ["https://api.example.com"],
"complete": true}`, and may carry starting files. A handler calls the granted
host functions plainly: `read_file(path)`, `write_file(path, content)`,
`list_files()` for the sorted names of the app's files, starting files
included, `fetch(url)` for a GET from a granted origin, and `complete(prompt)`. A
function the app is not granted is not defined. Each call has its own limit
(files 5 s, fetch 10 s, complete 60 s) and a handler 90 s in all. In the chat,
an app's files belong to the session: they stay through every change to the
app and go with a start-over, and a read of a name never written gets the
app's starting file. `fetch` and `complete` go through the server. A fetch
reaches only the app's granted origins, over http or https, at a public
address: loopback, private, link-local, CGNAT and tailnet, and multicast
addresses are refused unless `fetch_allow` in `haiku.love.yaml` names the
host. The name is resolved once and the connection made to that address, and
each redirect is checked the same way. `complete` asks the model named by
`app_model` in `haiku.love.yaml`, the chat's model when unset.

An app may carry a start hook, `"hooks": {"start": ...}`: a handler run on
the initial data each time the app starts from it, in a new preview, after
Reset and when an exported app loads, with an empty event and the app's
host functions. Its result is the state the app starts with. A preview that
reopens with the user's data runs no hook.

An app granted files can take a text file from the user and give one back.
A `FileUpload` stores the chosen file, UTF-8 text of at most 64 KiB, under
its name with each character outside letters, digits, `.`, `_` and `-` made
`_`, replacing a file of that name. It writes the stored name to the path its
`value` is bound to and sends its action. A `FileDownload` saves the app's
file named by its `file`. A script or `use_app` uploads with
`{"upload": "/file", "name": "notes.txt", "content": "..."}`.

The server keeps chat sessions in one SQLite file, `HAIKU_LOVE_SESSIONS`
(`sessions.db` in the working directory by default): `GET/POST /api/sessions`,
`GET/PATCH/DELETE /api/sessions/{id}`, and `GET /api/sessions/{id}/app`, which
downloads the session's app as JSON. The browser writes the preview's data and
the user's presses to `PUT /api/sessions/{id}/live/{app_id}`, and answers
`use_app` on `POST /api/sessions/{id}/steps/{command}`. An app's host calls go
to `GET /api/sessions/{id}/files?app={app_id}`, `GET` and `PUT
/api/sessions/{id}/files/{name}?app={app_id}`, `POST /api/sessions/{id}/fetch`
and `POST /api/sessions/{id}/complete`, each refused unless it names the app
the session shows (while a turn runs, the turn's app) and the app is granted
the function. A chat run names its session as AG-UI's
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
browser. A listed app's host functions answer from its case's fixture, and a
pasted app's from an empty one.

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
