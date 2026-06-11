# Persistent Login-Agent Runtime Plan

## Goal

Build a persistent single-agent runtime for OLCF-style scientific workflows.

The target use case is:

1. A user gives an astrophysics or scientific analysis query.
2. A persistent logical agent runs in a front-end/login-style environment.
3. The agent reasons, stages files, submits compute jobs, tracks job status, reads results, and optionally runs lightweight analysis tools.
4. Job returns and later user messages wake the agent again.
5. Each wake runs a bounded LangGraph tool-call loop until the agent calls `end_turn` or the runtime cutoff is reached.

This is not a multi-node swarm. It does not need MPI, Redis peer exchange, cross-node placement, or agent-agent communication.

Target UX:

```bash
olcf-agent \
  --system frontier \
  --run-id frontier-astro-001 \
  --query "Run power spectrum analysis on dataset X with method Y."
```

## Core Thesis

Do not build only "a loop around LangGraph."

Build a restartable, bounded, memory-compacting job-agent runtime.

The runtime owns persistence, wake scheduling, job monitoring, event logging, and bounded state construction. LangGraph owns the per-wake tool-call loop.

## High-Level Architecture

```text
Persistent Login-Agent Runtime
  inbox watcher
  job monitor
  wake scheduler
  memory manager
  LangGraph turn runner
  event/artifact logger

Durable State
  events.jsonl
  jobs.json
  memory.json
  artifacts.json
  status.json
  tool_results.jsonl
  inbox.jsonl

Tools
  scheduler adapter
  data/artifact tools
  analysis tools

Dashboard
  reads durable state and events
```

## Wake Model

Every wake is represented as a message.

Examples:

```text
user query arrives
user sends follow-up message
job completed
job failed
job timed out
job monitor detects status change
```

Do not hard-code separate runtime paths for "initial query" vs. "later user message." Both are inbox messages. Source, timestamp, job id, and artifact refs are provenance metadata for logging and UI.

Example user wake:

```json
{
  "message_id": "msg-...",
  "sender": "user",
  "recipient": "agent",
  "content": "Run the analysis on dataset X.",
  "refs": {},
  "timestamp": 1780000000.0
}
```

Example job wake:

```json
{
  "message_id": "msg-...",
  "sender": "job-monitor",
  "recipient": "agent",
  "content": "Job 123456 completed successfully.",
  "refs": {
    "job_id": "123456",
    "stdout": "artifacts/jobs/123456/stdout.txt",
    "stderr": "artifacts/jobs/123456/stderr.txt"
  },
  "timestamp": 1780000500.0
}
```

## Per-Wake Flow

Each wake creates one bounded reasoning episode:

```text
wake message arrives
  runtime builds bounded state packet
  LangGraph loop starts
    LM reasons
    tool call
    LM observes tool result
    maybe more tool calls
    ...
    end_turn
  runtime persists updated state
sleep
```

One wake may require multiple dependent actions. For example, an initial user query may require:

```text
inspect available job templates
stage input files
submit compute job
record job id
tell runtime what to wait for
end_turn
```

A job-completion wake may require:

```text
read job output
parse logs
run lightweight analysis
decide whether to submit a follow-up job
update memory
end_turn
```

This is why each wake should run a complete tool-call loop, not just one LM call or one tool call.

## LangGraph vs. LangChain

Use LangGraph for the per-wake tool-call loop.

Reasons:

- The workflow is stateful and long-running.
- We need explicit stop behavior through `end_turn`.
- We need checkpointable state and event streaming.
- The runtime can stay simple: wake -> run graph -> persist -> sleep.

LangChain tools are still fine as the tool representation. The turn runner should be LangGraph-based.

## Concrete Bounds

"Bounded" must be explicit.

Recommended per-wake limits:

```text
max_tool_calls_per_wake: 8
max_wall_time_per_wake_s: 300
max_input_tokens: configured by model/backend
max_output_tokens: configured by model/backend
terminal_tool: end_turn
forced_cutoff: runtime records partial state and sleeps
```

The model should normally call `end_turn`. The runtime must still enforce backstops.

If a cutoff happens, append an event:

```json
{
  "event": "wake_cutoff",
  "payload": {
    "reason": "max_tool_calls_per_wake",
    "tool_calls": 8
  }
}
```

## Summary Memory

Summary memory is load-bearing.

The raw event log will grow over hours or days. The LM must not receive the full event log on every wake.

Each wake should see a bounded state packet:

```text
current wake message
campaign summary
active jobs summary
recent important messages
recent tool results
artifact index
open questions
next actions
known failures
```

Durable memory file:

```json
{
  "campaign_summary": "...",
  "completed_work": [],
  "failed_attempts": [],
  "active_hypotheses": [],
  "known_artifacts": [],
  "open_questions": [],
  "next_actions": []
}
```

Memory compaction policy:

```text
always include current wake message
always include active jobs
include last N messages
include last N tool results
include artifact index summaries, not full artifacts
summarize older completed jobs into memory.json
```

The complete evidence remains in `events.jsonl`, `jobs.json`, `tool_results.jsonl`, and artifacts. The next prompt gets compacted memory plus bounded recent context.

## Crash Recovery

The process must be restartable.

No important campaign state should live only in memory.

Source of truth:

```text
events.jsonl
jobs.json
memory.json
artifacts.json
status.json
tool_results.jsonl
```

On restart:

