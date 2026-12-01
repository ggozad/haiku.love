import json
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from pydantic_ai import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_monty import AsyncMonty

from evals.build import (
    CASES,
    BuildCase,
    BuildFailed,
    Incomplete,
    Outcome,
    identity,
    load_cases,
    lookup,
    outcome,
    run,
    same,
    score,
    select_cases,
    shows,
)
from haiku.love.app import App, Grants
from haiku.love.builder import builder, edit_description, prompt
from haiku.love.config import ModelConfig
from haiku.love.express import to_reply
from haiku.love.interaction import Played

REFERENCE = Path(__file__).parent.parent / "evals" / "reference"


def reference(case: BuildCase) -> dict[str, Any]:
    return yaml.safe_load((REFERENCE / f"{case.id}.yaml").read_text())


def answering(app: dict[str, Any]) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, app)])

    return FunctionModel(respond)


def refusing() -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(503, "m", "busy")

    return FunctionModel(respond)


def test_case_ids_are_unique():
    ids = [case.id for case in load_cases()]

    assert len(ids) == len(set(ids)) >= 15


def test_every_case_has_a_reference():
    assert {p.stem for p in REFERENCE.glob("*.yaml")} == {c.id for c in load_cases()}


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c.id)
async def test_the_reference_app_passes_its_case(pool: AsyncMonty, case: BuildCase):
    result = await outcome(builder(answering(reference(case))), pool, case)

    assert result.failure is None, result.failure
    assert score(case, result) == {
        "ui_valid": True,
        "logic_runs": True,
        "behaves": True,
    }


def test_lookup_follows_json_pointers():
    state = {"a": [{"b/c": 1, "d~e": 2}]}

    assert lookup(state, "/a/0/b~1c") == 1
    assert lookup(state, "/a/0/d~0e") == 2
    assert lookup(state, "") == state
    for missing in ["/x", "/a/1", "/a/x", "/a/0/b~1c/z"]:
        with pytest.raises(LookupError):
            lookup(state, missing)


def counter() -> BuildCase:
    [case] = [c for c in load_cases() if c.id == "counter"]
    return case


def played(state: dict[str, Any]) -> Outcome:
    app = App.model_validate(reference(counter()))
    return Outcome(app=app, played=Played(start=state, state=state))


def test_a_wrong_value_fails_only_behaves():
    assert score(counter(), played({"count": 3})) == {
        "ui_valid": True,
        "logic_runs": True,
        "behaves": False,
    }


def test_a_missing_value_fails_only_behaves():
    assert score(counter(), played({}))["behaves"] is False


def test_a_missing_file_fails_behaves():
    [notes] = [c for c in load_cases() if c.id == "notes"]
    result = Outcome(
        app=App.model_validate(reference(notes)),
        played=Played(start={}, state={"note": "buy milk"}),
        files={},
    )

    assert score(notes, result)["behaves"] is False


async def test_a_build_that_never_validates_fails_every_score(pool: AsyncMonty):
    broken = {**reference(counter()), "handlers": {}}

    result = await outcome(builder(answering(broken), retries=1), pool, counter())

    assert result.app is None
    assert result.failure is not None
    assert result.failure.kind == "invalid"
    assert result.requests == 2
    assert result.retries == 1
    assert score(counter(), result) == {
        "ui_valid": False,
        "logic_runs": False,
        "behaves": False,
    }


async def test_a_provider_error_is_recorded(pool: AsyncMonty):
    result = await outcome(builder(refusing()), pool, counter())

    assert result.failure is not None
    assert result.failure.kind == "provider"
    assert "503" in result.failure.message


async def test_any_other_error_is_recorded(pool: AsyncMonty):
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ValueError("unexpected")

    result = await outcome(builder(FunctionModel(respond)), pool, counter())

    assert result.failure == BuildFailed(
        kind="error", message="ValueError('unexpected')"
    )


async def test_a_failing_step_fails_logic_and_behaviour(pool: AsyncMonty):
    app = reference(counter())
    app["handlers"]["decrement"] = "def handle(state, event):\n    return 1 / 0\n"

    result = await outcome(builder(answering(app)), pool, counter())

    assert result.played is not None
    assert result.played.failure is not None
    assert score(counter(), result) == {
        "ui_valid": True,
        "logic_runs": False,
        "behaves": False,
    }


