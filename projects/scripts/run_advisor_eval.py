#!/usr/bin/env python3
"""Run the advisor eval set (shared/evals/advisor_cases.json).

Offline (no network, no Gemini; scripted reference double):
  cd projects/shared
  uv run python ../scripts/run_advisor_eval.py --engine reference

Real Gemini (uses your configured env; spends Gemini text calls, never TTS,
never posts to Telegram):
  cd projects && set -a && source .env.development && set +a
  cd shared && uv run python ../scripts/run_advisor_eval.py --engine gemini \
      --out ../../docs/evidence/advisor-eval-gemini.json

Exit code is 1 when any case fails a check.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mekong_shared.advisor_eval import (
    CASES_PATH,
    DATA_DIR,
    load_cases,
    run_eval,
    summarize,
)
from mekong_shared.config import Settings


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", choices=["reference", "gemini"], default="reference")
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--only", nargs="*", help="case ids to run")
    parser.add_argument("--out", help="write per-case results and the summary as JSON")
    args = parser.parse_args(argv)

    cases = load_cases(Path(args.cases))
    if args.only:
        cases = [c for c in cases if c.id in set(args.only)]
    work_dir = Path(tempfile.mkdtemp(prefix="mekong-eval-"))
    settings = None
    if args.engine == "gemini":
        settings = Settings(
            repository_backend="memory",
            environment="development",
            data_dir=DATA_DIR,
            audio_dir=work_dir / "audio",
        )
        if not settings.has_gemini:
            print("Gemini is not configured (GEMINI_API_KEY or Vertex AI). Source your env first.")
            return 2
        print(f"engine=gemini models={settings.gemini_model_chain} adk={settings.advisor_use_adk}")

    results = await run_eval(cases, engine=args.engine, work_dir=work_dir, settings=settings)
    report = summarize(results)
    for r in results:
        status = "PASS" if not r.failed_checks else "FAIL " + ",".join(r.failed_checks)
        print(f"{r.case_id:32} {status}  tools={r.tools}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.out:
        payload = {
            "engine": args.engine,
            "summary": report,
            "results": [
                {
                    "case_id": r.case_id,
                    "lang": r.lang,
                    "category": r.category,
                    "checks": r.checks,
                    "details": r.details,
                    "tools": r.tools,
                    "answer": r.answer,
                }
                for r in results
            ],
        }
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
