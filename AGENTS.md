# haiku.love Project Guide

An open-source app builder that runs on small, open-weight models. A user
describes an app in chat, an agent builds it, and the app can be exported and
shipped. Built on Pydantic AI, AG-UI, A2UI and Monty, with a Next.js frontend.

An app is A2UI surfaces, Monty programs, and the files and host functions it
is granted.
Apps run in the browser, in the builder's preview and once exported: the
renderer, Monty's WebAssembly build and the host functions in TypeScript. The
Python backend runs the builder agent.

## Quick Reference

```bash
uv sync                      # Install dependencies
uv run pytest                # Run tests
uv run ty check              # Type checking
uv run ruff check && uv run ruff format   # Lint and format Python
uv run python -m haiku.love.server       # The builder over AG-UI on :8000

cd frontend
pnpm install                 # Install dependencies
pnpm dev                     # Serve on http://localhost:3000
pnpm test                    # Run tests, with the 100% coverage gate
pnpm run build               # Next, and the player into dist/player/
pnpm run check && pnpm run typecheck      # biome, tsc
```

## Project Structure

```
haiku/                   # NO __init__.py (implicit namespace package)
└── love/
    ├── config.py        # Config: named models from haiku.love.yaml, app_model (complete's model, the chat's when unset), fetch_allow (hosts fetched at addresses that are not public), unknown fields rejected; load_config()
    ├── app.py           # CATALOG: the basic catalog derived with FileUpload, FileDownload and Chart under a haiku.love id; App: data, one A2UI surface, a Monty handler per action, its Grants (files, fetch origins, complete), starting files and `start` hook; validation_errors(), A2UI errors one line per problem, components placed more than once (a Modal's trigger listed elsewhere too), origins and file names (tests/grants.yaml, shared with app.ts), file components without the files grant, charts (tests/charts.yaml, shared with app.ts); file_name(), an upload's stored name; origin(), beyond(); LIMITS
    ├── host.py          # Host: deterministic fetch/complete from a Fixture and the app's files in /files through Host.os, Monty's OS hook, as the App's grants allow: an ungranted name a NameError, a fetch outside the origins a PermissionError, a file call without the grant a PermissionError, each recorded in `refused`; starting files read when nothing was written and listed with the written ones; the prompts sent to complete
    ├── runtime.py       # act(): one handler in Monty, the host's functions and its OS hook, the new state or HandlerFailed; start(): the state the app starts with, its start hook run on the initial data
    ├── interaction.py   # play(): from the start hook's state, Fill/Press/Upload steps through a2ui-core's headless renderer, Press on Buttons only, `within` a container or expecting `disabled`, Upload through the FileUpload bound to a path; the state per step; NotReachable, Rejected
    ├── builder.py       # chat_model(ModelConfig); builder(): the agent whose output is a validated App; prompt(), build(), edit_description() (the current app as the route writes it, then the change), retry_text(), rejection(); INSTRUCTIONS (JSON modes) and EXPRESS_INSTRUCTIONS share LOGIC; EXAMPLE (the todo app)
    ├── express.py       # parse_express(): an App from an Express reply (<a2ui>, <data>, <handler>, an optional <hook name="start">, and optional <grants> and <files> JSON sections), every problem a ModelRetry; to_express(), to_reply()
    ├── chat.py          # chat_agent(): talks with the user; AppCapability: change_app (sequential) makes or changes the session's one App from the request and the current app, puts it in ChatDeps.state with a new app_id (and a new files_id for a first app or a start-over) and sends it as STATE_SNAPSHOT, or returns the builder's final rejection; the builder may grant everything (CHAT_GRANTS); use_app sends Fill/Press/Upload steps to the user's browser (AppStepsRequested, forwarded as the app_steps custom event) and waits in Commands for its Answer, the data after each step or the failure; and per-request instructions with outline(), the app's component tree, what it may reach, its files, its live data and the user's presses; data_text(), the data as JSON cut at DATA_LIMIT characters
    ├── server.py        # create_app(): POST /v1/chat/stream, a chat run on a stored session (start_turn: one new user message, history and state from the store; turn_events: the turn committed, shielded, before RUN_FINISHED), POST /api/sessions/{id}/steps/{command} for the browser's answers to use_app, POST /api/sessions/{id}/fetch and /complete for an app's host calls (each failure naming the Python exception for the handler), and the session routes; `python -m haiku.love.server`
    ├── sessions.py      # Sessions: chat sessions in one SQLite file (HAIKU_LOVE_SESSIONS, default sessions.db), messages, state and committed run ids, each app's live data and the user's presses (write_live, live; a commit drops other apps' data and the presses the run showed); each app's files by the state's files_id (a commit drops every other set); admit/release hold a session for one run, and shown() is the running turn's state, else the stored one; the /api/sessions routes, /app downloads the session's App, /live/{app_id} takes the browser's writes, /files and /files/{name} an app's files
    ├── network.py       # fetch_text(): a GET under the network policy (granted origins, the name resolved once and the connection made to that address, public addresses only unless fetch_allow names the host, each redirect checked the same way), text only, capped; Refused, Failed
    └── telemetry.py     # configure_logfire(): whether a token was found
evals/
├── cases.yaml           # the build eval's cases (tiers state, lists, host, screens, charts, complex, edits): description, an edit case's start app, the most its app may be granted, fixture, script, expected state, files, prompts and components
├── reference/           # a hand-written app per case; tests/test_evals.py proves each passes its case
├── build.py             # the build eval: outcome(), score() (ui_valid, logic_runs, behaves), run(); `python -m evals.build`
├── pair.py              # two runs paired on case id: rates per score, exact McNemar on behaves; `python -m evals.pair`
└── RESULTS.md           # the current runs per model and route, and what they show
Dockerfile               # the builder's image; compose.yaml runs it beside frontend/Dockerfile, sessions on a volume, HAIKU_LOVE_BACKEND_URL at runtime
haiku.love.yaml          # the models: qwen, gemma on ollama-box's Ollama, glimmer on gpu-box :11450, each with -native / -express variants
frontend/                # Next.js; apps run in the browser
├── app/                 # routes, no logic; / is the chat, /api/backend/* forwards to the backend through lib/proxy.ts, POST /api/export answers lib/export.ts's zip
├── components/
│   ├── chat/            # after haiku.rag's chat: ChatPage (a session over HttpAgent, runs settled against the store, the app pane following the state, the preview's writes flushed before a message, the agent's app_steps taken on the preview and answered), MessageList, Activity, Composer, SessionMenu, Markdown
│   ├── ui/              # shadcn/ui parts the chat uses, trimmed to what it uses
│   ├── AppPane.tsx      # useOpening(): validationErrors() before opening, the latest open lands; AppPane: the errors or the Export button and the Preview, its changes, presses and driver under the app's id
│   ├── files.tsx        # FileUpload and FileDownload in React, reaching the preview through FilesContext
│   ├── chart.tsx        # Chart in React on Recharts: chartValue(), the values drawn, a gap or a left-out slice for one that is missing
│   ├── ExportButton.tsx # posts the app to /api/export and saves app.zip, or shows why it cannot; disabled for an app granted complete
│   ├── Player.tsx       # an exported app on its own: Preview on a LocalHost, its data kept in a Store under the page's path and resumed without the start hook, "Not saved: ..." when a write fails, Reset clearing data and files; browserStore()
│   ├── rendered.ts      # RENDERED, the app's catalog with FileUpload, FileDownload and Chart in React
│   └── Preview.tsx      # one app: A2uiSurface on RENDERED, uploads stored and downloads saved through its host, with Markdown from @a2ui/markdown-it, the start hook on a new app and at Reset (none when it resumes from live data), handlers through act() on its host as the grants allow, the user's presses and a Driver's steps one at a time, inert while one runs, the last failure, and Reset (disabled while a driver runs, calling onReset first); Reset and unmount stop a handler or the hook mid-call
└── lib/
    ├── monty.ts         # useMonty(): the page's Monty pool, created in the browser
    ├── backend.ts       # Backend: the session routes, putLive(), answerSteps(), readFile/writeFile/listFiles(), hostCall() for fetch and complete, the stream URL, reconcile() of a run the page did not see finish
    ├── live.ts          # LiveQueue: the preview's data and presses to the session, one write in flight, the rest merged; flush()
    ├── chat.ts          # segments(), activitySummary(), runTurn() with its checkpoint undo and custom events, drafts and the pending run in sessionStorage
    ├── export.ts        # exported(): the built player and the app as app.json in a zip, or every validationErrors() check but loading the handlers (shape, surfaceErrors(), grants), complete refused, a player not built
    ├── proxy.ts         # proxy(): forwards a request to the backend, streaming both bodies; backendUrl() from HAIKU_LOVE_BACKEND_URL; route.test.ts checks /api/backend/* takes every method Backend sends
    ├── utils.ts         # cn(), for the shadcn/ui parts
    ├── host.ts          # Host: FixtureHost (as host.py), SessionHost (the session's files, fetch and complete through the backend) and LocalHost (files in a Store, fetch from the page with network.py's response checks and no redirects, no complete); storedObject(); granted(): the app's grants, refusals and starting files, arguments bound as Python binds them, and files(), one run's answers to the OS calls on /files, as Host.os, reading each file once
    ├── app.ts           # App, LIMITS, CATALOG as app.py's, fileName(), operations(), processor(); validationErrors(): the app's shape, A2UI errors, components placed more than once, actions with no handler, handlers and hooks that do not load, grants, files, file components and charts; surfaceErrors(), the checks that need no Monty
    ├── runtime.ts       # act(): one handler on Monty's wasm build under LIMITS, driving its snapshots: each host call and each OS call on /files within its limit (HOST_LIMITS) and the handler's budget, a sleep answered within it, a stop signal; the new state or a HandlerFailed; start(), as runtime.py
    └── play.ts          # play(): from the start hook's state, Fill/Press/Upload steps through web_core, as interaction.py; drive() takes them on a rendered surface, the preview's included; failureText(); parity tests play tests/apps and every eval case on its reference app and fixture, checking files, prompts and refusals
frontend/player/          # the player's Vite entry (vite.player.config.ts): loads ./app.json and mounts Player
frontend/test/backend.ts # a stub backend for component tests: the session routes, files, fetch and complete in memory, scripted AG-UI runs
tests/apps/              # hand-written apps with a script, a fixture and the expected state and files; frontend/lib/play.test.ts plays them
```

