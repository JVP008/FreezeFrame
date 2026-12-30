"""CLI entrypoint for FreezeFrame independent evaluation.

Produces versioned JSON conforming to ``GET /api/v1/evaluations`` (schema_version="evaluation-v1").
Runnable via either:
    python -m evaluation.cli ...
    python -m evaluation.runner ...
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import EvaluationError
from .runner import run_custom_evaluation, run_ibm_transfer_coverage_evaluation
from .schema import (
    DEFAULT_REVIEW_BUDGET_PER_HOUR,
    CustomAnswerKey,
    EvaluationCandidate,
    IbmAnswerKey,
    MethodName,
    MethodRankingOutput,
    RankedScore,
    ensure_utc,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise EvaluationError(f"Expected JSON object in {path}.")
    return data


def _parse_precomputed_outputs(raw: dict[str, Any]) -> dict[MethodName, MethodRankingOutput]:
    outputs: dict[MethodName, MethodRankingOutput] = {}
    methods_block = raw.get("methods", raw)
    if not isinstance(methods_block, dict):
        raise EvaluationError("Rankings JSON must contain a dict of method outputs.")
    for method_key, entry in methods_block.items():
        if not isinstance(entry, dict):
            raise EvaluationError(f"Ranking entry for {method_key!r} must be an object.")
        as_of = ensure_utc(entry["as_of"], field_name=f"rankings[{method_key}].as_of")
        scores = tuple(
            RankedScore(
                case_id=s["case_id"],
                score=s["score"],
                as_of=ensure_utc(s.get("as_of", entry["as_of"]), field_name="score.as_of"),
                first_alert_at=(
                    ensure_utc(s["first_alert_at"], field_name="score.first_alert_at")
                    if s.get("first_alert_at") is not None
                    else None
                ),
            )
            for s in entry["scores"]
        )
        outputs[method_key] = MethodRankingOutput(
            requested_method=entry.get("requested_method", method_key),
            actual_method=entry.get("actual_method", method_key),
            scores=scores,
            as_of=as_of,
            candidate_pool_sha256=entry.get("candidate_pool_sha256"),
            model_version=entry.get("model_version"),
            feature_version=entry.get("feature_version"),
            model_available=entry.get("model_available"),
            fallback_used=bool(entry.get("fallback_used", False)),
            fallback_reason=entry.get("fallback_reason"),
            runtime_ms=entry.get("runtime_ms"),
            warnings=tuple(entry.get("warnings", ())),
        )
    return outputs


def _run_from_bundle(
    *,
    scope: str,
    candidates_data: dict[str, Any],
    answer_key_data: dict[str, Any],
    rankings_data: dict[str, Any],
    budget_per_hour: int,
    allow_budget_override: bool,
    allow_demo_run: bool,
):
    candidates = [EvaluationCandidate.from_dict(c) for c in candidates_data["candidates"]]
    precomputed = _parse_precomputed_outputs(rankings_data)
    methods = tuple(precomputed.keys())
    run_id = candidates_data["run_id"]
    evaluation_id = candidates_data.get("evaluation_id", f"eval-{run_id}")
    split = candidates_data.get("split", "synthetic_fixture")
    is_synthetic = bool(candidates_data.get("is_synthetic", False)) or bool(
        answer_key_data.get("is_synthetic", False)
    )
    as_of = ensure_utc(candidates_data["as_of"]) if candidates_data.get("as_of") else None

    if scope == "custom_case_ranking":
        answer_key = CustomAnswerKey.from_dict(answer_key_data)
        return run_custom_evaluation(
            run_id=run_id,
            evaluation_id=evaluation_id,
            candidates=candidates,
            answer_key=answer_key,
            window_start=ensure_utc(candidates_data["window_start"], field_name="window_start"),
            window_end=ensure_utc(candidates_data["window_end"], field_name="window_end"),
            as_of=as_of,
            methods=methods,
            precomputed_outputs=precomputed,
            review_budget_per_hour=budget_per_hour,
            allow_budget_override=allow_budget_override,
            allow_demo_run=allow_demo_run,
            split=split,
            is_synthetic=is_synthetic,
            source=candidates_data.get("source", "custom_csv"),
            source_metadata=candidates_data.get("source_metadata"),
        )
    if scope == "ibm_transfer_coverage":
        answer_key = IbmAnswerKey.from_dict(answer_key_data)
        return run_ibm_transfer_coverage_evaluation(
            run_id=run_id,
            evaluation_id=evaluation_id,
            candidates=candidates,
            answer_key=answer_key,
            context_start=ensure_utc(candidates_data["context_start"], field_name="context_start"),
            context_end=ensure_utc(candidates_data["context_end"], field_name="context_end"),
            window_start=(
                ensure_utc(candidates_data["window_start"])
                if candidates_data.get("window_start")
                else None
            ),
            window_end=(
                ensure_utc(candidates_data["window_end"])
                if candidates_data.get("window_end")
                else None
            ),
            as_of=as_of,
            methods=methods,
            precomputed_outputs=precomputed,
            review_budget_per_hour=budget_per_hour,
            allow_budget_override=allow_budget_override,
            allow_demo_run=allow_demo_run,
            split=split,
            is_synthetic=is_synthetic,
            source=candidates_data.get("source", "ibm_amlworld"),
            source_metadata=candidates_data.get("source_metadata"),
        )
    raise EvaluationError(f"Unsupported scope: {scope!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evaluation.cli",
        description="Run FreezeFrame independent evaluation and output versioned JSON.",
    )
    parser.add_argument(
        "--scope",
        choices=("custom_case_ranking", "ibm_transfer_coverage"),
        default="custom_case_ranking",
        help="Evaluation scope (strictly separates custom ring ranking from IBM transfer coverage).",
    )
    parser.add_argument(
        "--synthetic-fixture",
        action="store_true",
        help="Run the built-in clearly labeled SYNTHETIC fixture for offline smoke testing.",
    )
    parser.add_argument("--candidates", type=Path, help="Path to label-free candidates JSON.")
    parser.add_argument("--answer-key", type=Path, help="Path to held-out answer-key JSON.")
    parser.add_argument("--rankings", type=Path, help="Path to frozen method rankings JSON.")
    parser.add_argument(
        "--budget-per-hour",
        type=int,
        default=DEFAULT_REVIEW_BUDGET_PER_HOUR,
        help="Maximum reviews per method per UTC hour (SRS EV-02 default cap: 5).",
    )
    parser.add_argument(
        "--allow-budget-override",
        action="store_true",
        help="Explicitly allow budget > 5 (recorded in report warnings).",
    )
    parser.add_argument(
        "--allow-demo-run",
        action="store_true",
        help="Allow run_id='demo' (disabled by default per SRS EV-01).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional path to write JSON report. Prints to stdout if omitted.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.synthetic_fixture:
            fixture_name = (
                "synthetic_custom_at05.json"
                if args.scope == "custom_case_ranking"
                else "synthetic_ibm_smoke.json"
            )
            bundle = _load_json(FIXTURES_DIR / fixture_name)
            candidates_data = bundle["candidates_payload"]
            answer_key_data = bundle["answer_key_payload"]
            rankings_data = bundle["rankings_payload"]
        else:
            if not (args.candidates and args.answer_key and args.rankings):
                parser.error(
                    "Provide --candidates, --answer-key, and --rankings (or use --synthetic-fixture)."
                )
            candidates_data = _load_json(args.candidates)
            answer_key_data = _load_json(args.answer_key)
            rankings_data = _load_json(args.rankings)

        report = _run_from_bundle(
            scope=args.scope,
            candidates_data=candidates_data,
            answer_key_data=answer_key_data,
            rankings_data=rankings_data,
            budget_per_hour=args.budget_per_hour,
            allow_budget_override=args.allow_budget_override,
            allow_demo_run=args.allow_demo_run,
        )
        rendered = report.to_json(indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered + "\n", encoding="utf-8")
        else:
            sys.stdout.write(rendered + "\n")
        return 0
    except EvaluationError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
