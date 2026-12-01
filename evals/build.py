"""How well a model builds working apps from a description.

    uv run python -m evals.build --model qwen [--limit N] [--concurrency N]

Each case's app is built, then its script is played through the app's
surface and the resulting state and files are checked. Per-case rows go to
evals/results/<model>.<run id>.jsonl, and the run is an experiment in Logfire.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import time
import urllib.request
import uuid
import warnings
from pathlib import Path
from typing import Any, Literal

import yaml
from a2ui.core.exceptions import A2uiError
from a2ui.core.expressions.expression_parser import ExpressionParser
from a2ui.core.resolution import MissingDataBindingWarning
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict
from pydantic_ai import (
    Agent,
    ModelResponse,
    RetryFeedbackPart,
    ToolReturnPart,
    UnexpectedModelBehavior,
    capture_run_messages,
)
from pydantic_ai.exceptions import ModelAPIError
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Evaluator, EvaluatorContext
from pydantic_monty import AsyncMonty

from haiku.love.app import App, Grants, beyond, is_binding
from haiku.love.builder import (
    build,
    builder,
    chat_model,
    edit_description,
    retry_text,
)
from haiku.love.config import ModelConfig, load_config
from haiku.love.host import Fixture, Host
from haiku.love.interaction import Played, Step, play
from haiku.love.telemetry import configure_logfire

CASES = Path(__file__).parent / "cases.yaml"
REFERENCE = Path(__file__).parent / "reference"
RESULTS = Path(__file__).parent / "results"


Output = Literal["tool", "native", "express"]


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: dict[str, Any] = {}
    files: dict[str, str] = {}
    # Left out, prompts are not checked. Given, the n-th prompt holds each text of the n-th list.
    prompts: list[list[str]] | None = None
    # Components the app must have: each a component type and props, a bound prop by its path.
    components: list[dict[str, Any]] = []


class BuildCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tier: str
    # An edit case names a reference app to start from; its description is the change.
    start: str | None = None
    description: str
    # The most the app may declare.
    grants: Grants = Grants()
    fixture: Fixture = Fixture()
    script: list[Step]
    expect: Expect

    def start_app(self, reference: Path = REFERENCE) -> dict[str, Any] | None:
        if self.start is None:
            return None
        return yaml.safe_load((reference / f"{self.start}.yaml").read_text())

    def fingerprint(self, reference: Path = REFERENCE) -> str:
        """A hash of the case as written: fields left at their default do not count, and a start app counts by its content."""
        definition = self.model_dump(mode="json", exclude={"id"}, exclude_defaults=True)
        if self.start is not None:
            definition["start"] = self.start_app(reference)
        canonical = json.dumps(definition, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class Incomplete(Exception):
    """A run finished without a row for every case."""


class BuildFailed(BaseModel):
    kind: Literal["invalid", "provider", "error"]
    message: str


class Outcome(BaseModel):
    """What a build came to. A failed build has no app and no play."""

    app: App | None = None
    failure: BuildFailed | None = None
    played: Played | None = None
    files: dict[str, str] = {}
    prompts: list[str] = []
    refused: list[str] = []
    requests: int = 0
    retries: int = 0
    retry_errors: list[str] = []
    input_tokens: int = 0
    output_tokens: int = 0
    duration: float = 0.0


def load_cases(path: Path = CASES) -> list[BuildCase]:
    return [BuildCase.model_validate(case) for case in yaml.safe_load(path.read_text())]


def select_cases(cases: list[BuildCase], ids: str) -> list[BuildCase]:
    """The cases named in a comma-separated list, in file order."""
    names = [name.strip() for name in ids.split(",") if name.strip()]
    if not names:
        raise ValueError("no case named")
    known = {case.id for case in cases}
    for name in names:
        if name not in known:
            raise ValueError(f"unknown case '{name}'")
        if names.count(name) > 1:
            raise ValueError(f"case '{name}' named twice")
    return [case for case in cases if case.id in names]


async def outcome(
    agent: Agent[AsyncMonty, App],
    pool: AsyncMonty,
    case: BuildCase,
    output: Output = "tool",
) -> Outcome:
    """Build the case's app, or change its start app, and play its script. Never raises."""
    started = time.monotonic()
    result = Outcome()
    start = case.start_app()
    description = (
        case.description
        if start is None
        else edit_description(start, case.description, output)
    )
    with capture_run_messages() as messages:
        try:
            result.app = await build(agent, pool, description, case.grants)
        except UnexpectedModelBehavior as error:
            result.failure = BuildFailed(kind="invalid", message=str(error))
        except ModelAPIError as error:
            result.failure = BuildFailed(kind="provider", message=str(error))
        except Exception as error:
            result.failure = BuildFailed(kind="error", message=repr(error))
    responses = [m for m in messages if isinstance(m, ModelResponse)]
    result.requests = len(responses)
    result.retry_errors = [
        retry_text(part)
        for message in messages
        for part in message.parts
        if (isinstance(part, ToolReturnPart) and part.outcome == "retried")
        or isinstance(part, RetryFeedbackPart)
    ]
    result.retries = len(result.retry_errors)
    result.input_tokens = sum(r.usage.input_tokens for r in responses)
    result.output_tokens = sum(r.usage.output_tokens for r in responses)
    if result.app is not None:
        host = Host(case.fixture, result.app)
        result.played = await play(pool, result.app, case.script, host)
        result.files = host.files
        result.prompts = host.prompts
        result.refused = host.refused
    result.duration = time.monotonic() - started
    return result