## The app contract

- A handler is Monty source defining `handle(state, event)`. `state` is the
  data model, `event` the action's resolved context. Its return value is the
  new state and must be a JSON object.
- Host functions are plain calls, never awaited. An app declares its grants,
  `{"files": bool, "fetch": [origin, ...], "complete": bool}`, and a function
  it is not granted is not defined. An origin is `scheme://host[:port]` as a
  browser writes it. Starting files are read where nothing was written.
- An app granted `files` has one flat directory, `/files`. `/files/<name>` is
  the app's file `<name>`, a name matching `FILE_NAME`. Starting files are
  there until a write replaces them. Monty turns file access, `open()`
  included, into eight OS calls, and a target answers exactly these:
  - `Path.read_text(p)`: the text. A missing file raises `FileNotFoundError`.
  - `Path.write_text(p, s)`: replaces or creates the file.
  - `Path.append_text(p, s)`: appends, creating a missing file.
  - Both writes return the count of characters written, Python's `len(s)`.
  - `Path.iterdir("/files")`: `/files/<name>` for each file, starting files
    included, sorted. On a file it raises `NotADirectoryError`.
  - `Path.exists(p)` and `Path.is_file(p)`: whether the file exists.
    `Path.is_dir(p)` is false for a file. `/files` exists and is a
    directory, not a file.
  - `open(p, mode)` with mode `r`, `w` or `a`, which Monty passes in
    canonical form: `r` raises `FileNotFoundError` for a missing file, `w`
    creates or empties the file, `a` creates a missing one, empty. It
    returns a `MontyFileHandle(p, mode)`. Monty then reads through
    `Path.read_text` and writes each `write()` through `Path.append_text`.
    Any other mode raises `PermissionError`.
