"""Command-line entry point. Run it through the Makefile (`make help`) or directly:

uv run python -m app.backend.main generate-data   make data      re-create the JSON files in data/
uv run python -m app.backend.main verify          make verify    no LLM: Code Mode vs ground truth
uv run python -m app.backend.main static          make static    no LLM: tool-definition token footprint
uv run python -m app.backend.main run             make run       LLM: agent in both modes, tracks tokens
uv run python -m app.backend.main run --mode codemode --save
uv run python -m app.backend.main web             make web       the chatbot UI at http://127.0.0.1:8000
uv run python -m app.backend.main serve normal    make serve-normal | serve-codemode   (MCP over stdio)
"""

import argparse
import asyncio
import json
import sys
from datetime import datetime

from app.backend.config import EXTRA_TOOL_SCALES, MODES, RESULTS_DIR


async def cmd_static(_: argparse.Namespace) -> int:
    from agent.runner import tool_footprint
    from agent.usage import TOKENIZER

    print(f"tokenizer: {TOKENIZER}\n")
    print(f"{'extra tools':>11} | {'mode':<9} | {'tools shown':>11} | {'definition tokens':>17}")
    print("-" * 58)
    for extra in EXTRA_TOOL_SCALES:
        for mode in MODES:
            n, tokens = await tool_footprint(mode, extra)
            print(f"{extra:>11} | {mode:<9} | {n:>11} | {tokens:>17,}")
    return 0


async def cmd_verify(_: argparse.Namespace) -> int:
    from agent.verify import verify

    return 0 if await verify() else 1


async def cmd_run(args: argparse.Namespace) -> int:
    from agent.ground_truth import expected_top5, score_answer
    from agent.logs import setup_logging
    from agent.runner import run_mode
    from app.backend.settings import get_settings

    modes = MODES if args.mode == "both" else (args.mode,)
    s = get_settings()
    setup_logging(s.LOG_LEVEL)

    key_var = s.missing_api_key()
    if key_var:
        print(f"error: {key_var} is empty. Add it to .env (see .env.example) and re-run.", file=sys.stderr)
        print("hint: `verify` and `static` work without any API key.", file=sys.stderr)
        return 2
    print(f"model: {s.LLM_PROVIDER}:{s.LLM_MODEL} | extra tools: {s.EXTRA_TOOLS}\n")

    truth = expected_top5()
    print("Ground truth top 5:")
    for row in truth:
        print("  ", row)
    print()

    results = []
    for mode in modes:
        r = await run_mode(mode)
        results.append(r)
        sc = score_answer(r.answer, truth)
        print(f"=== {mode} | {len(r.tools_exposed)} tools exposed | {r.elapsed_s:.1f}s ===")
        print(r.usage.format_steps())
        print(
            f"\nanswer check: {sc['ids_found']}/{sc['ids_expected']} expected customers found, "
            f"in order: {sc['in_order']}"
        )
        print(f"answer:\n{r.answer}\n")

    print("=== totals (reasoning is a subset of output; ~ means estimated) ===")
    header = (
        f"{'mode':<9} | {'LLM calls':>9} | {'tool calls':>10} | {'input':>9} | {'output':>7} | "
        f"{'reasoning':>10} | {'total':>9} | {'tool-result tokens':>18}"
    )
    print(header)
    print("-" * len(header))
    for r in results:
        t = r.usage.totals()
        mark = "~" if t["reasoning_is_estimate"] else " "
        print(
            f"{r.mode:<9} | {t['llm_calls']:>9} | {t['tool_calls']:>10} | {t['input_tokens']:>9,} | "
            f"{t['output_tokens']:>7,} | {mark}{t['reasoning_tokens']:>9,} | {t['total_tokens']:>9,} | "
            f"{t['tool_result_tokens']:>18,}"
        )

    if args.save:
        RESULTS_DIR.mkdir(exist_ok=True)
        path = RESULTS_DIR / f"run_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(
            json.dumps(
                {
                    "model": f"{s.LLM_PROVIDER}:{s.LLM_MODEL}",
                    "extra_tools": s.EXTRA_TOOLS,
                    "runs": [r.to_dict() for r in results],
                },
                indent=2,
            )
        )
        print(f"\nsaved {path}")
    return 0


async def cmd_serve(args: argparse.Namespace) -> int:
    if args.mode == "normal":
        from mcp_servers.normal_server import mcp
    else:
        from mcp_servers.codemode_server import mcp
    await mcp.run_async(show_banner=False)
    return 0


async def cmd_web(args: argparse.Namespace) -> int:
    import uvicorn

    config = uvicorn.Config("app.backend.api:app", host=args.host, port=args.port, log_level="info")
    await uvicorn.Server(config).serve()
    return 0


async def cmd_generate_data(_: argparse.Namespace) -> int:
    from scripts.generate_data import main as generate

    generate()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.backend.main", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("generate-data", help="regenerate data/*.json").set_defaults(func=cmd_generate_data)
    sub.add_parser("verify", help="LLM-free check of the scenario").set_defaults(func=cmd_verify)
    sub.add_parser("static", help="tool-definition token footprint").set_defaults(func=cmd_static)

    run = sub.add_parser("run", help="run the LangChain agent and track token usage")
    run.add_argument("--mode", choices=[*MODES, "both"], default="both")
    run.add_argument("--save", action="store_true", help="write results/run_<timestamp>.json")
    run.set_defaults(func=cmd_run)

    web = sub.add_parser("web", help="start the chatbot web app (FastAPI)")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8000)
    web.set_defaults(func=cmd_web)

    serve = sub.add_parser("serve", help="run an MCP server over stdio")
    serve.add_argument("mode", choices=MODES)
    serve.set_defaults(func=cmd_serve)
    return p


def main() -> None:
    args = build_parser().parse_args()
    sys.exit(asyncio.run(args.func(args)))


if __name__ == "__main__":
    main()
