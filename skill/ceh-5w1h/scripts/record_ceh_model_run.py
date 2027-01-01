#!/usr/bin/env python3
"""Record an executor-observed CEH model run without storing hidden reasoning."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ceh_path_safety import guard_output_path


RUN_RECEIPT_VERSION = "ceh-model-run-receipt-v1"
PACKET_VERSION = "ceh-portable-task-v2"
STAGE_TASKS = {
    "extractor": "ceh_semantic_extraction",
    "critic": "ceh_independent_critic",
}


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    import hashlib

    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def write_json(value: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_receipt(
    stage: str,
    packet: dict[str, Any],
    output: dict[str, Any],
    *,
    run_id: str,
    context_id: str,
    executor: str,
    parent_extractor_run_id: str | None = None,
) -> dict[str, Any]:
    if packet.get("packet_version") != PACKET_VERSION:
        raise ValueError(f"packet_version must be {PACKET_VERSION}")
    if packet.get("task") != STAGE_TASKS[stage]:
        raise ValueError(f"packet task does not match stage {stage}")
    for label, value in (
        ("run_id", run_id),
        ("context_id", context_id),
        ("executor", executor),
    ):
        if not value.strip():
            raise ValueError(f"{label} must be non-empty")
    if stage == "extractor":
        if output.get("schema_version") != "ceh-cluster-v3":
            raise ValueError("extractor output must be ceh-cluster-v3")
    else:
        if output.get("review_schema") != "ceh-critic-delta-v2":
            raise ValueError("critic output must be ceh-critic-delta-v2")
        if not isinstance(parent_extractor_run_id, str) or not parent_extractor_run_id.strip():
            raise ValueError("critic receipt requires parent_extractor_run_id")
    receipt = {
        "receipt_version": RUN_RECEIPT_VERSION,
        "stage": stage,
        "status": "success",
        "packet_id": packet.get("packet_id"),
        "model_input_sha256": packet.get("model_input_sha256"),
        "output_sha256": sha256_json(output),
        "run_id": run_id,
        "context_id": context_id,
        "executor": executor,
    }
    if stage == "critic":
        receipt["parent_extractor_run_id"] = parent_extractor_run_id
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="Record one successful CEH model run")
    parser.add_argument("--stage", choices=tuple(STAGE_TASKS), required=True)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--model-output", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--context-id", required=True)
    parser.add_argument("--executor", required=True)
    parser.add_argument("--parent-extractor-run-id")
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()

    try:
        guard_output_path(
            args.receipt,
            {"--packet": args.packet, "--model-output": args.model_output},
            output_label="--receipt",
        )
    except ValueError as exc:
        parser.error(str(exc))

    try:
        packet = load_json(args.packet)
        output = load_json(args.model_output)
        receipt = build_receipt(
            args.stage,
            packet,
            output,
            run_id=args.run_id,
            context_id=args.context_id,
            executor=args.executor,
            parent_extractor_run_id=args.parent_extractor_run_id,
        )
        write_json(receipt, args.receipt)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(f"RUN_RECORDED: {args.stage} run={args.run_id} receipt={args.receipt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