- Every other OS call raises `PermissionError`, and so does a path that is
  not an app file. Without the `files` grant every file call raises
  `PermissionError`. Both refusals are recorded, as `files: not granted` and
  `files: <path> is not an app file`.
- In the browser, `act()` drives Monty's snapshots and awaits each host call:
  files 5 s (each file call too), fetch 10 s, complete 60 s, 90 s for the handler in all. A timeout
  raises `TimeoutError` in the handler.
- `hooks.start`, when the app has it, is a handler run on the initial data
  with an empty event each time the app starts from it. Its result is the
  starting state, and its failure is reported as `hooks.start`'s.
- Each handler runs in its own Monty checkout under `LIMITS` (time, memory).
- A button's `action.event.name` names its handler. A Button whose `checks`
  fail is disabled: `play()` refuses to press it.
- A FileUpload, in an app granted files, stores the user's UTF-8 text file
  (at most 64 KiB) under `file_name()` of its name, replacing a file of that
  name, writes the name to its `value` path and sends its action. A
  FileDownload saves the file named by `file`.
- A Chart draws the list of objects its `data` binds, one point each:
  `kind` is `line`, `bar`, `area`, `scatter` or `pie`, `x` names each point's
  x value or a pie slice's label, and `y` the values drawn, one series each
  (a pie takes one). A value is a number or a string that parses as one, and
  anything else is missing.

