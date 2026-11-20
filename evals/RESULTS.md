# Build eval results

## 2026-11-20, commit `c0984c9`, 23 cases: an App-shaped example in the prompt

The prompt keeps the catalog's components, functions and guidelines, drops
its two examples in A2UI's message format, and shows the todo app as an
example of the App's shape. Same models, settings and config hashes as the
run below; each pair compares the same model before and after.

| Run | Model | Output | behaves | ui_valid | retries | time | vs. previous run |
|---|---|---|---|---|---|---|---|
| `qwen.f5a46b46` | qwen3.8:latest | tool | **23** | 23 | 2 | 1138 s | 21 → 23, b=2 c=0, p=0.50 |
| `gemma.5492daa1` | gemma4:e4b | native | **12** | 20 | 29 | 239 s | 12 → 12, b=2 c=2, p=1.00 |
| `glimmer-native.7d5467d4` | Muse-Glimmer-30B | native | **21** | 21 | 7 | 982 s | 21 → 21, b=2 c=2, p=1.00 |

| Tier | Qwen | gemma | Glimmer |
|---|---|---|---|
| state (4) | 4 | 4 | 3 |
| lists (4) | 4 | 0 | 4 |
| host (6) | 6 | 5 | 6 |
| screens (1) | 1 | 0 | 1 |
| complex (8) | 8 | 3 | 7 |

Failures: Qwen none. Glimmer: `tip` and `cart`, retries ran out. gemma:
`todo`, `confirm`, `assistant` (retries ran out), `poll` (no `vote` sender),
`board` (no `start` within a Card), `shopping`, `expenses`, `exchange`
(wrong state), `tabs`, `cart`, `survey` (handler errors).

- No pass rate moved significantly. Retries fell for every model: Qwen 11 →
  2, gemma 35 → 29, Glimmer 52 → 7. Glimmer no longer opens with a reply in
  the catalog's message format, and its run takes 44% less time.

## 2026-11-20, commit `ccf71cc`, 23 cases: the catalog's own examples in the prompt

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
