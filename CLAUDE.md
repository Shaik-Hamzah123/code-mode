# CLAUDE.md

Project context for Claude Code. Read this first; it records what the code does, how to run it, and the
traps that already cost time. If something here disagrees with the code, trust the code and fix this file.

## What this project is

A demo and benchmark comparing **normal MCP** with **Code Mode** (FastMCP) on a synthetic retail-bank API.

- **Normal MCP**: every tool's name, description and schema is loaded into the model's context.
- **Code Mode**: the model sees 3 meta-tools (`search`, `get_schema`, `execute`), discovers tools on demand,
  and writes one Python script that chains `call_tool(...)` calls in a sandbox. Only the final value returns.
- A **LangChain agent** runs the same task against both servers and tracks input / output / reasoning tokens.
- A **FastAPI chatbot** (bank-assistant UI) lets a human try both modes and see token usage per reply.

The point is a fair, measurable comparison, so both servers expose the *same 22 tools from the same code*.
Everything is synthetic; there is no real bank data and no real customer information.

## Commands

Tooling is **uv** (never `pip install`) and **make**. `make` alone lists targets.

```bash
make install        # uv sync from uv.lock
make check          # ruff check + ruff format --check + pytest  ← the definition of "done"
make test           # pytest -q (39 tests, no API key needed)
uv run pytest tests/test_tools.py -q            # one file
uv run pytest tests/test_api.py -q -k chat      # one test by name
make lint / format
make verify         # no LLM: Code Mode reference script vs ground truth, plus normal-flow data volume
make static         # no LLM: tool-definition token footprint at 0/50/200 extra tools
make data           # regenerate data/*.json (seeded, deterministic)
make env            # create .env from .env.example if missing
make run            # LLM: agent in both modes (MODE=normal|codemode|both); needs OPENAI_API_KEY
make run-save       # same, writes results/run_<timestamp>.json
make web            # chatbot at http://127.0.0.1:8000 (HOST=, PORT=)
make dev            # chatbot with --reload on backend code
make serve-normal | serve-codemode    # an MCP server over stdio
make clean          # caches + results/*.json (keeps .venv and data/)
```

`EXTRA_TOOLS=200 make run` pads the catalog (env vars pass through make). The Makefile is only shortcuts around
`uv run python -m app.backend.main <command>`; keep recipes tab-indented.

Tests, `verify`, `static` and the web server (up to the first chat request) all work **without an API key**.
`make run` with an empty key exits with code 2 and a clear message.

## Layout

```
Makefile  pyproject.toml  uv.lock  .python-version (3.12)  .env / .env.example  CLAUDE.md  README.md
app/
  backend/   config.py   paths, constants (MODES, SERVER_MODULES), loads .env into os.environ
             settings.py typed Settings (pydantic-settings), get_settings(), missing_api_key()
             main.py     argparse CLI: generate-data | verify | static | run | web | serve
             api.py      FastAPI: lifespan, GET /api/info, POST /api/chat, app.frontend() mount
  frontend/  index.html styles.css app.js    vanilla JS, no build step
mcp_servers/ tools.py (shared tools + business logic) · normal_server.py · codemode_server.py
data/        meta customers engagement accounts transactions loans cards tickets (.json)
agent/       agent.py    build_model, build_agent (the create_agent call: model, tools, prompt, middleware)
             runner.py   AgentSession, run_mode, tool_footprint (opens the MCP server, runs the agent, tracks usage)
             tools/mcp/transport.py  server_transport (stdio subprocess launch)
             tools/bridge.py  to_langchain_tools, normalize_args, with_hints (MCP -> LangChain, fixes for model mistakes)
             middleware.py  cap_parallel_tool_calls (128/step), model and tool retries
             logs.py     setup_logging + StepLogger (per-step / per-tool log lines; LOG_LEVEL=DEBUG for args and results)
             usage.py    UsageTracker / StepUsage, count_tokens, TOKENIZER
             prompts.py  TASK, load_prompt(), system_prompt_for(mode, chat); prompt text is in agent/prompts/{base,normal,codemode,chat}.md
             ground_truth.py  expected_top5(), score_answer()
             verify.py   REFERENCE_CODE (the Code Mode script), verify()
scripts/     generate_data.py
tests/       test_tools, test_usage, test_servers, test_runner, test_api, fakes.py (ScriptedChatModel)
results/     saved runs, git-ignored
```

Python modules import as `app.backend.*`, `agent.*`, `mcp_servers.*`. The repo root is the import root
(`pythonpath = ["."]` for pytest; the subprocess servers get `PYTHONPATH` set explicitly).

## How it fits together

- `mcp_servers/tools.py` holds the bank API. `register_tools(mcp)` attaches 22 tools (and `EXTRA_TOOLS` padding
  tools) to a `FastMCP` instance. Each tool reads one JSON resource from `data/`. The plain functions
  (`balance_history`, `open_tickets_90d`, `balance_drop_3m`, `churn_score`) are reused by tests and
  `agent/ground_truth.py`, so keep them free of MCP concerns. `churn_score` is a transparent heuristic, not a model.