async def test_run_writes_one_row_per_case_and_renames_the_file(
    pool: AsyncMonty, tmp_path: Path
):
    cases = [c for c in load_cases() if c.id in {"counter", "greeting"}]

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = "".join(
            str(part.content)
            for part in messages[0].parts
            if isinstance(part, UserPromptPart)
        )
        case = next(c for c in cases if c.description in prompt)
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, reference(case))]
        )

    path = await run(
        builder(FunctionModel(respond)),
        pool,
        cases,
        name="test",
        results=tmp_path,
        metadata={"model": "test"},
    )

    assert path.name.startswith("test.") and path.suffix == ".jsonl"
    assert not list(tmp_path.glob("*.partial.jsonl"))
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert sorted(row["id"] for row in rows) == ["counter", "greeting"]
    for row in rows:
        assert row["behaves"] is True
        assert (
            row["fingerprint"]
            == next(c for c in cases if c.id == row["id"]).fingerprint()
        )
        assert row["metadata"] == {"model": "test"}


def test_the_fingerprint_follows_the_case_definition():
    case = counter()
    changed = case.model_copy(update={"description": case.description + " More."})

    assert case.fingerprint() == counter().fingerprint()
    assert case.fingerprint() != changed.fingerprint()


def test_cases_load_from_the_repository_file():
    assert CASES.exists()


def test_same_compares_like_json():
    assert same(12, 12.0)
    assert not same(1, True)
    assert not same(True, 1)
    assert same({"a": [1, {"b": "x"}]}, {"a": [1.0, {"b": "x"}]})
    assert not same({"a": 1}, {"a": 1, "b": 2})
    assert not same([1], [1, 2])
    assert not same("1", 1)


def test_identity_records_the_revision_and_the_model():
    config = ModelConfig(model="m", base_url="http://localhost:1/v1")

    found = identity("small", config)

    assert len(found["git_sha"]) == 40
    assert isinstance(found["git_dirty"], bool)
    assert found["model"] == "small"
    assert found["model_id"] == "m"
    assert found["output"] == "tool"
    assert (
        identity("small", config.model_copy(update={"output": "native"}))["output"]
        == "native"
    )
    assert (
        found["config_hash"]
        != identity("small", config.model_copy(update={"temperature": 0.1}))[
            "config_hash"
        ]
    )


async def test_run_finishes_no_file_when_a_case_has_no_row(
    pool: AsyncMonty, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    async def broken(*args: Any) -> None:
        raise RuntimeError("play broke")

    monkeypatch.setattr("evals.build.play", broken)

    with pytest.raises(Incomplete, match="counter"):
        await run(
            builder(answering(reference(counter()))),
            pool,
            [counter()],
            name="test",
            results=tmp_path,
            metadata={},
        )

    assert not [p for p in tmp_path.iterdir() if not p.name.endswith(".partial.jsonl")]


def sequence(*apps: dict[str, Any]) -> FunctionModel:
    """Answers each request with the next app, through the output tool or as text."""
    sent: list[int] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        app = apps[min(len(sent), len(apps) - 1)]
        sent.append(1)
        if info.output_tools:
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, app)])
        return ModelResponse(parts=[TextPart(json.dumps(app))])

    return FunctionModel(respond)


@pytest.mark.parametrize("output", ["tool", "native"])
async def test_a_recovered_build_records_its_retry_and_errors(
    pool: AsyncMonty, output: Literal["tool", "native"]
):
    good = reference(counter())
    broken = {**good, "handlers": {}}

    result = await outcome(
        builder(sequence(broken, good), output=output), pool, counter()
    )

    assert result.app is not None
    assert result.retries == 1
    assert len(result.retry_errors) == 1
    assert "action 'increment' has no handler" in result.retry_errors[0]


@pytest.mark.parametrize("output", ["tool", "native"])
async def test_an_exhausted_build_records_every_retry(
    pool: AsyncMonty, output: Literal["tool", "native"]
):
    broken = {**reference(counter()), "handlers": {"increment": 1}}

    result = await outcome(
        builder(sequence(broken), retries=2, output=output), pool, counter()
    )

    assert result.failure is not None and result.failure.kind == "invalid"
    assert result.retries == 2
    assert all("increment" in error for error in result.retry_errors)
    assert len(result.retry_errors) == 2


def test_the_fingerprint_counts_only_what_the_case_writes():
    # Pinned: a field added to a step or case model with a default must not move it.
    assert counter().fingerprint() == "1a8f4d07f0e5fa00"


def assistant_case(prompts: list[list[str]] | None) -> BuildCase:
    return BuildCase.model_validate(
        {
            "id": "chat",
            "tier": "complex",
            "description": "d",
            "grants": {"complete": True},
            "script": [{"press": "send"}],
            "expect": {"state": {}, "prompts": prompts},
        }
    )


def prompted(prompts: list[str]) -> Outcome:
    return Outcome(
        app=App.model_validate(reference(counter())),
        played=Played(start={}, state={}),
        prompts=prompts,
    )


