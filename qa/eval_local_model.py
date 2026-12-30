"""Ask one local GGUF model the 100 questions of tests/ai_eval/cases.yaml.

Counts the first planner answers that name the expected tool, are valid JSON,
and do not fit into the context. No tool runs and no database is read.

    .venv\\Scripts\\python.exe -m qa.eval_local_model C:\\models\\model.gguf
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from time import perf_counter

import yaml

from ai import changes, prompts
from ai.providers.base import GenerationRequest
from ai.providers.llama_cpp import LlamaCppProvider
from ai.router import parse_local_tool_json

CASES = Path(__file__).parent.parent / "tests" / "ai_eval" / "cases.yaml"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model", help="path of the GGUF file")
    parser.add_argument("--context", type=int, default=None, help="context size in tokens")
    parser.add_argument("--gpu-layers", type=int, default=-1)
    parser.add_argument("--free", action="store_true",
                        help="free text at temperature 0.7, as before NJO-144 (use --context 2048)")
    parser.add_argument("--answers", type=Path, help="save every answer to this JSON file")
    options = parser.parse_args()

    provider = LlamaCppProvider({
        "ai_provider": "local", "ai_local_model": options.model,
        "ai_local_context": options.context, "ai_local_gpu_layers": options.gpu_layers})
    # The planner prompt of the desktop Ask page.
    system = prompts.PLANNER_SYSTEM + changes.CHANGE_INSTRUCTIONS
    counts = dict.fromkeys(("right tool", "valid JSON", "usable tool call", "no answer"), 0)
    answers = []
    cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))
    started = perf_counter()
    for case in cases:
        result = provider.generate(GenerationRequest(
            system=system, max_tokens=256, wants_json=not options.free,
            json_grammar=prompts.planner_grammar(offer_changes=True),
            user=prompts.planner_user_prompt(case["question"], date.today(), offer_changes=True)))
        text = result.text or ""
        call = parse_local_tool_json(text)
        try:
            valid = isinstance(json.loads(text), dict)
        except ValueError:
            valid = False
        counts["valid JSON"] += valid
        counts["usable tool call"] += call is not None
        counts["right tool"] += call is not None and call["tool"] == case["expected_tool"]
        counts["no answer"] += not text
        answers.append({"question": case["question"], "expected": case["expected_tool"],
                        "answer": text, "diagnostic": result.diagnostic})
    if options.answers:
        options.answers.write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{Path(options.model).name}: {len(cases)} questions in {perf_counter() - started:.0f} s, "
          f"context {provider.capabilities.max_context}")
    for name, count in counts.items():
        print(f"  {name}: {count}")
    for diagnostic in sorted({row["diagnostic"] for row in answers} - {""}):
        print(f"  message: {diagnostic}")


if __name__ == "__main__":
    main()