- `normal_server.py` = `FastMCP("RetailBank")` + `register_tools`. `codemode_server.py` adds
  `transforms=[CodeMode()]` (from `fastmcp.experimental.transforms.code_mode`).
- `agent/tools/mcp/transport.py` launches a server as a **stdio subprocess** (`server_transport`); `agent/tools/bridge.py` bridges its tools into
  LangChain `StructuredTool`s, and runs `create_agent(model, tools, system_prompt=...)`.
  `AgentSession` keeps one connection open (used by the web app); `run_mode` is the one-shot wrapper (used by the CLI).
- The model comes from `init_chat_model(settings.LLM_MODEL, model_provider=settings.LLM_PROVIDER, **kwargs)`.
- `UsageTracker.from_messages` walks the returned messages: per-AIMessage `usage_metadata` plus the token size of
  every `ToolMessage` (that second number is the "intermediate results" cost Code Mode avoids).
- `api.py`: `lifespan` opens an `AgentSession` per mode once at startup. `POST /api/chat` takes
  `{mode, messages}` and returns `{answer, usage, elapsed_s, tools_exposed}`. `app.frontend("/", directory=FRONTEND_DIR)`
  is mounted **last**; API routes win over it.
- **Prompts**: both agents get `base.md` (persona, rules, response playbooks, ~2,000 tokens, identical) plus their own tool-usage
  section (`normal.md` or `codemode.md`; the latter explains search/get_schema/execute, `await`, bare names, the call budget).
  `chat.md` adds chat formatting in the web app only. The base prompt deliberately names no tools, so Code Mode still has to discover them. Failures still get a `with_hints` hint in `to_langchain_tools`.
- The benchmark scenario (`prompts.TASK`) is a retention call list. `ground_truth.expected_top5()` computes the right
  answer straight from the data; `verify.REFERENCE_CODE` is the script a model would write in Code Mode.
  **`TASK`, `expected_top5()` and `REFERENCE_CODE` must stay in sync.**

## Settings (`.env`, see `.env.example`)

`OPENAI_API_KEY` (read by the provider SDK; `config.py` calls `load_dotenv` so it reaches `os.environ`),
`LLM_MODEL` (default `gpt-5-mini`), `LLM_BASE_URL` (OpenAI-compatible endpoint: OpenRouter, Groq, Ollama; key still goes in `OPENAI_API_KEY`), `LLM_PROVIDER` (`openai`; `langchain-anthropic` is still installed, switch back via `.env`), `LLM_TEMPERATURE` (unset by default; some
models reject it), `LLM_KWARGS` (JSON passed to `init_chat_model`), `MAX_AGENT_STEPS` (60), `LOG_LEVEL` (INFO),
`EXTRA_TOOLS` (0), `DATA_DIR`. Settings fields are UPPER_CASE, identical to the `.env` names (`settings.LLM_MODEL`); keep `LLM_*` rather than `MODEL_*` because pydantic reserves the `model_` prefix.
To add a provider: extend `API_KEY_VARS` in `settings.py`, `uv add langchain-<provider>`, update `.env.example`.

## Gotchas (each one cost real time)

1. **Never create a top-level package named `fastmcp`.** It shadows the real library. The server package is
   `mcp_servers/` for this reason.
2. **stdio subprocesses do not inherit your environment.** `server_transport` passes `EXTRA_TOOLS`, `DATA_DIR`,
   `PYTHONPATH` and `FASTMCP_LOG_LEVEL=WARNING` explicitly. Anything new the server needs must be added there.
3. **stdout is the MCP protocol channel.** Never `print()` in server code. `run(show_banner=False)` keeps it clean;
   logs go to stderr.
3a. **Namespaced tool names.** gpt-5-mini writes `functions.<tool>`. `normalize_args` (in `agent/tools/bridge.py`) strips it from
    `get_schema(tools=...)` and from `call_tool('...')` in `execute`. `get_schema` does *not* error on unknown names (it returns
    "Tools not found"), which previously made the model loop for 30 LLM calls.
4. **Code Mode sandbox shapes.** Inside `execute`, only `call_tool(name, params)` exists. Dict results arrive as-is;
   list and scalar results arrive wrapped as `{"result": ...}`. Over a plain MCP client (normal mode) lists come back
   bare, and an **empty list yields zero content blocks**, so `to_langchain_tools` returns `"[]"` rather than an empty string.
5. **`execute()` has a `call_tool` budget.** It is `CodeMode(max_tool_calls=...)`, FastMCP's own default is 50, and ours is the
   `CODEMODE_MAX_TOOL_CALLS` setting (default 500; the server reads it from the env that `server_transport` passes). The prompt
   (`codemode.md`, `{max_tool_calls}` placeholder), the retry hint and the setting must agree. The scenario needs **44** calls, so
   `scripts/generate_data.py` (ticket-open probability `0.03 + 0.28 * propensity`) was tuned to fit even FastMCP's default 50.
   This budget is a benchmark condition: say which value a result used.
