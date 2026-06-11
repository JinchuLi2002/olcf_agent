# olcf-agent

Persistent single-agent runtime for OLCF-style scientific workflows.

This repository implements the architecture in [plan.md](plan.md): a restartable
runtime that receives wake messages, runs a bounded per-wake tool loop, tracks
submitted compute jobs, and persists all state to disk.

The implementation is designed for a persistent login/front-end agent. It uses a
Slurm scheduler adapter for Frontier-style systems.

## Install

Use an environment that can access your OpenAI-compatible LM endpoint and OLCF
scheduler commands:

```bash
python -m pip install -e ".[test]"
```

Configure the LM backend with environment variables, or pass the same values as
CLI flags:

```bash
export OLCF_AGENT_MODEL="gpt-4o-mini"
export OLCF_AGENT_BASE_URL="https://your-openai-compatible-endpoint/v1"
export OLCF_AGENT_API_KEY="..."
```

## Run

```bash
olcf-agent \
  --system frontier \
  --run-id frontier-astro-001 \
  --query "Run power spectrum analysis on dataset X with method Y."
```

The process stays in the foreground, polls submitted jobs, and wakes the agent
again when job status changes. Stop it with `Ctrl-C`; rerunning the same command
with the same `--run-id` resumes from durable state in the run directory.

Run state is written under `runs/<run-id>/` by default. That directory is ignored
by git because it contains local job state, artifacts, logs, and model traces.

## Development

```bash
pytest -q
```
