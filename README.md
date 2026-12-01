# haiku.love

haiku.love builds small web apps from a conversation. You describe an app in
a chat, a model builds it, and the app runs in a pane beside the chat. You try
it, ask for changes, and export it as a static web page once it does what you
want.

It is made for open-weight models that you run yourself, not for a frontier
model behind a paid API. The main target is Qwen3.8 27B. `gemma4:e4b`, small
enough for a laptop, builds the simpler apps. Any model served over an
OpenAI-compatible API, by Ollama or vLLM for example, can be configured.

## What an app is

The apps are small tools: a todo list, a weight log with a chart, a signup
form that checks its fields, a page that looks the weather up on a web API, a
map you drop pins on. Each app has three parts.

- **Data.** One JSON object holds the app's state, for example
  `{"items": [], "draft": ""}`.
- **A screen.** The components (text, inputs, buttons, lists, tabs, charts,
  maps) are written in [A2UI](https://a2ui.org), a format for user interfaces
  that a model generates. A component can show a value from the data, and an
  input writes to it: a text field bound to `/draft` keeps `draft` equal to
  what the user types.
- **Handlers.** Each button sends an action, and the action's handler is a
  Python function. It gets the data and the values the button sends, and
  returns the new data. The screen then shows the new data.

```python
def handle(state, event):
    return {**state, "items": state["items"] + [event["text"]], "draft": ""}
```

Handlers run in [Monty](https://github.com/pydantic/monty), a sandboxed Python
interpreter. Its WebAssembly build runs them in the browser, so an app needs
no server once it is built. A handler can compute and nothing more. It has no
network, no disk and no access to the page.

### Permissions

An app that needs more than computation asks for it. The builder adds a
permission when the request calls for one, and each permission adds a
function or a directory to the app's handlers.

| Permission | What the handlers get |
| --- | --- |
| Files | A directory, `/files`, read and written with `pathlib` or `open()`. The file upload and download components need it. |
| Fetch | `fetch(url)`, which returns the text at a URL on one of the app's listed sites, such as `https://api.open-meteo.com`. |
| Complete | `complete(prompt)`, which sends a prompt to a model and returns its reply. |

A handler that calls a function without its permission fails with
`NameError`, since the function does not exist there. In the app's JSON the
permissions are its `grants`:
`{"files": true, "fetch": ["https://api.open-meteo.com"], "complete": true}`.

### Components

Apps use the A2UI basic catalog: Text, Image, Icon, Video, AudioPlayer, Row,
Column, List, Card, Tabs, Modal, Divider, Button, TextField, CheckBox,
ChoicePicker, Slider and DateTimeInput. haiku.love adds four.

- **Chart** draws a list from the data as a line, bar, area, scatter or pie
  chart. A handler that appends to the list adds a point.
- **Map** shows a list of places as markers on OpenStreetMap. It can also
  take clicks: a click on the map or on a marker sends its place to a
  handler, which can add a marker or remove one.
- **FileUpload** stores a text file the user picks in `/files` and sends an
  action. The handler reads the file from there.
- **FileDownload** saves a file from `/files` to the user's computer.

An app can also have a start handler, which runs on the initial data each
time the app starts, for example to load its files into the data.

[docs/app-contract.md](docs/app-contract.md) specifies all of this exactly.

## Quick start

You need Docker and a model server. The default configuration,
`haiku.love.yaml`, expects Ollama on this machine with `qwen3.8` and
`gemma4:e4b` pulled.

```bash
ollama pull qwen3.8
ollama pull gemma4:e4b
```

Inside a container `localhost` is the container itself. Change each model's
`base_url` in `haiku.love.yaml` from `http://localhost:11434/v1` to
`http://host.docker.internal:11434/v1`, then start it:

```bash
docker compose up --build
```

Open `http://127.0.0.1:30904/` and ask for "a tracker for my weight with a
chart of the last entries".

## Using it

1. **Describe the app.** The agent may ask a question or two, then builds it.
   An app that fails validation goes back to the model with its errors, so a
   build can take a few rounds. The app opens in the pane on the right.
2. **Use it.** The app works as it will once exported. Reset starts it over
   from its initial data. When a handler fails, its error shows under the
   app.
3. **Ask for changes.** "Add a delete button to each item" rebuilds the app
   from the current one. The changed app starts from its own initial data,
   and its files stay. Asking to start over makes a new app with no files.
4. **Talk about what you see.** With each message the agent gets the app's
   layout, the data in your pane and the buttons you pressed, so "why is the
   total wrong?" is a fair question. The agent can also use the app: it fills
   inputs, presses buttons, uploads files and clicks the map in your pane,
   and reads the data after each step. The pane is locked while it does.
5. **Keep sessions.** A session holds one app and its conversation. The
   session menu starts, switches, renames and deletes sessions, and downloads
   a session's app as JSON.

## Exporting

**Export as a web page** saves `app.zip`, a static site that runs the app in
the browser with no backend. Chrome and Edge show a save dialog. Other
browsers save it to the downloads folder.

Serve the unzipped folder with any static web server, for example
`python -m http.server`. Opening `index.html` from disk does not work:
browsers refuse to start Monty's workers from `file://`.

The page saves the app's data and files in the browser's `localStorage`, and
picks up where it left off on the next visit. Reset clears both. Fetch runs
from the browser, so the APIs it calls must allow the page's origin (CORS).
An app with the complete permission cannot be exported, as the page has no
model to send prompts to.

## Configuration

`haiku.love.yaml` names the models:

```yaml
models:
  qwen:
    model: qwen3.8:latest
    base_url: http://localhost:11434/v1
    temperature: 0.6           # optional
    max_tokens: 16384          # optional
    extra_body:                # optional, sent with each request as is
      reasoning_effort: low
    output: tool               # tool (default), native or express
app_model: qwen                # the model for complete(), the chat's when unset
fetch_allow: [localhost]       # hosts that fetch may reach at private addresses
```

`output` is how the builder returns an app. `tool` returns it through a tool
call, `native` as JSON constrained to the app's schema, and `express` as text
with the screen in A2UI Express, a compact form of A2UI. Which works best
depends on the model and its server. `evals/RESULTS.md` compares them.
Unknown fields are refused.

To keep your own servers out of the repository, put your configuration in
`haiku.love.local.yaml`. It is gitignored and is read in place of
`haiku.love.yaml` when it exists. Compose reads the gitignored
`compose.override.yaml` after `compose.yaml`, so this mounts the local file and
picks a model:

```yaml
services:
  backend:
    environment:
      HAIKU_LOVE_MODEL: mine
    volumes:
      - ./haiku.love.local.yaml:/app/haiku.love.yaml:ro
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `HAIKU_LOVE_MODEL` | `qwen` | The model for the chat and the builder. |
| `HAIKU_LOVE_SESSIONS` | `sessions.db` | The SQLite file holding the sessions. |
| `HAIKU_LOVE_BACKEND_URL` | `http://127.0.0.1:8000` | Where the frontend reaches the backend. |
| `LOGFIRE_TOKEN` | unset | Sends traces to Logfire. Compose reads it from `.env`. |

## Security

- Handlers run in Monty with only the functions their permissions add, under
  limits of 2 s of computation and 64 MiB of memory. Each call has its own
  time limit: a file 5 s, a fetch 10 s, a completion 60 s. A handler gets 90 s
  in all.
- In the chat, fetch and complete go through the backend, and only for the
  app on screen. A fetch reaches the app's listed sites only, over http or
  https, and only at public addresses: loopback, private, link-local, CGNAT,
  tailnet and multicast addresses are refused unless `fetch_allow` names the
  host. The backend resolves the name once, connects to that address, and
  checks each redirect the same way.
- An exported page fetches straight from the browser, and a redirect fails.
- A Map loads its tiles from `tile.openstreetmap.org`, with no permission.
  The tile requests show OpenStreetMap the area on screen.
- The backend sends no API key to a model server.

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

The backend is Python. Its chat agent talks with the user and calls a builder
agent, both on [Pydantic AI](https://ai.pydantic.dev), and it checks each
app's handlers in Monty before the browser gets the app. The frontend is
Next.js. It shows the chat over [AG-UI](https://docs.ag-ui.com), renders the
app with A2UI's React renderer and runs its handlers on Monty's WebAssembly
build. A built app reaches the browser as AG-UI state, `{"app": ...}`.
[AGENTS.md](AGENTS.md) maps the code.

### HTTP API

The frontend forwards `/api/backend/*` to these routes.

| Route | Purpose |
| --- | --- |
| `POST /v1/chat/stream` | A chat run over AG-UI. `threadId` names the session, and the run sends one new user message. |
| `GET, POST /api/sessions` | List sessions, create one. |
| `GET, PATCH, DELETE /api/sessions/{id}` | A session's messages and state, its title, deleting it. |
| `GET /api/sessions/{id}/app` | The session's app as JSON. |
| `PUT /api/sessions/{id}/live/{app_id}` | The data in the user's pane and the buttons pressed. |
| `POST /api/sessions/{id}/steps/{command}` | The browser's answer to the agent's steps. |
| `GET /api/sessions/{id}/files?app={app_id}` | The app's file names. |
| `GET, PUT /api/sessions/{id}/files/{name}?app={app_id}` | Read or write one file. |
| `POST /api/sessions/{id}/fetch` | `fetch` for the app. |
| `POST /api/sessions/{id}/complete` | `complete` for the app. |

The file, fetch and complete routes refuse a request unless it names the app
on screen and the app has the permission. The frontend serves
`POST /api/export`, which returns `app.zip` for an app.

### Evaluation

The build eval measures how well a model builds apps. Each case in
`evals/cases.yaml` describes an app, has the model build it, plays a script
of fills, presses, uploads and map clicks on it, and checks the data that
results. A case in the `edits` tier gives the model an existing app and asks
for a change. Each case has a hand-written reference app in
`evals/reference/` that passes it.

```bash
uv run python -m evals.build --model gemma --cases counter,todo,signup   # some cases
uv run python -m evals.build --model gemma                              # every case
uv run python -m evals.pair evals/results/<a>.jsonl evals/results/<b>.jsonl
```

`evals.pair` compares two runs case by case. `evals/RESULTS.md` holds the
current runs.

## License

MIT, see [LICENSE](LICENSE).