## Stack

- **Agents:** `pydantic-ai-slim`. Agent features are capabilities
  (`AbstractCapability`) with their own toolsets.
- **Transport:** AG-UI (`ag-ui-protocol` on the backend, `@ag-ui/client` on the
  frontend).
- **Generated UI:** A2UI, on the basic catalog with FileUpload,
  FileDownload and Chart. A built App travels as AG-UI state, `{"app": ...}`
  in a `STATE_SNAPSHOT`: it carries its data and handlers, and its actions run
  in the browser. The model writes A2UI Express where it can, and the agent
  SDK compiles it to A2UI JSON. Every surface passes strict validation before
  the client sees it.
- **Logic:** Monty. An app's logic runs as Python in the Monty sandbox, and
  its only I/O is what it is granted: its files in `/files`, and host functions
  for the network, a model and the like. Apps run on `@pydantic/monty/wasm`. The backend checks programs
  with `pydantic-monty`.
- **Models:** open-weight models behind an OpenAI-compatible API (vLLM,
  Ollama), from `gemma4:e4b` up to 120B. Qwen3.8-27B is the main target,
  `gemma4:e4b` the small one, both on ollama-box's Ollama. Nothing
  may assume a frontier model. An app that uses a model reaches it through a
  configurable OpenAI-compatible endpoint.
- **Frontend:** Next.js, Tailwind, shadcn/ui, `@ag-ui/client`, biome, vitest.

## Code Conventions

- Python 3.13+ native typing (no `from __future__ import annotations`)
- Absolute imports
- Async/await for all I/O
- No module docstrings at the top of .py files
- Type hints everywhere, Pydantic for validation
- Every critical dependency carries an upper bound, and `pydantic-ai-slim` is
  capped below its next minor release. pydantic-ai changes capability hook
  semantics in minor releases.

## Comments and Docstrings

- A docstring is one line by default. More than three lines needs a contract a
  caller cannot see from the signature: an ordering requirement, a value that
  looks wrong and is not, an invariant the caller must hold.
- A comment states what is true, never what used to be true, what would break
  without it, or what alternative was rejected. "would otherwise", "instead
  of", "rather than", "so that X does not" are the tells.
- Rationale, measurements and alternatives go in the commit message and the PR
  description. Not in the code.
- Test docstrings follow the same rules. Name the behaviour, not the bug.

Before proposing a commit, read the added comment lines on their own:
`git --no-pager diff -U0 --no-color | grep -E '^\+' | grep -E '#|"""'`

## Testing

- **Coverage is enforced at 100%, branches included.** New code needs a test
  that takes every branch, or a `# pragma: no cover - <short reason>` on one
  line.
- Tests run under xdist (`-n auto` in addopts). Pass `-n0` when debugging.
- Async tests use pytest-asyncio's auto mode.
- Model calls are disabled by default (`ALLOW_MODEL_REQUESTS = False` in
  `tests/conftest.py`). A test that reaches a model takes the
  `allow_model_requests` fixture, carries `@pytest.mark.vcr()` and runs from
  its committed cassette under `tests/cassettes/`. VCR drops the
  `authorization` header. Record one test at a time, against the real server:
  `uv run pytest tests/test_builder.py -k qwen -n0 --record-mode=rewrite`.
- Enter an agent (`async with builder(model) as agent:`) so its HTTP client
  closes. An unclosed client is a `ResourceWarning`, which the suite turns
  into an error.
- Agent tests that need no real model use pydantic-ai's `TestModel` or
  `FunctionModel`.
