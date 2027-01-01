#!/usr/bin/env python3
"""Validate reviewed CEH output and close portable-v2 packet/result lineage."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from apply_critic_review import (  # noqa: E402
    PACKET_VERSION,
    RECEIPT_VERSION,
    apply_review,
    validate_run_receipts,
)


STRUCTURAL_VALIDATOR = SCRIPT_DIR / "validate_ceh_cluster_output.py"
RISK_VALIDATOR = SCRIPT_DIR / "validate_ceh_cluster_semantic_output.py"
PROTOCOL_PATHS = {
    ("extractor", "compact"): SCRIPT_DIR.parent / "references" / "extractor-protocol-compact.md",
    ("extractor", "full"): SCRIPT_DIR.parent / "references" / "extractor-protocol.md",
    ("critic", "compact"): SCRIPT_DIR.parent / "references" / "critic-protocol-compact.md",
    ("critic", "full"): SCRIPT_DIR.parent / "references" / "critic-protocol.md",
}
APPROVED_REVIEW_STATUSES = {"passed", "revised"}
GATE_VERSION = "ceh-portable-release-gate-v2"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_json(path: Path, *, require_ceh: bool = True) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("top-level JSON must be an object")
    if require_ceh:
        if value.get("schema_version") != "ceh-cluster-v3":
            raise ValueError("schema_version must be ceh-cluster-v3")
        if not isinstance(value.get("records"), list):
            raise ValueError("records must be an array")
    return value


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


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def record_id(record: Any, index: int) -> str:
    if isinstance(record, dict) and isinstance(record.get("Id"), str):
        return record["Id"]
    return f"record-{index}"


def issue_targets_record(issue_record_id: Any, target: str) -> bool:
    if not isinstance(issue_record_id, str):
        return False
    if issue_record_id == "<document>":
        return True
    return issue_record_id == target or issue_record_id.startswith(f"{target}/")


def review_reasons(record: Any) -> list[str]:
    if not isinstance(record, dict):
        return ["RECORD_NOT_OBJECT"]
    review = record.get("Review")
    if not isinstance(review, dict):
        return ["REVIEW_MISSING"]
    reasons: list[str] = []
    if review.get("Mode") != "independent_agent":
        reasons.append("INDEPENDENT_REVIEW_REQUIRED")
    if review.get("Status") not in APPROVED_REVIEW_STATUSES:
        reasons.append(f"REVIEW_STATUS_NOT_APPROVED:{review.get('Status')}")
    return reasons


def validate_protocol(packet: dict[str, Any], kind: str, reasons: list[str]) -> str | None:
    profile = packet.get("protocol_profile")
    path = PROTOCOL_PATHS.get((kind, profile))
    prefix = f"TRACE_{kind.upper()}"
    if path is None:
        reasons.append(f"{prefix}_PROTOCOL_PROFILE")
        return None
    protocol = path.read_text(encoding="utf-8")
    expected_hash = sha256_text(protocol)
    if packet.get("protocol_sha256") != expected_hash:
        reasons.append(f"{prefix}_PROTOCOL_HASH")
    expected_id = f"{kind}-{profile}-v2" if kind == "critic" else f"extractor-{profile}-v2"
    if packet.get("protocol_id") != expected_id:
        reasons.append(f"{prefix}_PROTOCOL_ID")
    return protocol


def trace_reasons(
    source: dict[str, Any],
    extractor_packet: dict[str, Any],
    critic_packet: dict[str, Any],
    critic_review: dict[str, Any],
    critic_receipt: dict[str, Any],
    extractor_run: dict[str, Any],
    critic_run: dict[str, Any],
) -> list[str]:
    records = source.get("records")
    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
        return ["TRACE_ONE_RECORD_REQUIRED"]

    final_record = records[0]
    record = {"Id": final_record.get("Id"), "Text": final_record.get("Text")}
    if not isinstance(record["Id"], str) or not isinstance(record["Text"], str):
        return ["TRACE_FINAL_RECORD_INVALID"]
    expected_record_hash = sha256_json(record)
    reasons: list[str] = []

    if extractor_packet.get("packet_version") != PACKET_VERSION:
        reasons.append("TRACE_EXTRACTOR_PACKET_VERSION")
    if extractor_packet.get("task") != "ceh_semantic_extraction":
        reasons.append("TRACE_EXTRACTOR_TASK")
    if extractor_packet.get("record") != record:
        reasons.append("TRACE_EXTRACTOR_RECORD")
    if extractor_packet.get("record_sha256") != expected_record_hash:
        reasons.append("TRACE_EXTRACTOR_RECORD_HASH")
    extractor_protocol = validate_protocol(extractor_packet, "extractor", reasons)

    extractor_hints = extractor_packet.get("annotation_hints")
    expected_hint_hash = sha256_json(extractor_hints) if extractor_hints is not None else None
    if extractor_packet.get("annotation_hints_sha256") != expected_hint_hash:
        reasons.append("TRACE_EXTRACTOR_ANNOTATION_HASH")
    extractor_mapping_receipt = extractor_packet.get("annotation_mapping_receipt")
    expected_mapping_hash = (
        sha256_json(extractor_mapping_receipt)
        if extractor_mapping_receipt is not None
        else None
    )
    if extractor_packet.get("annotation_mapping_receipt_sha256") != expected_mapping_hash:
        reasons.append("TRACE_EXTRACTOR_MAPPING_RECEIPT_HASH")
    if extractor_hints is not None and extractor_mapping_receipt is None:
        reasons.append("TRACE_EXTRACTOR_MAPPING_RECEIPT_MISSING")
    extractor_audit = extractor_packet.get("annotation_audit")
    if not isinstance(extractor_audit, dict) or (
        extractor_audit.get("mapping_receipt_sha256") != expected_mapping_hash
    ):
        reasons.append("TRACE_EXTRACTOR_ANNOTATION_AUDIT")
    expected_audit_hash = (
        sha256_json(extractor_audit) if isinstance(extractor_audit, dict) else None
    )
    if extractor_packet.get("annotation_audit_sha256") != expected_audit_hash:
        reasons.append("TRACE_EXTRACTOR_ANNOTATION_AUDIT_HASH")
    if extractor_protocol is not None:
        extractor_task: dict[str, Any] = {"record": record}
        if extractor_hints is not None:
            extractor_task["annotation_hints"] = extractor_hints
        expected_input = (
            f"{extractor_protocol.rstrip()}\n\nTASK={canonical_json(extractor_task)}\n"
        )
        if extractor_packet.get("model_input") != expected_input:
            reasons.append("TRACE_EXTRACTOR_MODEL_INPUT")
        if extractor_packet.get("model_input_sha256") != sha256_text(expected_input):
            reasons.append("TRACE_EXTRACTOR_MODEL_INPUT_HASH")
    extractor_contract = extractor_packet.get("execution_contract")
    if not isinstance(extractor_contract, dict):
        reasons.append("TRACE_EXTRACTOR_CONTRACT")
    else:
        if extractor_contract.get("records_per_call") != 1:
            reasons.append("TRACE_EXTRACTOR_RECORD_COUNT")
        if extractor_contract.get("send_to_model") != "model_input_only":
            reasons.append("TRACE_EXTRACTOR_MODEL_INPUT_SCOPE")
        if extractor_contract.get("write_substitute_extractor") is not False:
            reasons.append("TRACE_SUBSTITUTE_EXTRACTOR_FORBIDDEN")
        if extractor_contract.get("lexical_role_assignment") is not False:
            reasons.append("TRACE_LEXICAL_ROLE_ASSIGNMENT_FORBIDDEN")

    if critic_packet.get("packet_version") != PACKET_VERSION:
        reasons.append("TRACE_CRITIC_PACKET_VERSION")
    if critic_packet.get("task") != "ceh_independent_critic":
        reasons.append("TRACE_CRITIC_TASK")
    if critic_packet.get("record") != record:
        reasons.append("TRACE_CRITIC_RECORD")
    if critic_packet.get("record_sha256") != expected_record_hash:
        reasons.append("TRACE_CRITIC_RECORD_HASH")
    if critic_packet.get("extractor_packet_id") != extractor_packet.get("packet_id"):
        reasons.append("TRACE_EXTRACTOR_CRITIC_LINK")
    if critic_packet.get("annotation_hints") != extractor_hints:
        reasons.append("TRACE_CRITIC_ANNOTATION_CONTEXT")
    if critic_packet.get("annotation_hints_sha256") != expected_hint_hash:
        reasons.append("TRACE_CRITIC_ANNOTATION_HASH")
    if critic_packet.get("annotation_mapping_receipt") != extractor_mapping_receipt:
        reasons.append("TRACE_CRITIC_MAPPING_RECEIPT")
    if critic_packet.get("annotation_mapping_receipt_sha256") != expected_mapping_hash:
        reasons.append("TRACE_CRITIC_MAPPING_RECEIPT_HASH")
    if critic_packet.get("annotation_audit") != extractor_audit:
        reasons.append("TRACE_CRITIC_ANNOTATION_AUDIT")
    if critic_packet.get("annotation_audit_sha256") != expected_audit_hash:
        reasons.append("TRACE_CRITIC_ANNOTATION_AUDIT_HASH")
    critic_protocol = validate_protocol(critic_packet, "critic", reasons)

    candidate = critic_packet.get("candidate")
    if not isinstance(candidate, dict):
        reasons.append("TRACE_CRITIC_CANDIDATE")
    elif critic_packet.get("candidate_sha256") != sha256_json(candidate):
        reasons.append("TRACE_CRITIC_CANDIDATE_HASH")
    critic_payload = {
        "candidate": critic_packet.get("candidate"),
        "annotation_hints": critic_packet.get("annotation_hints"),
        "preflight_issues": critic_packet.get("preflight_issues", []),
    }
    expected_payload_hash = sha256_json(critic_payload)
    if critic_packet.get("critic_payload_sha256") != expected_payload_hash:
        reasons.append("TRACE_CRITIC_PAYLOAD_HASH")
    if critic_protocol is not None and isinstance(candidate, dict):
        critic_task = {
            "critic_packet_id": critic_packet.get("packet_id"),
            "critic_payload_sha256": expected_payload_hash,
            "record_id": record["Id"],
            "candidate_sha256": sha256_json(candidate),
            **critic_payload,
        }
        expected_input = (
            f"{critic_protocol.rstrip()}\n\nTASK={canonical_json(critic_task)}\n"
        )
        if critic_packet.get("model_input") != expected_input:
            reasons.append("TRACE_CRITIC_MODEL_INPUT")
        if critic_packet.get("model_input_sha256") != sha256_text(expected_input):
            reasons.append("TRACE_CRITIC_MODEL_INPUT_HASH")
    critic_contract = critic_packet.get("execution_contract")
    if not isinstance(critic_contract, dict):
        reasons.append("TRACE_CRITIC_CONTRACT")
    else:
        if critic_contract.get("records_per_call") != 1:
            reasons.append("TRACE_CRITIC_RECORD_COUNT")
        if critic_contract.get("fresh_context_required") is not True:
            reasons.append("TRACE_FRESH_CRITIC_REQUIRED")
        if critic_contract.get("send_to_model") != "model_input_only":
            reasons.append("TRACE_CRITIC_MODEL_INPUT_SCOPE")
        if critic_contract.get("response_schema") != "ceh-critic-delta-v2":
            reasons.append("TRACE_CRITIC_RESPONSE_SCHEMA")

    if isinstance(candidate, dict):
        try:
            validate_run_receipts(
                extractor_run,
                critic_run,
                extractor_packet,
                critic_packet,
                candidate,
                critic_review,
            )
            expected_reviewed = apply_review(candidate, critic_review, critic_packet)
            if expected_reviewed != source:
                reasons.append("TRACE_REVIEWED_OUTPUT_MISMATCH")
        except (ValueError, KeyError):
            reasons.append("TRACE_CRITIC_REVIEW_INVALID")

    if critic_receipt.get("receipt_version") != RECEIPT_VERSION:
        reasons.append("TRACE_CRITIC_RECEIPT_VERSION")
    if critic_receipt.get("critic_packet_id") != critic_packet.get("packet_id"):
        reasons.append("TRACE_CRITIC_RECEIPT_PACKET")
    if critic_receipt.get("critic_payload_sha256") != critic_packet.get("critic_payload_sha256"):
        reasons.append("TRACE_CRITIC_RECEIPT_PAYLOAD")
    if critic_receipt.get("critic_model_input_sha256") != critic_packet.get("model_input_sha256"):
        reasons.append("TRACE_CRITIC_RECEIPT_MODEL_INPUT")
    if critic_receipt.get("candidate_sha256") != critic_packet.get("candidate_sha256"):
        reasons.append("TRACE_CRITIC_RECEIPT_CANDIDATE")
    if critic_receipt.get("critic_review_sha256") != sha256_json(critic_review):
        reasons.append("TRACE_CRITIC_RECEIPT_REVIEW")
    if critic_receipt.get("reviewed_output_sha256") != sha256_json(source):
        reasons.append("TRACE_CRITIC_RECEIPT_OUTPUT")
    if critic_receipt.get("record_id") != record["Id"]:
        reasons.append("TRACE_CRITIC_RECEIPT_RECORD")
    if critic_receipt.get("status") != critic_review.get("status"):
        reasons.append("TRACE_CRITIC_RECEIPT_STATUS")
    if critic_receipt.get("annotation_mapping_receipt_sha256") != expected_mapping_hash:
        reasons.append("TRACE_CRITIC_RECEIPT_MAPPING")
    if critic_receipt.get("annotation_audit_sha256") != expected_audit_hash:
        reasons.append("TRACE_CRITIC_RECEIPT_ANNOTATION_AUDIT")
    if critic_receipt.get("extractor_run_receipt_sha256") != sha256_json(extractor_run):
        reasons.append("TRACE_EXTRACTOR_RUN_RECEIPT")
    if critic_receipt.get("critic_run_receipt_sha256") != sha256_json(critic_run):
        reasons.append("TRACE_CRITIC_RUN_RECEIPT")
    if critic_receipt.get("extractor_run_id") != extractor_run.get("run_id"):
        reasons.append("TRACE_EXTRACTOR_RUN_ID")
    if critic_receipt.get("critic_run_id") != critic_run.get("run_id"):
        reasons.append("TRACE_CRITIC_RUN_ID")
    if critic_receipt.get("fresh_context_identity_distinct") is not True:
        reasons.append("TRACE_FRESH_CONTEXT_IDENTITY")

    return list(dict.fromkeys(reasons))


def wrapper_with_records(source: dict[str, Any], records: list[Any]) -> dict[str, Any]:
    result = dict(source)
    result["records"] = records
    return result


def risk_gate_reasons(
    risk_report: dict[str, Any],
    risk_exit_code: int | None,
    source: dict[str, Any],
    *,
    strict_warnings: bool,
) -> list[str]:
    reasons: list[str] = []
    if risk_exit_code is None:
        reasons.append("RISK_VALIDATOR_NOT_RUN")
    elif risk_exit_code != 0:
        reasons.append(f"RISK_VALIDATOR_EXIT:{risk_exit_code}")
    if risk_report.get("validator") != "ceh-cluster-risk-lint-v3":
        reasons.append("RISK_REPORT_VALIDATOR")
    if risk_report.get("input_sha256") != sha256_json(source):
        reasons.append("RISK_REPORT_INPUT_HASH")
    records = source.get("records", [])
    expected_ids = [
        record_id(record, index) for index, record in enumerate(records)
    ] if isinstance(records, list) else []
    if risk_report.get("record_ids") != expected_ids:
        reasons.append("RISK_REPORT_RECORD_IDS")
    summary = risk_report.get("summary")
    if not isinstance(summary, dict):
        reasons.append("RISK_REPORT_SUMMARY")
        summary = {}
    errors = summary.get("errors")
    warnings = summary.get("warnings")
    if not isinstance(errors, int) or isinstance(errors, bool):
        reasons.append("RISK_REPORT_ERROR_COUNT")
    elif errors > 0:
        reasons.append(f"RISK_ERROR_COUNT:{errors}")
    if risk_report.get("status") not in {"lint_clear", "review"}:
        reasons.append(f"RISK_REPORT_STATUS:{risk_report.get('status')}")
    if strict_warnings:
        if not isinstance(warnings, int) or isinstance(warnings, bool):
            reasons.append("RISK_REPORT_WARNING_COUNT")
        elif warnings > 0:
            reasons.append(f"RISK_WARNING_COUNT:{warnings}")
    return list(dict.fromkeys(reasons))


def main() -> int:
    parser = argparse.ArgumentParser(description="Release-gate reviewed ceh-cluster-v3 output")
    parser.add_argument("input", type=Path, help="reviewed ceh-cluster-v3 JSON")
    parser.add_argument("--extractor-packet", type=Path, required=True)
    parser.add_argument("--critic-packet", type=Path, required=True)
    parser.add_argument("--critic-review", type=Path, required=True)
    parser.add_argument("--critic-receipt", type=Path, required=True)
    parser.add_argument("--extractor-run-receipt", type=Path, required=True)
    parser.add_argument("--critic-run-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="accepted records JSON")
    parser.add_argument("--review-queue", type=Path, required=True, help="rejected records JSON")
    parser.add_argument("--report", type=Path, required=True, help="release-gate report JSON")
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="send independently reviewed records with any linter warning to review",
    )
    args = parser.parse_args()

    try:
        ensure_distinct_paths(
            {
                "input": args.input,
                "--extractor-packet": args.extractor_packet,
                "--critic-packet": args.critic_packet,
                "--critic-review": args.critic_review,
                "--critic-receipt": args.critic_receipt,
                "--extractor-run-receipt": args.extractor_run_receipt,
                "--critic-run-receipt": args.critic_run_receipt,
                "--output": args.output,
                "--review-queue": args.review_queue,
                "--report": args.report,
            }
        )
        source = load_json(args.input)
        extractor_packet = load_json(args.extractor_packet, require_ceh=False)
        critic_packet = load_json(args.critic_packet, require_ceh=False)
        critic_review = load_json(args.critic_review, require_ceh=False)
        critic_receipt = load_json(args.critic_receipt, require_ceh=False)
        extractor_run = load_json(args.extractor_run_receipt, require_ceh=False)
        critic_run = load_json(args.critic_run_receipt, require_ceh=False)
        portable_trace_reasons = trace_reasons(
            source,
            extractor_packet,
            critic_packet,
            critic_review,
            critic_receipt,
            extractor_run,
            critic_run,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    structural = run_command([sys.executable, str(STRUCTURAL_VALIDATOR), str(args.input)])
    structural_ok = structural.returncode == 0
    risk_report: dict[str, Any] = {
        "status": "not_run",
        "summary": {"errors": 0, "warnings": 0},
        "issues": [],
    }
    risk_run: subprocess.CompletedProcess[str] | None = None
    risk_report_error: str | None = None
    if structural_ok:
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", delete=False, encoding="utf-8"
            ) as temporary:
                temporary_path = Path(temporary.name)
            risk_run = run_command(
                [
                    sys.executable,
                    str(RISK_VALIDATOR),
                    str(args.input),
                    "--report",
                    str(temporary_path),
                    "--max-issues",
                    "100000",
                ]
            )
            if temporary_path.exists():
                try:
                    risk_report = load_json(temporary_path, require_ceh=False)
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    risk_report_error = f"{type(exc).__name__}: {exc}"
        finally:
            if temporary_path and temporary_path.exists():
                temporary_path.unlink()

    issues = risk_report.get("issues", [])
    if not isinstance(issues, list):
        issues = []
    risk_release_reasons = risk_gate_reasons(
        risk_report,
        risk_run.returncode if risk_run is not None else None,
        source,
        strict_warnings=args.strict_warnings,
    )
    if risk_report_error is not None:
        risk_release_reasons.append("RISK_REPORT_UNREADABLE")
    accepted: list[Any] = []
    rejected: list[Any] = []
    decisions: list[dict[str, Any]] = []
    records = source["records"]
    for index, record in enumerate(records):
        rid = record_id(record, index)
        reasons = review_reasons(record)
        reasons.extend(portable_trace_reasons)
        reasons.extend(risk_release_reasons)
        if not structural_ok:
            reasons.append("STRUCTURAL_VALIDATION_FAILED")
        else:
            for issue in issues:
                if not isinstance(issue, dict) or not issue_targets_record(issue.get("record_id"), rid):
                    continue
                severity = issue.get("severity")
                code = str(issue.get("code", "UNKNOWN_RISK"))
                if severity == "error":
                    reasons.append(f"RISK_ERROR:{code}")
                elif severity == "warning" and (
                    args.strict_warnings or code == "NO_INDEPENDENT_REVIEW"
                ):
                    reasons.append(f"RISK_WARNING:{code}")
        reasons = list(dict.fromkeys(reasons))
        if reasons:
            rejected.append(record)
            decision = "review"
        else:
            accepted.append(record)
            decision = "accepted"
        decisions.append({"Id": rid, "Decision": decision, "Reasons": reasons})

    accepted_wrapper = wrapper_with_records(source, accepted)
    review_wrapper = wrapper_with_records(source, rejected)
    report = {
        "gate_version": GATE_VERSION,
        "source": str(args.input),
        "policy": {
            "independent_review_required": True,
            "closed_critic_result_lineage_required": True,
            "approved_review_statuses": sorted(APPROVED_REVIEW_STATUSES),
            "risk_warnings_allowed": not args.strict_warnings,
            "partial_recovery_allowed": False,
        },
        "portable_trace": {
            "passed": not portable_trace_reasons,
            "extractor_packet": str(args.extractor_packet),
            "critic_packet": str(args.critic_packet),
            "critic_review": str(args.critic_review),
            "critic_receipt": str(args.critic_receipt),
            "extractor_run_receipt": str(args.extractor_run_receipt),
            "critic_run_receipt": str(args.critic_run_receipt),
            "reasons": portable_trace_reasons,
        },
        "structural_validation": {
            "passed": structural_ok,
            "exit_code": structural.returncode,
            "stdout": structural.stdout.strip(),
            "stderr": structural.stderr.strip(),
        },
        "risk_validation": {
            "ran": risk_run is not None,
            "exit_code": risk_run.returncode if risk_run is not None else None,
            "stdout": risk_run.stdout.strip() if risk_run is not None else "",
            "stderr": risk_run.stderr.strip() if risk_run is not None else "",
            "report_error": risk_report_error,
            "status": risk_report.get("status"),
            "summary": risk_report.get("summary", {}),
        },
        "summary": {
            "records": len(records),
            "accepted": len(accepted),
            "review_queue": len(rejected),
        },
        "decisions": decisions,
    }

    try:
        write_json(accepted_wrapper, args.output)
        write_json(review_wrapper, args.review_queue)
        write_json(report, args.report)
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"GATE: {len(accepted)} accepted, {len(rejected)} sent to review queue; "
        f"report={args.report}"
    )
    return 0 if not rejected else 1


if __name__ == "__main__":
    raise SystemExit(main())
