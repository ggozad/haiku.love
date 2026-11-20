# Build eval results

## 2026-11-20, commit `ccf71cc`, 23 cases

One run per model, cases in file order, one request at a time. `behaves` is
the score that counts: the app validated, every scripted step ran, and the
final state, files and prompts hold what the case expects.

| Run | Model | Where | Output | config_hash |
|---|---|---|---|---|
| `qwen.be3ad793` | qwen3.8:latest (27.3B Q4_K_M) | ollama-box, Ollama | tool | `749ec41f9cfac5e9` |
| `gemma.93cf0146` | gemma4:e4b (7.5B Q4_K_M) | ollama-box, Ollama | native | `cc37839e7b05598f` |
| `glimmer-native.3a8a66a9` | Inferact/Muse-Glimmer-30B-NVFP4-W4A4 | gpu-box :11450, vLLM | native | `c041943d158bffb1` |

### behaves, by tier

| Tier | Qwen | gemma | Glimmer |
|---|---|---|---|
| state (4) | 4 | 3 | 4 |
| lists (4) | 4 | 0 | 4 |
| host (6) | 6 | 4 | 6 |
| screens (1) | 1 | 1 | 1 |
| complex (8) | 6 | 4 | 6 |
| **total (23)** | **21** | **12** | **21** |
| ui_valid | 22 | 19 | 22 |
| retries | 11 | 35 | 52 |
| time | 2170 s | 263 s | 1758 s |

### Failures

| Case | Qwen | gemma | Glimmer |
|---|---|---|---|
| greeting | | retries ran out | |
| todo | | `TypeError: string indices must be integers` | |
| shopping | | no component sends `remove` | |
| poll | | retries ran out | |
| expenses | | wrong state | |
| exchange | | wrong state | |
| sentiment | | retries ran out | |
| cart | retries ran out | no `add` within a Card | |
| survey | | `TypeError: cannot use 'list' as a dict key` | `TypeError: cannot use 'list' as a dict key` |
| board | `TypeError: 'list' object is not an iterator` | retries ran out | |
| confirm | | | retries ran out |
| assistant | | no component sends `send` | |

### Notes

- Qwen and Glimmer tie at 21/23 and fail different cases. Single runs differ
  by several cases between repeats, so the tie says no more than that both
  are well ahead of gemma.
- In `survey`, gemma and Glimmer use the ChoicePicker's value, a list, as a
  key in `/counts`.
- Glimmer's native output is not constrained by vLLM here: its first reply
  is a JSON code block in the A2UI message format of the catalog's own
  examples, and it reaches the App shape on a retry. Most of its 52 retries
  are that.
- Glimmer with tool output leaks its tool-call envelope as text
  (`<|start|>assistant to=final_result...`) and loses whole cases, so it ran
  with native output.
- `signup` passes on all three after the builder instructions explained the
  CheckBox check.