6. **Code Mode is experimental** (`fastmcp.experimental`, tested on FastMCP 4.2.4). Expect API drift.
7. **Use `tool.input_schema`**, not `tool.inputSchema` (deprecated in FastMCP 4).
8. **`langchain-mcp-adapters` is deliberately not used.** 0.3.1 failed to import against the `mcp` 2.x that FastMCP 4
   installs. `to_langchain_tools` is a ~15-line bridge instead.
9. **Resolve the model inside the route, not as a dependency.** `get_model_factory` returns a factory that `chat()`
   calls after body validation. Otherwise a missing API key turns every malformed request into 503 instead of 422.
   Tests override `get_model_factory` with `app.dependency_overrides`.
10a. **Cached input.** `StepUsage.cached_tokens` is read from `usage_metadata["input_token_details"]["cache_read"]` and shown as `cached` in the
    UI. It is a subset of `input_tokens` (already counted there), billed at a discount, so never add it on top.
10. **Reasoning tokens.** Used as reported if the provider reports them separately; otherwise estimated from
    `thinking` blocks (chars/4) and flagged with `~`. Anthropic folds thinking into `output_tokens`, so reasoning is a
    *subset* of output. Never add it on top.
11. **tiktoken needs to download its vocabulary.** Offline it falls back to chars/4 and says so (`TOKENIZER`).
    Counts are approximate for non-OpenAI models either way.
12. **Data is seeded and coupled to numbers elsewhere.** Changing `generate_data.py` changes the ground truth, the
    call count (44), the `verify` figures, and the numbers quoted in `README.md` (44 calls, 11,675 chars, the
    static table 2,685 / 8,248 / 24,935 vs 484). Re-run `make verify` and `make static` and update the README.
    Never hand-edit `data/*.json`.
13. **Tool docstrings are the tool descriptions the model sees**, so they directly change token counts. Edit them deliberately.
14. **Background servers in shell tools:** use `pkill -f "[a]pp.backend.main web"` (the bracket stops the pattern
    matching its own shell). Plain `pkill -f app.backend.main` can kill the shell running it.

## Frontend (`app/frontend/`)

No framework, no build step. Model output is rendered by a small Markdown renderer in `app.js` that **escapes HTML first**
(`esc()`), so a `<script>` in a model reply is shown as text. Keep that order. The chosen mode is kept in `localStorage`
inside try/catch. Light and dark themes come from CSS variables. The repo's tests do **not** cover `app.js` behavior:
if you change it, load the page and exercise it (send a message, switch mode, trigger an error), at desktop and phone width.

## Conventions

- Python >= 3.11 (pinned 3.12). `ruff` with line length 120, rules `E F I UP B`. Run `make format` before committing.
- `pytest` with `asyncio_mode = "auto"`. Tests never need an API key: agent runs use `tests/fakes.py::ScriptedChatModel`;
  API tests override the model factory; server tests spawn the real stdio servers.
- Prefer small plain functions; keep MCP/LangChain glue out of business logic.
- Don't commit real keys. `.env` is git-ignored; the one in the repo has empty API keys.
- Don't write benchmark results into docs unless a real run produced them. The README intentionally contains **no live
  LLM numbers**, only the measured no-LLM ones.

## Common tasks

**Add or change a tool**: edit `register_tools` in `mcp_servers/tools.py` (clear docstring, typed args). Update the file→tool
table in the module docstring and in `README.md`. Tool counts are asserted in `tests/test_servers.py`, `tests/test_api.py`
and `tests/test_runner.py` (currently 22); update them. If the scenario is affected, update `ground_truth.py` and
`REFERENCE_CODE`, then `make verify`.

**Change the data**: edit `scripts/generate_data.py`, `make data`, then `make verify` (should stay ≤ 50 calls so it also fits FastMCP's default budget), `make check`,
and refresh quoted numbers (gotcha 12).

**Change a prompt**: edit `agent/prompts/*.md` (cached per process, so restart; `make dev` does not watch them). For the task: `agent/prompts.py`; keep `TASK`, `expected_top5()` and `REFERENCE_CODE` consistent.

**Add a CLI command**: add `cmd_*` and a subparser in `app/backend/main.py`, a Makefile target, the docstring list, and the README.

**Add an API route**: `app/backend/api.py`, above the `app.frontend(...)` line; add a test in `tests/test_api.py`.

## Before saying you're done

1. `make check` passes (ruff, format check, 39 tests).
2. If you touched the API or frontend: `make web PORT=8765`, then `curl` `/`, `/api/info`, and a malformed `POST /api/chat` (expect 422).
3. If you touched tools, data or prompts: `make verify` prints `matches ground truth: True`.
4. Docs and quoted numbers still match the code.

## Known limits and unverified areas

- The full agent against a **real LLM has not been run** by the author's tooling. The `create_agent` + MCP bridge +
  usage-tracking flow is covered only with `ScriptedChatModel`. Expect small fixes on the first real run, and fix them properly.
- Follow-up chat turns send earlier turns back as plain text; tool calls from previous turns are not remembered.
- Only one agent run executes at a time per mode (an `asyncio.Lock` in `AgentSession`).
- `app.frontend()` is a recent FastAPI feature (present in 0.165); check the FastAPI docs if behavior looks off.