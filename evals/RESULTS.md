# Build eval results

23 cases at commit `3c16c2f`, one run per model and route, cases in file
order, one request at a time. `behaves` is the score that counts: the app validated, every scripted
step ran, and the final state, files and prompts hold what the case expects.

Each model builds by two routes. In JSON the model returns the App as JSON,
through a tool call or native structured output. In Express it writes the
surface in A2UI Express, with the data and handlers in tagged sections.

| Run | Model | Where | Output | config_hash |
|---|---|---|---|---|
| `qwen.8ad054bd` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | tool | `749ec41f9cfac5e9` |
| `qwen-express.30aef9dd` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | express | `a0812481784190df` |
| `gemma.a3139131` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | native | `cc37839e7b05598f` |
| `gemma-express.81b4ed87` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | express | `f7046742441827e7` |
| `glimmer-native.cba483ac` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | native | `c041943d158bffb1` |
| `glimmer-express.7c17e7ca` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | express | `e2ea472696ed5dc6` |

## behaves, by tier

| Tier | Qwen tool | Qwen express | gemma native | gemma express | Glimmer native | Glimmer express |
|---|---|---|---|---|---|---|
| state (4) | 4 | 4 | 4 | 4 | 4 | 4 |
| lists (4) | 4 | 4 | 2 | 1 | 4 | 4 |
| host (6) | 6 | 6 | 5 | 6 | 6 | 6 |
| screens (1) | 1 | 1 | 1 | 0 | 1 | 1 |
| complex (8) | 8 | 8 | 4 | 1 | 8 | 8 |
| **total (23)** | **23** | **23** | **16** | **12** | **23** | **23** |
| **success rate** | **100%** | **100%** | **70%** | **52%** | **100%** | **100%** |
| ui_valid | 23 | 23 | 21 | 16 | 23 | 23 |
| retries | 4 | 4 | 25 | 49 | 2 | 0 |
| time | 1324 s | 751 s | 190 s | 232 s | 624 s | 561 s |

## JSON against Express

`evals.pair`, Express treated, JSON baseline, exact McNemar on `behaves`:

| Model | Express wins | JSON wins | p |
|---|---|---|---|
| Qwen | 0 | 0 | 1.000 |
| gemma | 2 | 6 | 0.289 |
| Glimmer | 0 | 0 | 1.000 |

No difference is significant at 23 cases.

## Failures

Only gemma fails cases.

| Case | gemma native | gemma express |
|---|---|---|
| todo | handler `TypeError: 'NoneType' object is not subscriptable` | |
| shopping | | retries ran out |
| poll | | retries ran out |
| expenses | handler `TypeError: unsupported operand type(s) for +=: 'int' and 'str'` | handler `KeyError: description` |
| weather | no component sends `check` | |
| tabs | | retries ran out |
| signup | | retries ran out |
| cart | retries ran out | retries ran out |
| survey | wrong state | handler `TypeError: cannot use 'list' as a dict key` |
| board | no `start` within a Card | no `start` within a Card |
| confirm | retries ran out | retries ran out |
| booking | | no input is bound to `/date` |
| recipe | | retries ran out |

## Notes

- Repeated runs of one model differ by a few cases, so one run per arm
  separates gemma from Qwen and Glimmer and no further.
- gemma's Express retries are mostly compile errors: expression syntax, a
  Button without an `action`, a binding on a property that takes none, and a
  Button `child` written as its label text in place of a component id.
- Glimmer runs JSON with native output: with tool output it leaks its
  tool-call envelope as text (`<|start|>assistant to=final_result...`) and
  loses whole cases. vLLM does not constrain its native output, and it still
  reaches the App shape.
