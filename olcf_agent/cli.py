"""Command-line interface for olcf-agent."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from olcf_agent.langgraph_turn import TurnLimits
from olcf_agent.langgraph_turn import LangGraphTurnRunner
from olcf_agent.runtime import LoginAgentRuntime
from olcf_agent.runtime import RuntimeConfig


DEFAULT_SYSTEM_PROMPT = """You are a persistent scientific job agent.
You receive wake messages from users and from the job monitor. Use tools to
submit jobs, inspect job status, read outputs, update compact memory, and call
end_turn when the current wake is complete. Keep work bounded per wake."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="olcf-agent",
        description=(
            "Start a persistent single-agent scientific job run. The process "
            "stays in the foreground until the run is interrupted or the "
            "runtime reaches a terminal condition."
        ),
    )
    parser.add_argument("--system", default="frontier")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--query", required=True)
    parser.add_argument("--run-root", default="runs")
    parser.add_argument("--run-dir")
    parser.add_argument("--poll-interval-s", type=float, default=30.0)
    parser.add_argument("--max-tool-calls-per-wake", type=int, default=8)
    parser.add_argument("--max-wall-time-per-wake-s", type=float, default=300.0)
    parser.add_argument("--model", default=os.environ.get("OLCF_AGENT_MODEL", "gpt-4o-mini"))
    parser.add_argument("--base-url", default=os.environ.get("OLCF_AGENT_BASE_URL"))
    parser.add_argument("--api-key", default=os.environ.get("OLCF_AGENT_API_KEY"))
    parser.add_argument("--system-prompt", default=DEFAULT_SYSTEM_PROMPT)
    return parser


def run_agent(args: argparse.Namespace) -> int:
    try:
        from langchain_openai import ChatOpenAI
    except Exception as exc:
        raise RuntimeError(
            "olcf-agent requires LangGraph/LangChain dependencies. "
            "Install this package with its runtime dependencies."
        ) from exc

    run_dir = Path(args.run_dir) if args.run_dir else Path(args.run_root) / args.run_id
    model_kwargs = {}
    if args.base_url:
        model_kwargs["base_url"] = args.base_url
    if args.api_key:
        model_kwargs["api_key"] = args.api_key
    model = ChatOpenAI(model=args.model, **model_kwargs)
    scheduler = "frontier" if args.system == "frontier" else args.system
    config = RuntimeConfig(
        run_dir=run_dir.resolve(),
        run_id=args.run_id,
        system=args.system,
        scheduler=scheduler,
        poll_interval_s=args.poll_interval_s,
        limits=TurnLimits(
            max_tool_calls_per_wake=args.max_tool_calls_per_wake,
            max_wall_time_per_wake_s=args.max_wall_time_per_wake_s,
        ),
    )
    runtime = LoginAgentRuntime(
        config,
        turn_runner=LangGraphTurnRunner(
            model=model,
            system_prompt=args.system_prompt,
        ),
    )
    return runtime.run(query=args.query)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_agent(args)


if __name__ == "__main__":
    raise SystemExit(main())
