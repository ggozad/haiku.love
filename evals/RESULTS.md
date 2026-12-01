# Build eval results

37 cases at commit `254f2a7`, one run per model and route, cases in file
order, one request at a time. `behaves` is the score that counts: the app
validated, every scripted step ran, and the final state, files, prompts and
components hold what the case expects.

Each model builds by two routes. In JSON the model returns the App as JSON,
through a tool call or native structured output. In Express it writes the
surface in A2UI Express, with the data and handlers in tagged sections.

| Run id | Model | Server | Output | config_hash |
|---|---|---|---|---|
| `344f952b` | Inferact/Qwen3.8-27B-NVFP4 | vLLM | tool | `f1645e57916e8cc4` |
| `9197ca02` | Inferact/Qwen3.8-27B-NVFP4 | vLLM | express | `c5f46e2af2e0b6f1` |
| `50d7bf67` | thinkingmachines/Inkling-2-Mini | vLLM | tool | `b2eb40c48ec55859` |
| `ff335894` | thinkingmachines/Inkling-2-Mini | vLLM | express | `5b3fa6161686cece` |
| `31052bc4` | gemma4:e4b (7.5B Q4_K_M) | Ollama | native | `cc37839e7b05598f` |
| `5356165f` | gemma4:e4b (7.5B Q4_K_M) | Ollama | express | `f7046742441827e7` |

Qwen runs at temperature 0.6, top_p 0.95, top_k 20, min_p 0, presence
penalty 1.5, reasoning effort low and 16384 max tokens. Inkling runs at the
server's defaults with 32768 max tokens. gemma runs at Ollama's defaults.

## behaves, by tier

| Tier | Qwen tool | Qwen express | Inkling tool | Inkling express | gemma native | gemma express |
|---|---|---|---|---|---|---|
| state (4) | 4 | 4 | 4 | 4 | 4 | 4 |
| lists (4) | 4 | 4 | 4 | 4 | 0 | 1 |
| host (10) | 10 | 10 | 10 | 9 | 9 | 5 |
| screens (1) | 1 | 1 | 1 | 1 | 1 | 1 |
| charts (2) | 2 | 2 | 2 | 2 | 1 | 1 |
| maps (2) | 2 | 2 | 1 | 2 | 1 | 1 |
| complex (8) | 7 | 8 | 7 | 8 | 4 | 4 |
| edits (6) | 6 | 6 | 6 | 6 | 5 | 6 |
| **total (37)** | **36** | **37** | **35** | **36** | **25** | **23** |
| **success rate** | **97%** | **100%** | **95%** | **97%** | **68%** | **62%** |
| ui_valid | 37 | 37 | 35 | 37 | 34 | 32 |
| retries | 4 | 4 | 15 | 4 | 35 | 56 |
| time | 318 s | 236 s | 478 s | 268 s | 312 s | 280 s |

## JSON against Express

`evals.pair`, Express treated, JSON baseline, exact McNemar on `behaves`:

| Model | Express wins | JSON wins | p |
|---|---|---|---|
| Qwen | 1 | 0 | 1.000 |
| Inkling | 2 | 1 | 1.000 |
| gemma | 3 | 5 | 0.727 |

No difference is significant at 37 cases.

## Failures

| Case | Qwen tool | Inkling tool | Inkling express | gemma native | gemma express |
|---|---|---|---|---|---|
| todo | | | | handler `TypeError: list indices must be integers or slices, not NoneType` | retries ran out |
| shopping | | | | handler `TypeError: unsupported operand type(s) for +: 'NoneType' and 'int'` | |
| poll | | | | handler `TypeError: '<=' not supported between instances of 'int' and 'NoneType'` | retries ran out |
| expenses | | | | handler `TypeError: unsupported operand type(s) for +: 'int' and 'str'` | the same |
| notes | | | handler `PermissionError` on `/files` | | retries ran out |
| diary | | | | retries ran out | wrong state |
| folder | | | | | wrong state |
| summarizer | | | | | no FileUpload bound to `/file` |
| exchange | | | | | handler fetched an origin with no fixture |
| spending | | | | wrong state | wrong state |
| pins | | retries ran out | | Map's props not as expected | handler `KeyError: at` |
| signup | | | | retries ran out | |
| cart | | | | handler `KeyError: context` | retries ran out |
| survey | handler `TypeError: cannot use 'list' as a dict key` | retries ran out | | retries ran out | handler `TypeError: cannot use 'list' as a dict key` |
| board | | | | `finish` disabled by its check | handler `TypeError: 'NoneType' object is not subscriptable` |
| assistant | | | | | retries ran out |
| expenses-category | | | | wrong state | |

Qwen express fails no case.

## Notes

- Repeated runs of one model differ by a few cases, so one run per arm
  separates gemma from Qwen and Inkling and no further.
- Inkling's two exhausted builds over JSON are malformed JSON in the tool
  call, on the two longest apps (`pins`, `survey`).
- gemma's Express retries are mostly expression syntax errors in the
  surface. Its JSON retries are components missing from the tree or
  unreachable from `root`, and helper functions a hook calls without
  defining.
- `survey` fails on Qwen and gemma alike: the handler keys a dict by the
  list of ticked options.
