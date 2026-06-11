from __future__ import annotations

from pathlib import Path
import sys
import types

import pytest

import olcf_agent.cli as cli


def test_single_command_requires_query() -> None:
    parser = cli.build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["--run-id", "cli-run"])


def test_single_command_starts_persistent_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_dir = tmp_path / "cli-run"
    calls: dict[str, object] = {}

    fake_langchain_openai = types.ModuleType("langchain_openai")

    class FakeChatOpenAI:
        def __init__(self, **kwargs: object) -> None:
            calls["model_kwargs"] = kwargs

    fake_langchain_openai.ChatOpenAI = FakeChatOpenAI
    monkeypatch.setitem(sys.modules, "langchain_openai", fake_langchain_openai)

    class FakeTurnRunner:
        def __init__(self, **kwargs: object) -> None:
            calls["turn_runner_kwargs"] = kwargs

    class FakeRuntime:
        def __init__(self, config: object, *, turn_runner: object) -> None:
            calls["config"] = config
            calls["turn_runner"] = turn_runner

        def run(self, *, query: str | None = None) -> int:
            calls["query"] = query
            return 0

    monkeypatch.setattr(cli, "LangGraphTurnRunner", FakeTurnRunner)
    monkeypatch.setattr(cli, "LoginAgentRuntime", FakeRuntime)

    code = cli.main(
        [
            "--system",
            "frontier",
            "--run-id",
            "cli-run",
            "--run-dir",
            str(run_dir),
            "--query",
            "run the analysis",
        ]
    )

    assert code == 0
    assert calls["query"] == "run the analysis"
    assert calls["model_kwargs"] == {"model": "gpt-4o-mini"}
    assert calls["config"].run_id == "cli-run"  # type: ignore[attr-defined]
    assert calls["config"].run_dir == run_dir.resolve()  # type: ignore[attr-defined]
