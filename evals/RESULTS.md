# Build eval results

23 cases, one run per model and route, cases in file order, one request at a
time. `behaves` is the score that counts: the app validated, every scripted
step ran, and the final state, files and prompts hold what the case expects.

Each model builds by two routes. In JSON the model returns the App as JSON,
through a tool call or native structured output. In Express it writes the
surface in A2UI Express, with the data and handlers in tagged sections.

| Run | Model | Where | Output | Commit | config_hash |
|---|---|---|---|---|---|
| `qwen.f5a46b46` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | tool | `c0984c9` | `749ec41f9cfac5e9` |
| `qwen-express.2ca40c1e` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | express | `67f99ad` | `a0812481784190df` |
| `gemma.5492daa1` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | native | `c0984c9` | `cc37839e7b05598f` |
| `gemma-express.fa1ed351` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | express | `5e066c8` | `f7046742441827e7` |
| `glimmer-native.7d5467d4` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | native | `c0984c9` | `c041943d158bffb1` |
| `glimmer-express.107409b1` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | express | `67f99ad` | `e2ea472696ed5dc6` |

## behaves, by tier

| Tier | Qwen tool | Qwen express | gemma native | gemma express | Glimmer native | Glimmer express |
|---|---|---|---|---|---|---|
| state (4) | 4 | 4 | 4 | 4 | 3 | 4 |
| lists (4) | 4 | 4 | 0 | 1 | 4 | 4 |
| host (6) | 6 | 5 | 5 | 4 | 6 | 6 |
| screens (1) | 1 | 1 | 0 | 1 | 1 | 1 |
| complex (8) | 8 | 6 | 3 | 6 | 7 | 8 |
| **total (23)** | **23** | **20** | **12** | **16** | **21** | **23** |
| **success rate** | **100%** | **87%** | **52%** | **70%** | **91%** | **100%** |
| ui_valid | 23 | 23 | 20 | 17 | 21 | 23 |
| retries | 2 | 4 | 29 | 46 | 7 | 1 |
| time | 1138 s | 842 s | 239 s | 214 s | 982 s | 586 s |

## JSON against Express

`evals.pair`, Express treated, JSON baseline, exact McNemar on `behaves`:

| Model | Express wins | JSON wins | p |
|---|---|---|---|
| Qwen | 0 | 3 | 0.250 |
| gemma | 6 | 2 | 0.289 |
| Glimmer | 2 | 0 | 0.500 |

No difference is significant at 23 cases.

## Failures

| Case | Qwen express | gemma native | gemma express | Glimmer native |
|---|---|---|---|---|
| tip | | | | retries ran out |
| todo | | retries ran out | | |
| shopping | | wrong state | retries ran out | |
| poll | | no component sends `vote` | retries ran out | |
| expenses | | wrong state | wrong state | |
| weather | | | retries ran out | |
| exchange | handler `NameError`: `json` not imported | wrong state | | |
| summary | | | retries ran out | |
| tabs | | handler `TypeError` | | |
| cart | handler `TypeError: 'list' object is not an iterator` | handler `TypeError` | retries ran out | retries ran out |
| survey | | `TypeError: cannot use 'list' as a dict key` | | |
| board | handler `TypeError: 'list' object is not an iterator` | no `start` within a Card | | |
| confirm | | retries ran out | retries ran out | |
| assistant | | retries ran out | | |

Qwen tool and Glimmer express fail no case.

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
