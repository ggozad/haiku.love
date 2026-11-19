# haiku.love Project Guide

An open-source app builder that runs on small, open-weight models. A user
describes an app in chat, an agent builds it, and the app can be exported and
shipped. Built on Pydantic AI, AG-UI, A2UI and Monty, with a Next.js frontend.

An app is A2UI surfaces, Monty programs and the host functions it is granted.
Apps run in the browser, in the builder's preview and once exported: the
renderer, Monty's WebAssembly build and the host functions in TypeScript. The
Python backend runs the builder agent.

## Quick Reference

```bash
uv sync                      # Install dependencies
uv run pytest                # Run tests
uv run ty check              # Type checking
uv run ruff check && uv run ruff format   # Lint and format Python
```

## Project Structure

```
haiku/                   # NO __init__.py (implicit namespace package)
└── love/
    ├── config.py        # Config: named models from haiku.love.yaml, unknown fields rejected; load_config()
    ├── app.py           # App: data, one A2UI surface, a Monty handler per action; validation_errors(); LIMITS
    ├── host.py          # Host: deterministic read_file/write_file/fetch/complete from a Fixture, only the granted ones
    ├── runtime.py       # act(): one handler in Monty, the new state or HandlerFailed
    ├── interaction.py   # play(): Fill/Press steps through a2ui-core's headless renderer, NotReachable
    └── builder.py       # chat_model(ModelConfig); builder(): the agent whose output is a validated App; build()
haiku.love.yaml          # the models: qwen (gpu-box), gemma (local Ollama)
tests/apps/              # hand-written apps with a script and the expected state; the browser runtime runs them too
```

## The app contract

- A handler is Monty source defining `handle(state, event)`. `state` is the
  data model, `event` the action's resolved context. Its return value is the
  new state and must be a JSON object.
- Host functions are plain calls, never awaited, and an app sees only the ones
  it is granted.
- Each handler runs in its own Monty checkout under `LIMITS` (time, memory).
- A button's `action.event.name` names its handler.

## Stack

- **Agents:** `pydantic-ai-slim`. Agent features are capabilities
  (`AbstractCapability`) with their own toolsets.
- **Transport:** AG-UI (`ag-ui-protocol` on the backend, `@ag-ui/client` on the
  frontend).
- **Generated UI:** A2UI. Surfaces travel as an `a2ui-surface` activity
  (`ACTIVITY_SNAPSHOT`), and a user action comes back in
  `forwardedProps.a2uiAction.userAction`, the conventions of
  `@ag-ui/a2ui-middleware`. The model writes A2UI Express where it can, and the
  agent SDK compiles it to A2UI JSON. Every surface passes strict validation
  before the client sees it.
- **Logic:** Monty. An app's logic runs as Python in the Monty sandbox, and
  its only I/O is the host functions it is granted (files, network, a model and
  the like). Apps run on `@pydantic/monty/wasm`. The backend checks programs
  with `pydantic-monty`.
- **Models:** open-weight models behind an OpenAI-compatible API (vLLM,
  Ollama), from `gemma4:e4b` up to 120B. Qwen3.8-27B on gpu-box is the main
  target, `gemma4:e4b` on Ollama the small one. Nothing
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
- Frontend: `lib/*.test.ts` run in node, `components/**/*.test.tsx` in jsdom.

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
  so a real key never reaches gpu-box or Ollama, or a cassette.
- **Ollama's tag for the small Gemma is `gemma4:e4b-mlx`.**
- **ty treats `dict` as invariant:** type read-only parameters that accept
  subtype dicts as `Mapping[...]`.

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
