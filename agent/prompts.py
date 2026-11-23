"""Prompt loading. The prompt text lives in agent/prompts/*.md so it can be edited without touching Python.

    base.md      shared by both agents: role, data and privacy rules, accuracy, actions, style
    normal.md    how the Normal MCP agent uses its tools
    codemode.md  how the Code Mode agent uses search / get_schema / execute and writes the sandbox script
    chat.md      formatting guidance for the web chatbot only (`make run` does not use it)

The persona and rules are identical for both agents; only the tool-usage section differs, because the tool
surface is the thing being compared.

`TASK` is the benchmark question for `make run`; keep it in sync with ground_truth.expected_top5() and
verify.REFERENCE_CODE.
"""

from functools import cache
from pathlib import Path

from app.backend.settings import get_settings

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

TASK = (
    "Build a retention call list for the relationship managers. Find customers who (1) have a "
    "support ticket that is still open and was raised in the last 90 days, (2) saw their total "
    "balance across all accounts fall by more than 25% between three months ago and now, and "
    "(3) have at least one loan. Rank them by total outstanding loan amount and give the top 5, "
    "with each customer's churn risk, current total balance and open-ticket category. "
    "End with one line saying who to call first and why."
)


@cache
def load_prompt(name: str) -> str:
    """Read agent/prompts/<name>.md (cached; restart the server to pick up edits)."""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def system_prompt_for(mode: str, chat: bool = False) -> str:
    """base.md + the mode's tool-usage section ('normal' or 'codemode'); chat=True adds the chatbot formatting."""
    parts = [load_prompt("base"), load_prompt(mode)] + ([load_prompt("chat")] if chat else [])
    return "\n\n".join(parts).replace("{max_tool_calls}", str(get_settings().CODEMODE_MAX_TOOL_CALLS))
