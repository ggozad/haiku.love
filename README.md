# haiku.love

An open-source app builder that runs on small, open-weight models. Describe
an app in chat, an agent builds it, and it opens beside the conversation.
Change it by asking, then export it as a static web page.

An app is an [A2UI](https://a2ui.org) surface, Python handlers that run in
the [Monty](https://github.com/pydantic/monty) sandbox, and the files and
host functions it is granted. Apps run in the browser on Monty's WebAssembly
build. The server runs the agents. The full definition is in
[docs/app-contract.md](docs/app-contract.md).

## Quick start

The models are in `haiku.love.yaml`: point one at an OpenAI-compatible
server (vLLM, Ollama) and name it in `HAIKU_LOVE_MODEL`, `qwen` by default.
The defaults expect Ollama on this machine with `qwen3.8` and `gemma4:e4b`
pulled. Inside the container `localhost` is the container itself, so for
Compose change their `base_url` to `http://host.docker.internal:11434/v1`.

```bash
docker compose up --build
```

The chat is at `http://127.0.0.1:30904/`. Ask for "a tracker for my weight
with a chart of the last entries", answer the agent's questions, and use the
app in the preview.

## Using it

- **Sessions.** A session holds one app and its conversation. The session
  menu starts, switches, renames and deletes sessions, and downloads a
  session's app as JSON.
- **Changes.** Ask for a change in the same session and the changed app
  replaces the current one, with its own initial data. The app's files stay
  through every change and go with a start-over.
- **The agent sees the app.** Each message shows the agent the app's outline,
  its data in your preview and the buttons you pressed. It can also use the
  app itself: it fills inputs and presses buttons in your preview, which is
  locked meanwhile, and reads the data after each step.
- **Reset** starts the preview over from the app's initial data.
- **Export as a web page** saves `app.zip`, through the save dialog in Chrome
  and Edge. The zip is a static site that runs the app with no backend.
  Serve the folder with any static server, e.g. `python -m http.server`.
  Browsers do not load Monty's workers from `file://`. The page keeps the
  app's data and files in `localStorage` under its path and resumes from
  them on load. Reset clears them. An app granted `complete` cannot be
  exported.

## What an app can do

An app declares its grants: `{"files": true, "fetch": ["https://api.example.com"], "complete": true}`.
A function the app is not granted is not defined.

- **Files.** An app granted files has one directory, `/files`, and its
  handlers use `pathlib` and `open()`:
  `Path("/files/notes.txt").read_text()`, `open("/files/log.txt", "a")`.
  It may carry starting files. A `FileUpload` takes a UTF-8 text file of at
  most 64 KiB from the user, and a `FileDownload` gives one back.
- **Fetch.** `fetch(url)` is a GET from one of the app's granted origins, and
  returns text of at most 1 MiB.
- **Complete.** `complete(prompt)` asks the model named by `app_model`.
- **Charts.** A `Chart` draws a list in the data model as a line, bar, area,
  scatter or pie chart, so a handler that appends to the list adds a point:
  `{"component": "Chart", "kind": "line", "data": {"@path": "/points"}, "x": "day", "y": ["kg"]}`.
- **Maps.** A `Map` draws a marker per place in a list, `{"lat": ..., "lng": ..., "label": ...}`,
  on OpenStreetMap. With `value` and `action` it takes clicks: a click on the
  map writes `{"lat", "lng"}` and a click on a marker writes
  `{"lat", "lng", "index"}`, then the action runs. A handler that appends a
  place adds a marker, and one that pops `index` removes it:
  `{"component": "Map", "data": {"@path": "/places"}, "value": {"@path": "/picked"}, "action": {"event": {"name": "pick"}}}`.
- **A start hook.** `"hooks": {"start": ...}` is a handler run on the initial
  data whenever the app starts from it, e.g. to read its files into the data
  model.

## Configuration

`haiku.love.yaml`:

```yaml
models:
  qwen:
    model: qwen3.8:latest
    base_url: http://localhost:11434/v1
    temperature: 0.6           # optional
    max_tokens: 16384          # optional
    extra_body:                # optional, sent as is
      reasoning_effort: low
    output: tool               # tool (default), native or express
app_model: qwen                # complete's model, the chat's when unset
fetch_allow: [localhost]       # hosts fetched at addresses that are not public
```

`haiku.love.local.yaml`, when it exists, is read instead. It is gitignored,
for models on your own servers. So is `compose.override.yaml`, which Compose
reads after `compose.yaml`, e.g. to mount the local file and pick a model:

```yaml
services:
  backend:
    environment:
      HAIKU_LOVE_MODEL: mine
    volumes:
      - ./haiku.love.local.yaml:/app/haiku.love.yaml:ro
```

`output` sets how the builder returns an app: through an output tool, as JSON
constrained by the schema (`native`), or as text in A2UI Express (`express`).
Unknown fields are refused.

| Variable | Default | Meaning |
| --- | --- | --- |
| `HAIKU_LOVE_MODEL` | `qwen` | The model for the chat and the builder. |
| `HAIKU_LOVE_SESSIONS` | `sessions.db` | The SQLite file holding the sessions. |
| `HAIKU_LOVE_BACKEND_URL` | `http://127.0.0.1:8000` | Where the frontend reaches the backend, read on each request. |
| `LOGFIRE_TOKEN` | unset | Sends traces to Logfire. Compose reads it from `.env`. |

## Security

- A handler runs in Monty, with no access to the host beyond what the app is
  granted, under time and memory limits. Each host call has its own time
  limit: files 5 s, fetch 10 s, complete 60 s, and a handler 90 s in all.
- In the chat, `fetch` and `complete` go through the server, and only for the
  app the session shows. A fetch reaches only the app's granted origins, over
  http or https, at a public address. Loopback, private, link-local, CGNAT,
  tailnet and multicast addresses are refused unless `fetch_allow` names the
  host. The name is resolved once and the connection made to that address,
  and each redirect is checked the same way.
- An exported page fetches from the browser, so a granted API must allow the
  page's origin (CORS). A redirect fails.
- A Map loads its tiles from `tile.openstreetmap.org`, in the chat and in an
  exported page, with no grant. A tile request shows OpenStreetMap the area
  on screen.
- The server sends no API key to a model server.

## Development

```bash
uv sync
uv run pytest                          # 100% coverage, branches included
uv run ty check && uv run ruff check
uv run python -m haiku.love.server     # the backend on :8000 (--model, --host, --port)

cd frontend
pnpm install
pnpm dev                               # the chat on http://localhost:3000
pnpm test                              # 100% coverage of lib/ and components/
pnpm run check && pnpm run typecheck   # biome, tsc
pnpm run build                         # Next, and the export player into dist/player/
```

The backend is Python: Pydantic AI agents over AG-UI, and `pydantic-monty` to
check handlers. The frontend is Next.js: the chat, the A2UI renderer, and
Monty's WebAssembly build running the app. A built app travels to the browser
as AG-UI state, `{"app": ...}`. [AGENTS.md](AGENTS.md) maps the code.

## HTTP API

The backend serves these routes. The frontend forwards `/api/backend/*` to
it.

| Route | Purpose |
| --- | --- |
| `POST /v1/chat/stream` | A chat run over AG-UI. `threadId` names the session, and the run sends one new user message. |
| `GET, POST /api/sessions` | List sessions, create one. |
| `GET, PATCH, DELETE /api/sessions/{id}` | A session's messages and state, its title, deleting it. |
| `GET /api/sessions/{id}/app` | The session's app as JSON. |
| `PUT /api/sessions/{id}/live/{app_id}` | The preview's data and the user's presses. |
| `POST /api/sessions/{id}/steps/{command}` | The browser's answer to the agent's steps. |
| `GET /api/sessions/{id}/files?app={app_id}` | The app's file names. |
| `GET, PUT /api/sessions/{id}/files/{name}?app={app_id}` | Read or write one file. |
| `POST /api/sessions/{id}/fetch` | `fetch` for the app. |
| `POST /api/sessions/{id}/complete` | `complete` for the app. |

The file, fetch and complete routes are refused unless they name the app the
session shows and the app is granted the function. The frontend serves
`POST /api/export`, which answers an app with `app.zip`.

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
gets the start app, then the change. `evals/RESULTS.md` holds the current
runs.

## License

MIT, see [LICENSE](LICENSE).