```text
load jobs.json
query scheduler for nonterminal jobs
reconcile scheduler status with jobs.json
load memory.json
load artifact index
append runtime_restarted event
continue polling
```

If the agent dies with jobs in flight, the restarted runtime recovers from disk plus scheduler query, then wakes the agent only when meaningful job-state changes are found.

## Durable Files

Minimum run directory:

```text
runs/<run-id>/
  events.jsonl
  inbox.jsonl
  jobs.json
  memory.json
  artifacts.json
  status.json
  tool_results.jsonl
  artifacts/
    jobs/
      <job-id>/
        submit_script.sh
        stdout.txt
        stderr.txt
        scheduler_status.json
```

## Job Monitor

The job monitor is a runtime component, not LM behavior.

Responsibilities:

```text
read jobs.json
poll scheduler for active jobs
detect status transitions
update jobs.json
append job_status_changed events
append wake messages for meaningful transitions
```

Example job record:

```json
{
  "job_id": "123456",
  "scheduler": "slurm",
  "status": "RUNNING",
  "submitted_at": 1780000000.0,
  "last_checked_at": 1780000300.0,
  "submit_script": "artifacts/jobs/123456/submit_script.sh",
  "stdout": "artifacts/jobs/123456/stdout.txt",
  "stderr": "artifacts/jobs/123456/stderr.txt",
  "wake_on": ["COMPLETED", "FAILED", "TIMEOUT"]
}
```

Polling interval should be configurable and conservative.

## Tool Layers

Separate tools by responsibility.

Scheduler adapter:

```text
submit_job
check_job_status
cancel_job
list_jobs
```

Data/artifact tools:

```text
stage_inputs
fetch_results
read_job_output
list_artifacts
register_artifact
```

Analysis tools:

```text
run_lightweight_analysis
parse_outputs
make_plot
summarize_result
```

This keeps scheduler-specific code isolated. Porting to another center should mostly mean replacing the scheduler adapter.

## Proposed Package Shape

```text
olcf_agent/
  __init__.py
  cli.py
  runtime.py
  wake.py
  memory.py
  jobs.py
  events.py
  artifacts.py
  langgraph_turn.py
  config.py
  dashboard/
  tools/
    scheduler_slurm.py
    artifacts.py
    analysis.py
  profiles/
    frontier.json
```

## MVP Scope

MVP behavior:

```text
create run directory
write initial query as inbox message
run one LangGraph turn
allow submit_job/check_job_status/read_job_output tools
write jobs.json, memory.json, events.jsonl, status.json
poll jobs until terminal status
wake agent on terminal job status
run another LangGraph turn
serve dashboard-compatible artifacts
```

MVP exclusions:

```text
multi-agent communication
MPI
Redis
dynamic subagents
cross-HPC communication
advanced memory summarization beyond a first memory.json update
```

## Acceptance Criteria

1. User can start a persistent run with one command and an initial query.
2. Initial query is represented as a normal wake message.
3. Agent runs a bounded LangGraph tool-call loop and calls `end_turn`.
4. Agent can submit a scheduler job through a tool.
5. Runtime records the job in `jobs.json`.
6. Runtime polls job status without LM involvement.
7. Job completion creates a normal wake message.
8. Agent can read job output and reason over it in a later wake.
9. Runtime can be stopped and restarted without losing active job state.
10. Dashboard can inspect messages, jobs, tool calls, memory, and artifacts.

## Implementation Phases

### Phase 1: Durable State and Event Model

Implement:

```text
events.jsonl writer
jobs.json read/write
memory.json read/write
artifacts.json read/write
inbox.jsonl append/read
status.json snapshot
```

Define one wake message schema.

### Phase 2: Single Wake Runner

Implement:

```text
build_bounded_state()
run_langgraph_turn()
end_turn tool
max_tool_calls_per_wake
max_wall_time_per_wake_s
tool_results.jsonl
```

At this point, the runtime can process one user message and sleep.

### Phase 3: Scheduler Tools

Implement a scheduler adapter interface and one concrete adapter.

Initial tool set:

```text
submit_job
check_job_status
cancel_job
read_job_output
```

### Phase 4: Job Monitor and Self-Wake

Implement:

```text
poll active jobs
detect status transitions
update jobs.json
append job wake messages
trigger LangGraph turn on job completion/failure
```

### Phase 5: Memory Compaction

Implement:

```text
memory.json update after each wake
bounded prompt state
summary of completed jobs
summary of failures
artifact index references
```

Avoid growing prompts linearly with campaign duration.

### Phase 6: Dashboard Integration

Add views for:

```text
wake messages
job table
job status transitions
tool calls
memory summary
artifacts
LangGraph turn flow
```

## Open Design Decisions

1. CLI name:
   - `olcf-agent`
   - `olcf-login-agent`

2. Inbox mechanism:
   - append-only `inbox.jsonl`
   - small local HTTP endpoint
   - both

3. Memory update ownership:
   - explicit LM tool `update_memory`
   - runtime summarizer after each wake
   - hybrid

4. Scheduler adapter target:
   - generic Slurm first
   - OLCF-specific wrapper first

5. Dashboard:
   - reuse ChemGraph-style event dashboard patterns
   - or build a smaller dedicated dashboard

## Non-Goals

```text
multi-node agent placement
agent-agent messaging
Redis peer exchange
MPI launch
dynamic subagent creation
cross-HPC exchange
```

Those belong to a multi-agent HPC swarm track, not this login-agent runtime.
