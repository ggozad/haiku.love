# Build eval results

23 cases at commit `c0984c9`, one run per model, cases in file order, one
request at a time. `behaves` is the score that counts: the app validated,
every scripted step ran, and the final state, files and prompts hold what the
case expects.

| Run | Model | Where | Output | config_hash |
|---|---|---|---|---|
| `qwen.f5a46b46` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | tool | `749ec41f9cfac5e9` |
| `gemma.5492daa1` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | native | `cc37839e7b05598f` |
| `glimmer-native.7d5467d4` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | native | `c041943d158bffb1` |

## behaves, by tier

| Tier | Qwen | gemma | Glimmer |
|---|---|---|---|
| state (4) | 4 | 4 | 3 |
| lists (4) | 4 | 0 | 4 |
| host (6) | 6 | 5 | 6 |
| screens (1) | 1 | 0 | 1 |
| complex (8) | 8 | 3 | 7 |
| **total (23)** | **23** | **12** | **21** |
| ui_valid | 23 | 20 | 21 |
| retries | 2 | 29 | 7 |
| time | 1138 s | 239 s | 982 s |

## Failures

| Case | gemma | Glimmer |
|---|---|---|
| tip | | retries ran out |
| todo | retries ran out | |
| shopping | wrong state | |
| poll | no component sends `vote` | |
| expenses | wrong state | |
| exchange | wrong state | |
| tabs | handler `TypeError` | |
| cart | handler `TypeError` | retries ran out |
| survey | `TypeError: cannot use 'list' as a dict key` | |
| board | no `start` within a Card | |
| confirm | retries ran out | |
| assistant | retries ran out | |

Qwen fails no case.

## Notes

- Repeated runs of one model differ by a few cases, so one run separates
  Qwen and Glimmer from gemma and no further.
- gemma fails every list case. Its handlers misuse the event and the data
  model: a ChoicePicker's value (a list) as a dict key in `survey`, a
  missing value added to a number in `cart`.
- Glimmer runs with native output: with tool output it leaks its tool-call
  envelope as text (`<|start|>assistant to=final_result...`) and loses whole
  cases. vLLM does not constrain its native output, and it still reaches the
  App shape.
