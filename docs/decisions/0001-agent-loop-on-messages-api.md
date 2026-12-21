# 0001. Hand-written agent loop on the Anthropic Messages API

Date: 2026-12-21 · Status: accepted

## Context
The orchestrator needs custom tools over our own Postgres, per-step token/cost logging, exact
control of prompt-cache breakpoints, streaming to the web UI, and approvals that can arrive hours
later from Telegram.

## Options
- **Claude Agent SDK**: Claude Code as a library. It runs the Claude Code binary, ships file/shell
  tools and loads `.claude/` config. Built for coding/filesystem agents. Its permission hooks
  expect a synchronous answer during the run.
- **SDK tool runner** (`client.beta.messages.tool_runner`): less code, but the docs recommend the
  manual loop when you need human-in-the-loop approval or custom logging. We need both.
- **Managed Agents**: Anthropic hosts the loop and a sandbox. All our tools are local DB calls;
  it adds session-runtime billing and keeps session history server-side, which is a poor fit for
  private personal data.
- **Hand-written loop** on `client.messages.stream(...)`.

## Decision
Hand-written loop. External actions are not awaited in the loop; they create approvals (see
architecture.md, Safety model). Sub-agents are the same loop with a different prompt, tool set
and `FAST_MODEL`.

## Consequences
- We own retries, stop reasons (`refusal`, `max_tokens`, `pause_turn`), and history handling.
- Model-specific rules to respect (current default `claude-opus-5-5`): thinking can't be
  disabled (tune `effort`); forced `tool_choice` is rejected (steer via prompt); thinking blocks
  must be replayed unchanged, so history is append-only.
