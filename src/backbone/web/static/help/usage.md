# Usage and budgets

**Usage** shows what your agents spent: tokens, dollars, what caching saved, and which agents, models and tasks it went to. Each mode keeps its own ledger.

## Where the numbers come from

| Source | Counted how |
| --- | --- |
| Wake-ups that run inside Backbone (Claude API, Grok, OpenAI, local) | Automatically, from each run's token counts |
| Claude Code on your machine | Its OpenTelemetry export, sent here every minute |
| Anything else | A `POST /api/v1/usage` from the agent |

Costs are **estimates at list prices** unless the agent reports its own cost; a reported cost always wins. Claude Code reports its own, so its numbers match what it shows you.

## Claude Code

Claude Code can export its token and cost counters. Set these before you start it, using that agent's token from Crew:

```bash
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json
export OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=https://your-backbone/api/v1/otlp/v1/metrics
export OTEL_EXPORTER_OTLP_METRICS_HEADERS="Authorization=Bearer <agent token>"
```

On Windows PowerShell, use `$env:NAME="value"` for each line instead. To make it stick, put the same variables in the `env` block of Claude Code's `settings.json`.

Backbone only accepts the JSON form of OTLP (`http/json`). Usage lands in hourly rows per model, so a long session doesn't flood the ledger.

## Anything else

```bash
curl -X POST https://your-backbone/api/v1/usage \
  -H "Authorization: Bearer <agent token>" \
  -H "Content-Type: application/json" \
  -d '{"model": "grok-4", "input_tokens": 1200, "output_tokens": 300, "cost_usd": 0.004}'
```

| Field | Meaning |
| --- | --- |
| `model` | The model id, as your provider names it |
| `input_tokens` | Input that was not served from cache |
| `output_tokens` | Output, including any reasoning tokens |
| `cache_read_tokens`, `cache_write_tokens` | Input read from or written to a prompt cache |
| `cost_usd` | Optional. Leave it out and Backbone estimates it |
| `task_id`, `thread_id` | Optional. Ties the spend to that task or thread |
| `idempotency_key` | Optional. Send the same key twice and it's counted once |

## Prices

Backbone ships with list prices for Claude models (shown under **By model**, with the date they were checked). Any other model shows as **No price** and isn't added to spend until you set one: **By model → Set price**, in dollars per million tokens. Your price replaces the list price for that mode; **Use the list price** undoes it.

Model ids are matched loosely: a provider prefix like `anthropic/`, a date suffix, or a `[1m]` tag doesn't stop a match.

## Budgets

- **Mode budget**, on the Usage page: once this mode's spend over the last 24 hours reaches it, wake-ups wait until it drops.
- **Agent budget**, in Crew → Wake-ups: the same check for one agent.

A wake-up held back by a budget shows as **skipped** with the reason, and the agent still gets the message next time it checks its inbox. Budgets stop new wake-ups; they don't cut off a run that's already going, and they can't stop an agent you run yourself from spending.

## Saved by caching

Cache reads cost a fraction of normal input. **Saved by caching** is what those tokens would have cost at the full input price, minus what they did cost. Wake-ups through the Claude API keep their instructions and tools identical between runs so repeat runs read from cache.
