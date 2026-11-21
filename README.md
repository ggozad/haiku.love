# haiku.love

An open-source app builder that runs on small, open-weight models.

## Development

```bash
uv sync
uv run pytest
```

The frontend is in `frontend/`:

```bash
cd frontend
pnpm install
pnpm dev
pnpm test
```

`http://localhost:3000/preview` lists the eval's reference apps and the test
apps, and opens an App pasted as JSON (the `app` of a row in
`evals/results/*.jsonl`). Handlers run on Monty's WebAssembly build in the
browser. The preview has no host functions: a handler that calls one fails
with `NameError`.

`docker compose up --build` serves the production build at
`http://127.0.0.1:30904/preview`.

## Evaluation

```bash
uv run python -m evals.build --model gemma --cases counter,todo,signup   # a sample
uv run python -m evals.build --model gemma                              # every case
uv run python -m evals.build --model gemma-express                      # the surface in A2UI Express
uv run python -m evals.pair evals/results/<treated>.jsonl evals/results/<baseline>.jsonl
```