def test_prompts_left_out_are_not_checked():
    assert score(assistant_case(None), prompted(["anything"]))["behaves"] is True


@pytest.mark.parametrize(
    "prompts, behaves",
    [
        (["hi there", "hi there, hello, how are you"], True),
        (["hi there", "how are you"], False),
        (["hi there"], False),
        (["hi there", "hi there, hello, how are you", "extra"], False),
    ],
)
def test_prompts_given_must_match_in_count_and_content(
    prompts: list[str], behaves: bool
):
    case = assistant_case([["hi"], ["hi", "hello", "how are you"]])

    assert score(case, prompted(prompts))["behaves"] is behaves


def weather() -> BuildCase:
    [case] = [c for c in load_cases() if c.id == "weather"]
    return case


async def test_a_refused_host_call_fails_behaves_even_when_caught(pool: AsyncMonty):
    case = weather()
    app = reference(case)
    app["handlers"]["check"] = (
        "def handle(state, event):\n"
        "    try:\n"
        '        fetch("https://other.example/x")\n'
        "    except PermissionError:\n"
        "        pass\n"
        '    return {**state, "report": fetch("https://weather.example/" + event["city"])}\n'
    )

    result = await outcome(builder(answering(app)), pool, case)

    assert result.refused == [
        "fetch https://other.example/x: not an origin the app is granted"
    ]
    assert score(case, result) == {
        "ui_valid": True,
        "logic_runs": True,
        "behaves": False,
    }


async def test_a_call_to_an_undeclared_function_is_refused(pool: AsyncMonty):
    case = weather()
    app = {**reference(case), "grants": {}}

    result = await outcome(builder(answering(app)), pool, case)

    assert result.refused == ["fetch: not granted"]
    assert score(case, result)["logic_runs"] is False


async def test_an_app_declaring_more_than_its_case_fails_behaves(pool: AsyncMonty):
    case = weather()
    app = {
        **reference(case),
        "grants": {"fetch": ["https://weather.example"], "files": True},
    }

    result = await outcome(builder(answering(app)), pool, case)

    assert result.refused == []
    assert score(case, result) == {
        "ui_valid": True,
        "logic_runs": True,
        "behaves": False,
    }


async def test_outcome_records_the_prompts_sent_to_the_model(pool: AsyncMonty):
    [summary] = [c for c in load_cases() if c.id == "summary"]

    result = await outcome(builder(answering(reference(summary))), pool, summary)

    assert len(result.prompts) == 1
    assert "A long text about many things." in result.prompts[0]


@pytest.mark.parametrize(
    "case_id, path",
    [
        ("shopping", "items"),
        ("poll", "options"),
        ("cart", "products"),
        ("board", "todo"),
        ("confirm", "notes"),
        ("recipe", "ingredients"),
        ("survey", "counts"),
        ("pins", "places"),
        ("trip", "stops"),
    ],
)
def test_a_description_quotes_the_initial_data_its_case_depends_on(
    case_id: str, path: str
):
    [case] = [c for c in load_cases() if c.id == case_id]

    assert json.dumps(reference(case)["data"][path]) in case.description


def test_select_cases_keeps_file_order_and_strips_whitespace():
    picked = select_cases(load_cases(), " poll, counter ,signup")

    assert [c.id for c in picked] == ["counter", "poll", "signup"]


@pytest.mark.parametrize(
    "ids, message",
    [
        ("", "no case named"),
        (" , ", "no case named"),
        ("counter,nope", "unknown case 'nope'"),
        ("counter,poll,counter", "case 'counter' named twice"),
    ],
)
def test_select_cases_refuses_a_bad_selection(ids: str, message: str):
    with pytest.raises(ValueError, match=message):
        select_cases(load_cases(), ids)


def edit_case(start: str = "counter") -> BuildCase:
    return BuildCase.model_validate(
        {
            "id": "counter-reset",
            "tier": "edits",
            "start": start,
            "description": "Add a button that sends `reset`.",
            "script": [{"press": "reset"}],
            "expect": {"state": {"/count": 0}},
        }
    )


@pytest.mark.parametrize("output", ["tool", "express"])
async def test_an_edit_case_hands_the_builder_its_start_app_and_request(
    pool: AsyncMonty, builder_replying: Any, output: Literal["tool", "express"]
):
    case = edit_case()
    start = yaml.safe_load((REFERENCE / "counter.yaml").read_text())
    model, seen = builder_replying(output, start)

    await outcome(builder(model, output=output), pool, case, output)

    [request] = [
        part.content for part in seen[0][0].parts if isinstance(part, UserPromptPart)
    ]
    assert request == prompt(
        edit_description(start, case.description, output), Grants()
    )


