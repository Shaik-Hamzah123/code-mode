# mcp-codemode

**Normal MCP vs Code Mode** on a synthetic retail-bank API. A LangChain agent runs the same questions both ways and
tracks the tokens each approach uses, and a chat page shows the two answers side by side.

- **Normal MCP:** every tool's name, description and schema is loaded into the model's context.
- **Code Mode:** the model sees three meta-tools (`search`, `get_schema`, `execute`), finds tools on demand, and writes
  one Python script that chains the calls in a sandbox. Only the final value comes back.

Both servers expose the **same 22 bank tools** from the same code, so the only difference is how they are exposed.
All data is synthetic.

## Technical blog

Read the write-up behind this project: **[MCP Is Eating Your Context Window: A Hands-On Look at Code Mode](https://www.analyticsvidhya.com/blog/2026/12/mcp-code-mode-context-window/)**

## What is Code Mode?

With normal MCP, the model calls tools directly. Every tool definition sits in its context, and every call is a round trip:
the model asks for a tool, gets the full result back, reads it, and asks for the next one. Ask for something that needs 50
lookups and all 50 results pass through the model.

**Code Mode** changes the interface. Instead of 22 (or 2,000) tools, the model gets three:

| Meta-tool | What it does |
|---|---|
| `search` | finds tools by describing what you need |
| `get_schema` | returns the exact parameters and return fields of the tools it picked |
| `execute` | runs one script that calls the tools in a sandbox |

```
Normal MCP:  model -> tool -> result -> model -> tool -> result -> model ... (every result goes through the model)
Code Mode:   model -> search -> get_schema -> execute( script: loop, call tools, filter, sum ) -> only the final value
```

The idea was published by Cloudflare in their post [Code Mode: the better way to use MCP](https://blog.cloudflare.com/code-mode/).
Their argument: models have seen a huge amount of real code but comparatively little tool-calling, so they write code better
than they call tools. So turn the tools into a code API, let the model write a short script against it, and run that script in a
sandbox. Intermediate results stay in the sandbox and never touch the model's context. Anthropic reached the same idea
independently in [Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp). This repo uses
[FastMCP's implementation](https://gofastmcp.com/docs/servers/transforms/code-mode), where the model writes Python.

**Where it should help:** large tool catalogs (definitions aren't loaded up front), many chained calls, and large intermediate
data that the script can filter or total before anything reaches the model. It also does the arithmetic in code instead of in
the model's head, which makes aggregation answers more reliable.

**Where it may not:** a simple lookup, where the discovery steps (`search`, `get_schema`) cost more than a couple of direct tool
calls, and weaker models that write broken scripts and retry. This repo exists to measure that trade-off honestly.

## Run it

You need [uv](https://docs.astral.sh/uv/) and `make`.

```bash
make install     # install dependencies
make env         # create .env, then put your API key in it (see "Choose a model")
make web         # open http://127.0.0.1:8000
```

Type one question in the box: it goes to both modes at once, and each side shows its answer, tokens, LLM calls,
tool calls and a step-by-step breakdown.

No API key is needed for `make test`, `make verify` or `make static`.

| Command | What it does |
|---|---|
| `make web` | the side-by-side chat (`PORT=9000` to change the port, `make dev` to auto-reload) |
| `make run` | the benchmark question in both modes, printing a token table (`MODE=normal\|codemode\|both`) |
| `make run-save` | same, and saves `results/run_<timestamp>.json` |
| `make verify` | checks the Code Mode script against the ground truth (no LLM) |
| `make static` | how many tokens the tool definitions take, at 0, 50 and 200 extra tools (no LLM) |
| `make check` | lint, format check and tests: the "is it done" command |
| `make data` | regenerate `data/*.json` (seeded, so the output is identical) |

`EXTRA_TOOLS=100 make web` (or `make run`) pads the catalog with fake tools from other departments, which is where
Code Mode is meant to pay off. `make` on its own lists every target.

## Choose a model

Edit `.env`. Any chat model that supports **tool calling** works. The default is `openai:gpt-5-mini`.

| Provider | `.env` settings |
|---|---|
| **OpenAI** | `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-5-mini`, `OPENAI_API_KEY=...` |
| **OpenRouter** | `LLM_PROVIDER=openai`, `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_MODEL=openai/gpt-5-mini` (or any OpenRouter model id), `OPENAI_API_KEY=<your OpenRouter key>` |
| **Groq** | `LLM_PROVIDER=openai`, `LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_MODEL=openai/gpt-oss-120b`, `OPENAI_API_KEY=<your Groq key>` |
| **Anthropic** | `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-5-5`, `ANTHROPIC_API_KEY=...` |
| **Local (Ollama, etc.)** | `LLM_PROVIDER=openai`, `LLM_BASE_URL=http://localhost:11434/v1`, `LLM_MODEL=qwen3:8b`, `OPENAI_API_KEY=ollama` |

`.env.example` has all of these ready to uncomment. OpenRouter, Groq and local servers speak the OpenAI API, so they
use `LLM_PROVIDER=openai` with a different `LLM_BASE_URL`, and the key goes in `OPENAI_API_KEY`. For any other
provider, `uv add langchain-<provider>` and set `LLM_PROVIDER` to its name.

Other settings (all optional): `LLM_TEMPERATURE`, `LLM_TIMEOUT` (seconds per request, default 120),
`LLM_KWARGS` (JSON passed to the model), `MAX_AGENT_STEPS` (default 60), `LOG_LEVEL` (`INFO` shows each step and
tool call, `DEBUG` also shows scripts and results).

Notes: small or weak models often fail at Code Mode (they write broken scripts) and results vary from run to run, so
repeat a question before drawing conclusions. OpenAI limits a request to 128 tools, so `EXTRA_TOOLS` above about 100 only
works for Code Mode there.

## What you will see

Token counts come from the provider's usage data. For each reply the page shows input, output, reasoning and cached
tokens. Cached tokens are part of input (billed at a discount), and reasoning is part of output.

Measured without any LLM (`make static` and `make verify`):

| Extra tools | Normal MCP | Code Mode |
|---|---|---|
| 0 (22 tools) | 2,685 | 484 |
| 50 (72 tools) | 8,248 | 484 |
| 200 (222 tools) | 24,935 | 484 |

That is the token cost of the tool definitions alone, before the model reads your question. The numbers used the
chars/4 estimate if tiktoken couldn't download its vocabulary. Code Mode's cost stays flat as the catalog grows. With only
22 tools the saving is small, and on a real run Code Mode is not always cheaper: it wins on questions that need many
tool calls or a lot of raw data, and it can lose on simple lookups. The benchmark question, a retention call list, takes
44 plain tool calls (11,675 characters of raw results), and the Code Mode script returns 650 characters.

## How it works

```
app/backend/    api.py (FastAPI chat API + page) · main.py (CLI) · settings.py (.env settings)
app/frontend/   the chat page (plain HTML/CSS/JS, no build step)
mcp_servers/    tools.py (the 22 tools) · normal_server.py · codemode_server.py
agent/          agent.py (builds the model and the agent) · runner.py (runs it, tracks usage) · prompts/*.md (system prompts) · usage.py (token tracking)
                tools/ (MCP -> LangChain bridge) · middleware.py (retries, parallel-call cap) · logs.py
data/           synthetic JSON, one file per resource    scripts/generate_data.py   seeded generator
tests/          unit, server, API and agent tests (no API key needed)
```

- Each mode starts its MCP server as a subprocess once at startup. Each chat message builds a LangChain agent over that
  server's tools.
- The system prompt is the same for both modes (`agent/prompts/base.md`) plus a short section on how to use their own
  tools (`normal.md` or `codemode.md`).
- The data is synthetic but consistent: a hidden "attrition" factor drives falling balances, complaints, fewer logins,
  missing salary and late loan payments. `get_churn_risk` is a transparent heuristic, not a trained model.
- Loan and investment applications (`apply_for_*`) are kept in memory only and reset when the server restarts.

## Good to know

- Code Mode is experimental (`fastmcp.experimental`, tested on FastMCP 4.2.4) and the API may change.
- One Code Mode `execute()` has a call budget: FastMCP's default is 50, and this repo sets 500 (`CODEMODE_MAX_TOOL_CALLS` in `.env`). Over budget, the script fails and the model has to retry in batches, which costs tokens.
- Don't name a top-level folder `fastmcp`: it would shadow the real library. The servers live in `mcp_servers/`.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to change things. Released under the [MIT License](LICENSE).
