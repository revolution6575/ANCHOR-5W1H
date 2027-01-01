#!/usr/bin/env python3
"""Apply a compact critic delta and emit a closed-lineage review receipt."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


PACKET_VERSION = "ceh-portable-task-v2"
REVIEW_SCHEMA = "ceh-critic-delta-v2"
RECEIPT_VERSION = "ceh-critic-result-receipt-v1"
RUN_RECEIPT_VERSION = "ceh-model-run-receipt-v1"
STATUSES = {"passed", "revised", "needs_human_review"}


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(value: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def ensure_distinct_paths(paths: dict[str, Path]) -> None:
    seen: dict[Path, str] = {}
    for label, path in paths.items():
        resolved = path.resolve()
        if resolved in seen:
            raise ValueError(f"{label} aliases {seen[resolved]}: {resolved}")
        seen[resolved] = label


def validate_issue_list(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise ValueError("critic issues must be an array")
    result: list[dict[str, str]] = []
    for index, issue in enumerate(value):
        if not isinstance(issue, dict):
            raise ValueError(f"critic issue {index} must be an object")
        code = issue.get("Code")
        message = issue.get("Message")
        if not isinstance(code, str) or not code.strip():
            raise ValueError(f"critic issue {index}.Code must be non-empty")
        if not isinstance(message, str) or not message.strip():
            raise ValueError(f"critic issue {index}.Message must be non-empty")
        result.append({"Code": code, "Message": message})
    return result


def validate_changes(value: Any) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("critic changes must be an array of strings")
    return list(value)


def validate_run_receipts(
    extractor_run: dict[str, Any],
    critic_run: dict[str, Any],
    extractor_packet: dict[str, Any],
    critic_packet: dict[str, Any],
    candidate: dict[str, Any],
    review: dict[str, Any],
) -> None:
    for stage, receipt, packet, output_hash in (
        ("extractor", extractor_run, extractor_packet, sha256_json(candidate)),
        ("critic", critic_run, critic_packet, sha256_json(review)),
    ):
        if receipt.get("receipt_version") != RUN_RECEIPT_VERSION:
            raise ValueError(f"{stage} run receipt_version must be {RUN_RECEIPT_VERSION}")
        if receipt.get("stage") != stage or receipt.get("status") != "success":
            raise ValueError(f"{stage} run receipt stage/status mismatch")
        if receipt.get("packet_id") != packet.get("packet_id"):
            raise ValueError(f"{stage} run packet_id mismatch")
        if receipt.get("model_input_sha256") != packet.get("model_input_sha256"):
            raise ValueError(f"{stage} run model_input hash mismatch")
        if receipt.get("output_sha256") != output_hash:
            raise ValueError(f"{stage} run output hash mismatch")
        for field in ("run_id", "context_id", "executor"):
            if not isinstance(receipt.get(field), str) or not receipt[field].strip():
                raise ValueError(f"{stage} run receipt {field} must be non-empty")
    if extractor_run["run_id"] == critic_run["run_id"]:
        raise ValueError("extractor and critic run_id must differ")
    if extractor_run["context_id"] == critic_run["context_id"]:
        raise ValueError("extractor and critic context_id must differ")
    if critic_run.get("parent_extractor_run_id") != extractor_run["run_id"]:
        raise ValueError("critic run receipt does not reference the extractor run")


def apply_review(
    candidate: dict[str, Any],
    review: dict[str, Any],
    critic_packet: dict[str, Any],
) -> dict[str, Any]:
    if candidate.get("schema_version") != "ceh-cluster-v3":
        raise ValueError("candidate schema_version must be ceh-cluster-v3")
    candidate_records = candidate.get("records")
    if not isinstance(candidate_records, list) or len(candidate_records) != 1:
        raise ValueError("candidate must contain exactly one record")
    if not isinstance(candidate_records[0], dict):
        raise ValueError("candidate record must be an object")

    if critic_packet.get("packet_version") != PACKET_VERSION:
        raise ValueError(f"critic packet_version must be {PACKET_VERSION}")
    if critic_packet.get("task") != "ceh_independent_critic":
        raise ValueError("critic packet task mismatch")
    if critic_packet.get("candidate") != candidate:
        raise ValueError("critic packet candidate differs from supplied candidate")

    candidate_hash = sha256_json(candidate)
    if critic_packet.get("candidate_sha256") != candidate_hash:
        raise ValueError("critic packet candidate hash mismatch")
    critic_payload = {
        "candidate": critic_packet.get("candidate"),
        "annotation_hints": critic_packet.get("annotation_hints"),
        "preflight_issues": critic_packet.get("preflight_issues", []),
    }
    if critic_packet.get("critic_payload_sha256") != sha256_json(critic_payload):
        raise ValueError("critic packet payload hash mismatch")
    mapping_receipt = critic_packet.get("annotation_mapping_receipt")
    expected_mapping_hash = (
        sha256_json(mapping_receipt) if mapping_receipt is not None else None
    )
    if critic_packet.get("annotation_mapping_receipt_sha256") != expected_mapping_hash:
        raise ValueError("critic annotation mapping receipt hash mismatch")
    if critic_packet.get("annotation_hints") is not None and mapping_receipt is None:
        raise ValueError("critic annotation hints lack a mapping receipt")
    annotation_audit = critic_packet.get("annotation_audit")
    if not isinstance(annotation_audit, dict) or (
        critic_packet.get("annotation_audit_sha256") != sha256_json(annotation_audit)
    ):
        raise ValueError("critic annotation audit hash mismatch")
    if review.get("review_schema") != REVIEW_SCHEMA:
        raise ValueError(f"review_schema must be {REVIEW_SCHEMA}")
    if review.get("critic_packet_id") != critic_packet.get("packet_id"):
        raise ValueError("review critic_packet_id mismatch")
    if review.get("critic_payload_sha256") != critic_packet.get("critic_payload_sha256"):
        raise ValueError("review critic payload hash mismatch")
    if review.get("candidate_sha256") != candidate_hash:
        raise ValueError("review candidate hash mismatch")

    raw_record = critic_packet.get("record")
    if not isinstance(raw_record, dict):
        raise ValueError("critic packet raw record missing")
    record_id = raw_record.get("Id")
    record_text = raw_record.get("Text")
    if review.get("record_id") != record_id:
        raise ValueError("review record_id mismatch")

    status = review.get("status")
    if status not in STATUSES:
        raise ValueError(f"invalid critic status: {status!r}")
    issues = validate_issue_list(review.get("issues"))
    changes = validate_changes(review.get("changes"))
    corrected = review.get("corrected_record")
    if status == "passed" and corrected is not None:
        raise ValueError("passed review must not supply corrected_record")
    if status == "passed" and (issues or changes):
        raise ValueError("passed review must have empty issues and changes")
    if status == "revised" and not isinstance(corrected, dict):
        raise ValueError("revised review must supply corrected_record")
    if status == "revised" and (not issues or not changes):
        raise ValueError("revised review must describe at least one issue and change")
    if corrected is not None and not isinstance(corrected, dict):
        raise ValueError("corrected_record must be an object or null")
    if status == "revised" and isinstance(corrected, dict):
        candidate_semantics = copy.deepcopy(candidate_records[0])
        corrected_semantics = copy.deepcopy(corrected)
        candidate_semantics.pop("Review", None)
        corrected_semantics.pop("Review", None)
        if corrected_semantics == candidate_semantics:
            raise ValueError("revised review must materially change the candidate record")

    selected_record = copy.deepcopy(corrected if corrected is not None else candidate_records[0])
    if selected_record.get("Id") != record_id or selected_record.get("Text") != record_text:
        raise ValueError("corrected record must preserve exact Id and Text")
    selected_record["Review"] = {
        "Mode": "independent_agent",
        "Status": status,
        "Reviewer": "semantic_critic_delta_v2",
        "Issues_Found": issues,
        "Changes_Made": changes,
    }
    result = copy.deepcopy(candidate)
    result["records"] = [selected_record]
    return result


def build_receipt(
    candidate: dict[str, Any],
    review: dict[str, Any],
    critic_packet: dict[str, Any],
    reviewed: dict[str, Any],
    extractor_run: dict[str, Any],
    critic_run: dict[str, Any],
) -> dict[str, Any]:
    return {
        "receipt_version": RECEIPT_VERSION,
        "critic_packet_id": critic_packet["packet_id"],
        "critic_payload_sha256": critic_packet["critic_payload_sha256"],
        "critic_model_input_sha256": critic_packet["model_input_sha256"],
        "candidate_sha256": sha256_json(candidate),
        "critic_review_sha256": sha256_json(review),
        "reviewed_output_sha256": sha256_json(reviewed),
        "record_id": critic_packet["record_id"],
        "status": review["status"],
        "annotation_mapping_receipt_sha256": critic_packet.get(
            "annotation_mapping_receipt_sha256"
        ),
        "annotation_audit_sha256": critic_packet.get("annotation_audit_sha256"),
        "extractor_run_receipt_sha256": sha256_json(extractor_run),
        "critic_run_receipt_sha256": sha256_json(critic_run),
        "extractor_run_id": extractor_run["run_id"],
        "critic_run_id": critic_run["run_id"],
        "fresh_context_identity_distinct": (
            extractor_run["context_id"] != critic_run["context_id"]
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply ceh-critic-delta-v2 review")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--extractor-packet", type=Path, required=True)
    parser.add_argument("--critic-packet", type=Path, required=True)
    parser.add_argument("--critic-review", type=Path, required=True)
    parser.add_argument("--extractor-run-receipt", type=Path, required=True)
    parser.add_argument("--critic-run-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()

    try:
        ensure_distinct_paths(
            {
                "--candidate": args.candidate,
                "--extractor-packet": args.extractor_packet,
                "--critic-packet": args.critic_packet,
                "--critic-review": args.critic_review,
                "--extractor-run-receipt": args.extractor_run_receipt,
                "--critic-run-receipt": args.critic_run_receipt,
                "--output": args.output,
                "--receipt": args.receipt,
            }
        )
        candidate = load_json(args.candidate)
        extractor_packet = load_json(args.extractor_packet)
        critic_packet = load_json(args.critic_packet)
        review = load_json(args.critic_review)
        extractor_run = load_json(args.extractor_run_receipt)
        critic_run = load_json(args.critic_run_receipt)
        if not all(
            isinstance(value, dict)
            for value in (
                candidate,
                extractor_packet,
                critic_packet,
                review,
                extractor_run,
                critic_run,
            )
        ):
            raise ValueError("candidate, packet, review, and run receipts must be objects")
        if critic_packet.get("extractor_packet_id") != extractor_packet.get("packet_id"):
            raise ValueError("critic packet does not reference the supplied extractor packet")
        validate_run_receipts(
            extractor_run,
            critic_run,
            extractor_packet,
            critic_packet,
            candidate,
            review,
        )
        reviewed = apply_review(candidate, review, critic_packet)
        receipt = build_receipt(
            candidate,
            review,
            critic_packet,
            reviewed,
            extractor_run,
            critic_run,
        )
        write_json(reviewed, args.output)
        write_json(receipt, args.receipt)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"REVIEW_APPLIED: {receipt['record_id']} status={receipt['status']} "
        f"receipt={args.receipt}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