- Frontend: vitest with v8 coverage, 100% of `lib/` and `components/`
  including branches. `lib/*.test.ts` run in node, `components/**/*.test.tsx`
  in jsdom. The runtime tests run Monty's wasm build on Node worker threads.

## Critical Rules

- Run `ruff check` and `ty check` after Python changes
- Run `biome check` in `frontend/` after frontend changes
- Update README.md and docs when changing functionality

## Common Gotchas

Each entry is the trap and what to do.

- **Bulk rewrites:** Python one-liners, not `sed -i`. BSD sed lacks `\|`
  alternation and silently no-ops.
- **Monty caps host calls** per checkout (`max_suspensions`, 1000 by default)
  and cannot disable the cap. Set it high and let time limits govern.
- **Monty runs VFS callbacks on a thread coverage does not trace:** cover a
  callback's lines with a test that calls it directly.
- **`OpenAIProvider` sends `OPENAI_API_KEY` from the environment** to any
  `base_url` when no key is given. `chat_model` passes an explicit placeholder
  so a real key never reaches a model server, or a cassette.
- **Express output mode** (`output: express`): the model replies in text with
  `<a2ui>` (the surface in A2UI Express), `<data>` (JSON), one
  `<handler name="...">` per action, `<hook name="start">` and `<grants>` and
  `<files>` (JSON) when the app has them, each tag on a line of its own (a tag inside a value does
  not end a section). Express compiles a missing child without
  complaint (validation reports it), puts data written as `$/path = value`
  into `createSurface.dataModel` (the parser refuses it: data goes in
  `<data>`), and cannot write a check whose condition is a plain binding:
  a ticked CheckBox is `?and([$/accepted, true], "...")`, since `and` needs
  two values.
- **Muse-Glimmer on vLLM takes `chat_template_kwargs.reasoning_strength`.**
  Set it to high: a low default silently cuts tool calls.
- **Ollama takes `reasoning_effort` at the top level** of the request
  (`extra_body: {reasoning_effort: low}`), not vLLM's
  `chat_template_kwargs`.