def lookup(state: Any, pointer: str) -> Any:
    """The value at a JSON pointer (RFC 6901). Raises LookupError when there is none."""
    if not pointer:
        return state
    value = state
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and token.isdigit() and int(token) < len(value):
            value = value[int(token)]
        else:
            raise LookupError(pointer)
    return value


def same(got: Any, expected: Any) -> bool:
    """JSON equality: numbers by value, booleans only equal booleans."""
    if isinstance(got, bool) or isinstance(expected, bool):
        return type(got) is type(expected) and got == expected
    if isinstance(expected, dict):
        return (
            isinstance(got, dict)
            and got.keys() == expected.keys()
            and all(same(got[k], expected[k]) for k in expected)
        )
    if isinstance(expected, list):
        return (
            isinstance(got, list)
            and len(got) == len(expected)
            and all(same(g, e) for g, e in zip(got, expected))
        )
    return got == expected


def holds(state: dict[str, Any], pointer: str, expected: Any) -> bool:
    try:
        return same(lookup(state, pointer), expected)
    except LookupError:
        return False


def score(case: BuildCase, result: Outcome) -> dict[str, bool]:
    ui_valid = result.app is not None
    logic_runs = (
        ui_valid and result.played is not None and result.played.failure is None
    )
    behaves = (
        logic_runs
        and result.played is not None
        and all(holds(result.played.state, p, v) for p, v in case.expect.state.items())
        and all(result.files.get(p) == v for p, v in case.expect.files.items())
        and prompted(case.expect.prompts, result.prompts)
        and not result.refused
        and result.app is not None
        and shows(case.expect.components, result.app.components)
        and not beyond(result.app.grants, case.grants)
    )
    return {"ui_valid": ui_valid, "logic_runs": logic_runs, "behaves": behaves}


def shows(expected: list[dict[str, Any]], components: list[dict[str, Any]]) -> bool:
    """Whether each expected component is among `components`: its type and each prop equal, a prop given as a /path showing that path, bound to it or in a formatString."""

    def shown(prop: Any, path: Any) -> bool:
        if is_binding(prop):
            return prop["@path"] == path
        if not isinstance(prop, dict) or prop.get("@call") != "formatString":
            return False
        args = prop.get("args")
        if not isinstance(args, dict):
            return False
        try:
            parts = ExpressionParser().parse(str(args.get("value")))
        except A2uiError:
            return False
        return {"path": path} in parts

    def matches(want: dict[str, Any], have: dict[str, Any]) -> bool:
        return all(
            key in have
            and (
                shown(have[key], value)
                if isinstance(value, str) and value.startswith("/")
                else have[key] == value
            )
            for key, value in want.items()
        )

    return all(any(matches(want, have) for have in components) for want in expected)


def prompted(expected: list[list[str]] | None, prompts: list[str]) -> bool:
    if expected is None:
        return True
    return len(prompts) == len(expected) and all(
        all(text in prompt for text in texts)
        for prompt, texts in zip(prompts, expected)
    )