def test_the_fingerprint_hashes_the_start_apps_content_not_its_name(tmp_path: Path):
    (tmp_path / "counter.yaml").write_text("data: {count: 0}\n")
    (tmp_path / "tally.yaml").write_text("data: {count: 0}\n")
    first = edit_case("counter").fingerprint(tmp_path)

    renamed = edit_case("tally").fingerprint(tmp_path)
    (tmp_path / "counter.yaml").write_text("data: {count: 1}\n")
    changed = edit_case("counter").fingerprint(tmp_path)

    assert renamed == first
    assert changed != first


def test_every_edit_case_starts_from_a_reference_app():
    starts = [c.start for c in load_cases() if c.start is not None]

    assert starts
    assert all((REFERENCE / f"{start}.yaml").exists() for start in starts)


@pytest.mark.parametrize("case", [c for c in load_cases() if c.start], ids=str)
async def test_the_start_app_alone_fails_its_edit_case(
    pool: AsyncMonty, case: BuildCase
):
    start = case.start_app()
    assert start is not None

    result = await outcome(builder(answering(start)), pool, case)

    assert score(case, result)["behaves"] is False


async def test_run_edits_in_the_routes_format(
    pool: AsyncMonty, tmp_path: Path, builder_replying: Any
):
    case = edit_case()
    start = yaml.safe_load((REFERENCE / "counter.yaml").read_text())
    model, seen = builder_replying("express", start)

    await run(
        builder(model, output="express"),
        pool,
        [case],
        name="test",
        results=tmp_path,
        metadata={},
        output="express",
    )

    assert to_reply(start) in str(seen[0][0].parts[-1].content)


def test_shows_finds_a_path_shown_in_a_format_string():
    def text(value: Any) -> list[dict[str, Any]]:
        return [{"id": "t", "component": "Text", "text": value}]

    count = [{"component": "Text", "text": "/count"}]
    formatted = {"@call": "formatString", "args": {"value": "${/count} places"}}

    assert shows(count, text(formatted))
    assert not shows(count, text({**formatted, "args": {"value": "${/countdown}"}}))
    assert not shows(count, text({**formatted, "args": {"value": "{/count}"}}))
    assert not shows(count, text({**formatted, "@call": "formatNumber"}))
    assert not shows(count, text({"@call": "formatString", "args": "${/count}"}))
    assert not shows(count, text({"@call": "formatString"}))
    for literal in ("\\${/count}", "\\\\${/count}", "${'${/count}'}", "${"):
        assert not shows(count, text({**formatted, "args": {"value": literal}}))
    spaced = {**formatted, "args": {"value": "${ /count } places"}}
    assert shows(count, text(spaced))
    assert not shows(count, text("/count"))


def test_shows_finds_a_component_by_its_type_and_props():
    components = [
        {
            "id": "c",
            "component": "Chart",
            "kind": "line",
            "data": {"@path": "/points"},
            "x": "day",
            "y": ["kg"],
        },
        {"id": "t", "component": "Text", "text": "Hi"},
    ]

    assert shows([], components)
    assert shows(
        [{"component": "Chart", "kind": "line", "data": "/points"}], components
    )
    assert shows(
        [{"component": "Text", "text": "Hi"}, {"component": "Chart"}], components
    )
    assert not shows([{"component": "Chart", "kind": "pie"}], components)
    assert not shows([{"component": "Chart", "data": "/other"}], components)
    assert not shows([{"component": "Chart", "y": ["kg", "x"]}], components)
    assert not shows([{"component": "Chart", "colour": "red"}], components)
    assert not shows([{"component": "Text", "text": "/points"}], components)


def test_an_expected_component_that_is_missing_fails_only_behaves():
    case = counter().model_copy(
        update={
            "expect": counter().expect.model_copy(
                update={"components": [{"component": "Chart"}]}
            )
        }
    )

    assert score(counter(), played({"count": 2}))["behaves"] is True
    assert score(case, played({"count": 2})) == {
        "ui_valid": True,
        "logic_runs": True,
        "behaves": False,
    }


def test_spending_fails_when_the_category_is_not_cleared():
    [spending] = [c for c in load_cases() if c.id == "spending"]
    app = App.model_validate(reference(spending))
    state = {
        "category": "food",
        "amount": "",
        "totals": [
            {"category": "food", "total": 20.5},
            {"category": "travel", "total": 3},
        ],
    }

    result = Outcome(app=app, played=Played(start=state, state=state))

    assert score(spending, result)["behaves"] is False
    cleared = {**state, "category": ""}
    assert (
        score(spending, Outcome(app=app, played=Played(start=cleared, state=cleared)))[
            "behaves"
        ]
        is True
    )