- **Ollama's gemma4 tool-call parser drops a call holding A2UI's `@path`.**
  Gemma writes the key as `'@path'` in its native call format, the parse
  fails (`gemma4 tool call parsing failed` in Ollama's server log) and the
  reply arrives empty. Gemma models run with `output: native`.
- **`ollama-box` (tailnet) serves Ollama** at `http://ollama-box:11434/v1`. Its
  `gemma4:e4b` is GGUF Q4_K_M; the laptop's `gemma4:e4b-mlx` is a different
  quantization, so runs on the two do not pair.
- **Monty has no `io` module.** A handler parses CSV with
  `csv.DictReader(text.splitlines())`. `open()` reaches the host as `open` and then `Path.read_text` or one
  `Path.append_text` per `write()`, never as a file descriptor.
- **Monty's wasm build returns a dict as a `Map`**, a set as a `Set`, a
  tuple as an `Array` with an own `__tuple__` property, and an integer
  beyond ±2**53 as a `bigint`. `act()` turns the new state into JSON and
  refuses the rest. Unlike Python, it refuses the big integers too.
- **Create the Monty pool in the browser only.** A client component still
  renders on the server, and `Monty.create()` there fails in Node.
- **The A2UI renderer needs a browser.** Its custom elements reference
  `HTMLElement` when loaded, so `Preview` comes in through `next/dynamic` with
  `ssr: false`. Under vitest's jsdom they render, and Monty resolves to its
  Node build.
- **Next's rewrite proxy cuts a stream at about 30 s**, and a chat turn with a
  build outlasts it. The browser reaches the backend through the route handler
  in `app/api/backend/`, which streams both bodies with no timeout.
- **A proxy closes a stream that stays silent.** Node's fetch, which the
  frontend's proxy uses, gives up after 300 s without a body byte, and a build
  on qwen can take longer. The chat stream sends an SSE comment,
  `: keepalive`, after 15 s without an event.
- **pydantic-ai keeps a capability's events off AG-UI**, and refuses a
  `CustomEvent` emitted from a capability's tool. `use_app` emits a
  `CapabilityEvent`, and an `agent.on_event` listener re-emits it as the
  `app_steps` custom event. The listener makes every run of the chat agent
  stream: a `FunctionModel` for it needs a `stream_function`.
- **Monty's `externalLookup` turns an async host function into a coroutine**
  the handler must await. `act()` drives the snapshots itself
  (`feedStart`, `FunctionSnapshot.resume`/`resumeError`), so handlers call
  host functions plainly. Under `feedStart`, `time.sleep` arrives as the OS
  call `system.sleep`, an undefined name read on its own as a
  `NameLookupSnapshot`, and time spent suspended does not count against
  `LIMITS`.
- **Next writes its own `AGENTS.md`** into `frontend/` unless
  `agentRules: false` is set in `next.config.ts`.
- **ty treats `dict` as invariant:** type read-only parameters that accept
  subtype dicts as `Mapping[...]`.

## Evaluations

```bash
uv run python -m evals.build --model qwen [--limit N | --cases id,id,...] [--concurrency N] [--no-telemetry]
uv run python -m evals.pair evals/results/<treated>.jsonl evals/results/<baseline>.jsonl
```

- Ask Yiorgis before a full run. Samples need no asking while the eval is
  still changing.
- Qwen and gemma run on ollama-box's Ollama, Glimmer on gpu-box :11450. While the eval is still changing, a run is
  a sample: `--cases` names the cases, in file order (unknown or repeated ids
  are refused before anything starts). Before any run on gpu-box, tell the
  `evaluations` Claude session the endpoint, concurrency and expected
  length.
- A run checks that the endpoint serves the configured model and refuses to
  start without a Logfire token (`LOGFIRE_TOKEN`, or `.logfire/` from
  `logfire projects use`). `--no-telemetry` leaves Logfire unconfigured. `.env` is loaded.
- Each case builds an app, plays its script through the surface, and scores
  `ui_valid` (the build validated), `logic_runs` (every step ran) and
  `behaves` (`logic_runs`, every expected value at its JSON pointer, every
  expected file, and the expected `prompts` when the case gives them: as many
  prompts to `complete`, the n-th holding each text of the n-th list, and
  the expected `components` when the case gives them: for each, a component
  of that type whose props equal the ones given, a bound prop given by its
  path). A host
  call the app's grants refuse, even one the handler catches, or an app
  declaring more than the case's grants, fails `behaves`. A build that fails scores false on all three and stays in
  the denominator, with its failure kind: `invalid` (retries exhausted),
  `provider` or `error`.
- Rows go to `evals/results/<model>.<run id>.partial.jsonl` as cases finish,
  renamed to `.jsonl` when the run ends. A run without a row for every case
  raises `Incomplete` and leaves the `.partial` file. Each row carries the case `id`, the
  case `fingerprint`, the scores, the app, the final state, request and token
  counts, the retries with `retry_errors` (what each retry sent back to the
  model, from a retried output tool call or a native-output retry), and the run metadata: `git_sha`, `git_dirty`, `config_hash`,
  `model`, `model_id`, `output`, `limit`, `cases`. `evals/results/` is not
  committed.
- `evals.pair` pairs two finished runs on case id and labels each arm
  `model/output`. It refuses a `.partial` file, a file without `output` in its
  metadata, a file holding a case twice, and a shared case whose fingerprint
  differs. It compares the shared cases and names the ones in one file only.
- A case's description gives any initial list or object its expected state
  depends on as exact JSON, e.g. `/items starts as [{"name": "bread"}, ...]`,
  never in prose, and a test checks it against the reference app's data.
  An edit case takes its initial data from its start app.
- An edit case names a `start` app in `evals/reference/`, and its
  description is the change. The builder gets the start app, in the run's
  output format, then the change. Its script also presses the start app's
  buttons, so an edit that breaks one fails, and the unchanged start app must
  fail the case. The fingerprint hashes the start app's content.
- A new case gets a reference app in `evals/reference/`, and the reference
  must pass. Changing a case changes its fingerprint, so runs before and after
  do not pair on it. Fields left at their default do not count, so a new
  model field with a default leaves every fingerprint alone.

## Planning and Commits

When planning work, break the plan into **self-consistent, commitable chunks**.
Each chunk should:
- Be a logical unit that can stand on its own
- Leave the codebase in a working state
- Be small enough for meaningful review

Codex reviews every plan before implementation starts, and every chunk once it
is committed. One Codex thread per plan carries its reviews. Each finding is
judged valid, out of scope or wrong. Valid findings are fixed, and Codex checks
again until a review comes back clean.
