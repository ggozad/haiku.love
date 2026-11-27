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
sends the new app as AG-UI state, `{"app": ...}`. The browser shows it in a
preview beside the chat and runs its handlers on Monty's WebAssembly build. A change that fails reaches
the agent with the builder's last errors. Each request shows the agent an
outline of the app, its data in the user's preview and the buttons the user
pressed since their last message. `use_app` fills inputs and presses buttons in
the app on the user's screen: the browser takes the steps in the preview, which
is locked meanwhile, and answers with the data after each step. No step starts
after 120 s: a step already running finishes within its handler's budget, and
the browser answers with the steps taken and "ran out of time".

An app declares its grants, `{"files": true, "fetch": ["https://api.example.com"],
"complete": true}`, and may carry starting files. An app granted files keeps
them in one directory, `/files`, and a handler reads, writes, appends to and
lists them with `pathlib` or `open()`: `Path("/files/notes.txt").read_text()`,
`open("/files/log.txt", "a")`, `Path("/files").iterdir()`. Starting files are
there until a write replaces them. A handler calls the granted host functions
plainly: `fetch(url)` for a GET from a granted origin, and `complete(prompt)`.
A function the app is not granted is not defined, and without the files grant
every file call raises `PermissionError`. Each call has its own limit (files 5
s, fetch 10 s, complete 60 s) and a handler 90 s in all. In the chat,
an app's files belong to the session: they stay through every change to the
app and go with a start-over. `fetch` and `complete` go through the server. A fetch
reaches only the app's granted origins, over http or https, at a public
address: loopback, private, link-local, CGNAT and tailnet, and multicast
addresses are refused unless `fetch_allow` in `haiku.love.yaml` names the
host. The name is resolved once and the connection made to that address, and
each redirect is checked the same way. `complete` asks the model named by
`app_model` in `haiku.love.yaml`, the chat's model when unset.

An app may carry a start hook, `"hooks": {"start": ...}`: a handler run on
the initial data each time the app starts from it, in a new preview, after
Reset and when an exported app loads, with an empty event, the app's
files and its host functions. Its result is the state the app starts with. A preview that
reopens with the user's data runs no hook.

An app granted files can take a text file from the user and give one back.
A `FileUpload` stores the chosen file, UTF-8 text of at most 64 KiB, under
its name with each character outside letters, digits, `.`, `_` and `-` made
`_`, replacing a file of that name. It writes the stored name to the path its
`value` is bound to and sends its action. A `FileDownload` saves the app's
file named by its `file`. A script or `use_app` uploads with
`{"upload": "/file", "name": "notes.txt", "content": "..."}`.

A `Chart` draws a list in the data model, so a handler that appends to the
list adds a point:
`{"component": "Chart", "kind": "line", "data": {"@path": "/points"}, "x": "day", "y": ["kg"]}`.
`kind` is `line`, `bar`, `area`, `scatter` or `pie`. `x` names each point's x
value, or a pie slice's label, and `y` the values drawn, one series each, and
one for a pie. A value is a number or a string that parses as one. Anything
else leaves a gap, or leaves a pie's slice out.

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

`docker compose up --build` runs the builder and the production frontend: the
chat at `http://127.0.0.1:30904/`. The builder uses `HAIKU_LOVE_MODEL` (`qwen` by
default) from the mounted `haiku.love.yaml`, and `.env` when it exists, for
`LOGFIRE_TOKEN`. Sessions live on the `sessions` volume. Only the frontend
publishes a port.

Export as a web page, above the app, saves `app.zip`, through the save dialog
in Chrome and Edge: a static site that runs the app with no backend. `pnpm run build` builds its player into
`frontend/dist/player/`, and the zip holds the player and the app as
`app.json`. The page keeps the app's data and files in the browser's
`localStorage`, under the page's path, and resumes from them on load. Reset clears them. `fetch` goes
from the page to the granted origins, so the API must allow the page's origin
(CORS), and a redirect fails. An app granted `complete` cannot be exported.
Browsers do not load Monty's workers from `file://`, so the folder needs a
static server, e.g. `python -m http.server`.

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
