# haiku.love

An open-source app builder that runs on small, open-weight models.

## Development

```bash
uv sync
uv run pytest
```

## Evaluation

```bash
uv run python -m evals.build --model gemma --cases counter,todo,signup   # a sample
uv run python -m evals.build --model gemma                              # every case
uv run python -m evals.build --model gemma-express                      # the surface in A2UI Express
uv run python -m evals.pair evals/results/<treated>.jsonl evals/results/<baseline>.jsonl
```