class Scores(Evaluator[BuildCase, Outcome]):
    def evaluate(self, ctx: EvaluatorContext[BuildCase, Outcome]) -> dict[str, bool]:
        return score(ctx.inputs, ctx.output)


async def run(
    agent: Agent[AsyncMonty, App],
    pool: AsyncMonty,
    cases: list[BuildCase],
    *,
    name: str,
    results: Path = RESULTS,
    metadata: dict[str, Any],
    concurrency: int = 1,
    output: Output = "tool",
) -> Path:
    """Run the cases, appending a row per case as it finishes. Returns the results file."""
    run_id = uuid.uuid4().hex[:8]
    results.mkdir(parents=True, exist_ok=True)
    partial = results / f"{name}.{run_id}.partial.jsonl"

    async def task(case: BuildCase) -> Outcome:
        result = await outcome(agent, pool, case, output)
        row = {
            "id": case.id,
            "fingerprint": case.fingerprint(),
            "tier": case.tier,
            **score(case, result),
            **result.model_dump(mode="json"),
            "run_id": run_id,
            "metadata": metadata,
        }
        with partial.open("a") as f:
            f.write(json.dumps(row) + "\n")
        return result

    dataset = Dataset[BuildCase, Outcome, Any](
        name="build",
        cases=[Case(name=case.id, inputs=case) for case in cases],
        evaluators=[Scores()],
    )
    await dataset.evaluate(
        task,
        name=name,
        max_concurrency=concurrency,
        metadata={**metadata, "run_id": run_id},
        progress=False,
    )
    written = (
        {json.loads(line)["id"] for line in partial.read_text().splitlines()}
        if partial.exists()
        else set()
    )
    missing = [case.id for case in cases if case.id not in written]
    if missing:
        raise Incomplete(f"no row for {', '.join(missing)}; rows so far in {partial}")
    final = results / f"{name}.{run_id}.jsonl"
    partial.rename(final)
    return final


def identity(name: str, config: ModelConfig) -> dict[str, Any]:
    """What a run ran on: the revision, the model and its settings."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    return {
        "git_sha": git("rev-parse", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "config_hash": hashlib.sha256(config.model_dump_json().encode()).hexdigest()[
            :16
        ],
        "model": name,
        "model_id": config.model,
        "output": config.output,
    }


async def main(argv: list[str]) -> None:  # pragma: no cover - needs a real model
    parser = argparse.ArgumentParser(prog="evals.build")
    parser.add_argument("--model", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--cases", help="comma-separated case ids, for a sample")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--no-telemetry", action="store_true")
    args = parser.parse_args(argv)
    if args.cases is not None and args.limit is not None:
        sys.exit("Pass --cases or --limit, not both.")
    try:
        cases = (
            select_cases(load_cases(), args.cases)
            if args.cases is not None
            else load_cases()[: args.limit]
        )
    except ValueError as error:
        sys.exit(str(error))

    load_dotenv()
    # A binding to a path the data model does not hold yet is normal before a fill.
    warnings.filterwarnings("ignore", category=MissingDataBindingWarning)
    if not args.no_telemetry and not configure_logfire():
        sys.exit("No Logfire token: set LOGFIRE_TOKEN or pass --no-telemetry.")
    config = load_config().models[args.model]
    with urllib.request.urlopen(
        f"{config.base_url.rstrip('/')}/models", timeout=10
    ) as r:
        served = json.load(r)
    if config.model not in {m["id"] for m in served["data"]}:
        sys.exit(f"{config.base_url} does not serve {config.model}.")
    metadata = {
        **identity(args.model, config),
        "limit": args.limit,
        "cases": [case.id for case in cases],
    }
    print(
        f"{args.model} ({config.model}) at {metadata['git_sha'][:12]}"
        f"{' dirty' if metadata['git_dirty'] else ''}, {len(cases)} cases"
    )
    async with (
        AsyncMonty() as pool,
        builder(chat_model(config), output=config.output) as agent,
    ):
        path = await run(
            agent,
            pool,
            cases,
            name=args.model,
            metadata=metadata,
            concurrency=args.concurrency,
            output=config.output,
        )
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for key in ("ui_valid", "logic_runs", "behaves"):
        passed = sum(r[key] for r in rows)
        print(f"{key}: {passed}/{len(rows)} ({passed / len(rows):.0%})")
    print(path)


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main(sys.argv[1:]))
