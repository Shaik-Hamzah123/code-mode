# Contributing

Thanks for helping improve this demo. It compares **normal MCP** with **Code Mode** on a synthetic retail-bank API,
so the one rule that matters most is: **keep the comparison fair and the numbers honest**.

## Setup

You need [uv](https://docs.astral.sh/uv/) and `make`. Never use `pip install`.

```bash
make install     # uv sync from uv.lock
make env         # creates .env; add OPENAI_API_KEY (or switch provider, see .env.example)
make check       # ruff check + ruff format --check + pytest. This is the definition of "done"
```

Tests, `make verify`, `make static` and the web server (until the first chat request) all work **without an API key**.
Only `make run` and real chat messages call an LLM.

Useful commands: `make test`, `make format`, `make verify`, `make static`, `make web`, `make dev`.
Run one test with `uv run pytest tests/test_tools.py -q -k name`.

## Before you open a pull request

1. `make check` passes.
2. If you touched the API or the frontend: `make web PORT=8765`, then `curl` `/`, `/api/info`, and a malformed
   `POST /api/chat` (expect 422). The tests do not cover `app/frontend/app.js`, so load the page and use it
   (send a message, clear the chat, trigger an error) at desktop and phone width.
3. If you touched tools, data or prompts: `make verify` prints `matches ground truth: True`.
4. Docs and quoted numbers still match the code (see below).

Use small, focused pull requests and describe what you measured or tested.

## Conventions

- Python 3.11+ (pinned to 3.12). `ruff` with line length 120. Run `make format` before committing.
- Keep MCP and LangChain glue out of business logic (`mcp_servers/tools.py` plain functions are reused by tests
  and `agent/ground_truth.py`).
- Tests never need an API key: agent runs use `tests/fakes.py::ScriptedChatModel`; API tests override the model
  factory; server tests spawn the real stdio servers.
- Never `print()` in server code: stdout is the MCP protocol channel.
- Do not commit keys. `.env` is git-ignored.

## Things that are easy to break

- **Both servers expose the same tools from the same code.** Do not give one mode extra advantages. The agents share
  `agent/prompts/base.md`; only the tool-usage section differs.
- **Tool docstrings are the descriptions the model sees**, so editing them changes token counts. Edit deliberately.
- **Data is seeded and coupled to numbers elsewhere.** Changing `scripts/generate_data.py` changes the ground truth,
  the call count (the retention scenario should stay at or under 50 `call_tool` calls so it fits FastMCP's default budget), the `make verify` figures and
  the numbers quoted in `README.md`. Re-run `make verify` and `make static`, then update the README. Never hand-edit
  `data/*.json`. New datasets should use their own random generator so the existing data stays identical.
- **`TASK`, `expected_top5()` and `REFERENCE_CODE` must stay in sync.**
- **Do not put benchmark results in the docs** unless a real run produced them, and say how many runs and which model.
- Code Mode lives in `fastmcp.experimental`, so its API can change between releases.

## Common changes

- **Add or change a tool:** edit `register_tools` in `mcp_servers/tools.py` (typed arguments, a typed return, a clear
  docstring). Update the file-to-tool table in the module docstring and in `README.md`, and the tool counts asserted
  in `tests/test_servers.py`, `tests/test_api.py` and `tests/test_runner.py`.
- **Change a prompt:** edit `agent/prompts/*.md` and restart the server (prompts are cached).
- **Add a CLI command:** `cmd_*` and a subparser in `app/backend/main.py`, a Makefile target, and the README.
- **Add an API route:** `app/backend/api.py`, above the `app.frontend(...)` line, with a test in `tests/test_api.py`.
- **Add an LLM provider:** extend `API_KEY_VARS` in `app/backend/settings.py`, `uv add langchain-<provider>`, and
  update `.env.example`.

## License

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
