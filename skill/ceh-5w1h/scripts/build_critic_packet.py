#!/usr/bin/env python3
"""Build one compact, provider-neutral CEH independent-critic packet."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from ceh_path_safety import guard_output_path


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
PROTOCOL_PATHS = {
    "compact": SKILL_ROOT / "references" / "critic-protocol-compact.md",
    "full": SKILL_ROOT / "references" / "critic-protocol.md",
}
PACKET_VERSION = "ceh-portable-task-v2"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def normalize_record(value: Any) -> dict[str, str]:
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        records = value["records"]
        if len(records) != 1:
            raise ValueError("record JSON wrapper must contain exactly one record")
        value = records[0]
    if not isinstance(value, dict):
        raise ValueError("record JSON must be an object")
    record_id = value.get("Id")
    text = value.get("Text")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError("record Id must be a non-empty string")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("record Text must be a non-empty string")
    return {"Id": record_id, "Text": text}


def load_record(args: argparse.Namespace) -> dict[str, str]:
    if args.record_json:
        return normalize_record(load_json(args.record_json))
    if not isinstance(args.id, str) or not args.id.strip():
        raise ValueError("--id is required with --text or --text-file")
    if args.text_file:
        text = args.text_file.read_text(encoding="utf-8-sig")
        if text.endswith("\r\n"):
            text = text[:-2]
        elif text.endswith(("\r", "\n")):
            text = text[:-1]
    else:
        text = args.text
    return normalize_record({"Id": args.id, "Text": text})


def normalize_candidate(value: Any, record: dict[str, str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("candidate must be a JSON object")
    if value.get("schema_version") != "ceh-cluster-v3":
        raise ValueError("candidate schema_version must be ceh-cluster-v3")
    records = value.get("records")
    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
        raise ValueError("candidate must contain exactly one record")
    candidate_record = records[0]
    if candidate_record.get("Id") != record["Id"]:
        raise ValueError("candidate record Id does not match the raw record")
    if candidate_record.get("Text") != record["Text"]:
        raise ValueError("candidate Text does not exactly match the raw record")
    return value


def compact_preflight(
    value: Any,
    candidate: dict[str, Any],
    record: dict[str, str],
    *,
    limit: int = 20,
    max_chars: int = 2400,
    max_field_chars: int = 240,
) -> list[dict[str, Any]]:
    if not isinstance(value, dict):
        raise ValueError("preflight report must be a JSON object")
    if value.get("validator") != "ceh-cluster-risk-lint-v3":
        raise ValueError("preflight report validator mismatch")
    if value.get("input_sha256") != sha256_json(candidate):
        raise ValueError("preflight report is not bound to the supplied candidate")
    if value.get("record_ids") != [record["Id"]]:
        raise ValueError("preflight report record_ids mismatch")
    issues = value.get("issues", [])
    if not isinstance(issues, list):
        return []
    result: list[dict[str, Any]] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        compact_issue: dict[str, Any] = {}
        for key in ("severity", "code", "record_id", "message"):
            field = issue.get(key)
            if isinstance(field, str):
                compact_issue[key] = field[:max_field_chars]
        if not compact_issue:
            continue
        trial = [*result, compact_issue]
        if len(canonical_json(trial)) > max_chars:
            break
        result = trial
        if len(result) >= limit:
            break
    return result


def validate_extractor_packet(
    packet: Any,
    record: dict[str, str],
) -> tuple[
    dict[str, Any] | None,
    str | None,
    str,
    dict[str, Any] | None,
    str | None,
    dict[str, Any],
    str,
]:
    if not isinstance(packet, dict):
        raise ValueError("extractor packet must be a JSON object")
    if packet.get("packet_version") != PACKET_VERSION:
        raise ValueError(f"extractor packet_version must be {PACKET_VERSION}")
    if packet.get("task") != "ceh_semantic_extraction":
        raise ValueError("extractor packet task mismatch")
    if packet.get("record") != record or packet.get("record_sha256") != sha256_json(record):
        raise ValueError("extractor packet record lineage mismatch")
    hints = packet.get("annotation_hints")
    if hints is not None and not isinstance(hints, dict):
        raise ValueError("extractor annotation_hints must be an object or null")
    expected_hash = sha256_json(hints) if hints is not None else None
    if packet.get("annotation_hints_sha256") != expected_hash:
        raise ValueError("extractor annotation hint hash mismatch")
    mapping_receipt = packet.get("annotation_mapping_receipt")
    if mapping_receipt is not None and not isinstance(mapping_receipt, dict):
        raise ValueError("extractor annotation mapping receipt must be an object or null")
    expected_mapping_hash = (
        sha256_json(mapping_receipt) if mapping_receipt is not None else None
    )
    if packet.get("annotation_mapping_receipt_sha256") != expected_mapping_hash:
        raise ValueError("extractor annotation mapping receipt hash mismatch")
    if hints is not None and mapping_receipt is None:
        raise ValueError("extractor annotation hints lack a mapping receipt")
    audit = packet.get("annotation_audit")
    if not isinstance(audit, dict):
        raise ValueError("extractor annotation_audit missing")
    if audit.get("mapping_receipt_sha256") != expected_mapping_hash:
        raise ValueError("extractor annotation audit lineage mismatch")
    expected_audit_hash = sha256_json(audit)
    if packet.get("annotation_audit_sha256") != expected_audit_hash:
        raise ValueError("extractor annotation audit hash mismatch")
    packet_id = packet.get("packet_id")
    if not isinstance(packet_id, str) or not packet_id:
        raise ValueError("extractor packet_id missing")
    return (
        hints,
        expected_hash,
        packet_id,
        mapping_receipt,
        expected_mapping_hash,
        audit,
        expected_audit_hash,
    )


def write_json(value: dict[str, Any], path: str) -> None:
    if path == "-":
        json.dump(value, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_packet(
    record: dict[str, str],
    candidate: dict[str, Any],
    protocol: str,
    *,
    profile: str = "compact",
    extractor_packet_id: str,
    annotation_hints: dict[str, Any] | None = None,
    annotation_hints_sha256: str | None = None,
    annotation_mapping_receipt: dict[str, Any] | None = None,
    annotation_mapping_receipt_sha256: str | None = None,
    annotation_audit: dict[str, Any] | None = None,
    annotation_audit_sha256: str | None = None,
    preflight_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if profile not in PROTOCOL_PATHS:
        raise ValueError(f"unknown protocol profile: {profile}")
    if annotation_hints is not None and annotation_mapping_receipt is None:
        raise ValueError("annotation hints require a mapping receipt")
    expected_mapping_hash = (
        sha256_json(annotation_mapping_receipt)
        if annotation_mapping_receipt is not None
        else None
    )
    if annotation_mapping_receipt_sha256 != expected_mapping_hash:
        raise ValueError("annotation mapping receipt hash mismatch")
    if annotation_audit is None:
        annotation_audit = {
            "schema_version": "ceh-annotation-hints-v1",
            "total": 0,
            "sent": 0,
            "truncated": False,
            "rejected": 0,
            "conflicts": 0,
            "mapping_receipt_sha256": None,
        }
        annotation_audit_sha256 = sha256_json(annotation_audit)
    if annotation_audit_sha256 != sha256_json(annotation_audit):
        raise ValueError("annotation audit hash mismatch")
    record_hash = sha256_json(record)
    candidate_hash = sha256_json(candidate)
    packet_id = f"critic-{record['Id']}-{candidate_hash[:12]}"
    payload: dict[str, Any] = {
        "candidate": candidate,
        "annotation_hints": annotation_hints,
        "preflight_issues": preflight_issues or [],
    }
    payload_hash = sha256_json(payload)
    task = {
        "critic_packet_id": packet_id,
        "critic_payload_sha256": payload_hash,
        "record_id": record["Id"],
        "candidate_sha256": candidate_hash,
        **payload,
    }
    task_json = canonical_json(task)
    prompt = f"{protocol.rstrip()}\n\nTASK={task_json}\n"
    return {
        "packet_version": PACKET_VERSION,
        "task": "ceh_independent_critic",
        "packet_id": packet_id,
        "extractor_packet_id": extractor_packet_id,
        "record_id": record["Id"],
        "record_sha256": record_hash,
        "candidate_sha256": candidate_hash,
        "critic_payload_sha256": payload_hash,
        "protocol_profile": profile,
        "protocol_id": f"critic-{profile}-v2",
        "protocol_sha256": sha256_text(protocol),
        "model_input_sha256": sha256_text(prompt),
        "annotation_hints_sha256": annotation_hints_sha256,
        "annotation_mapping_receipt_sha256": annotation_mapping_receipt_sha256,
        "annotation_audit_sha256": annotation_audit_sha256,
        "execution_contract": {
            "records_per_call": 1,
            "fresh_context_required": True,
            "semantic_engine": "current_llm",
            "send_to_model": "model_input_only",
            "write_substitute_extractor": False,
            "response_schema": "ceh-critic-delta-v2",
            "next_required_step": "apply_review_then_validate_and_finalize",
        },
        "cost_metrics": {
            "protocol_chars": len(protocol),
            "record_chars": len(record["Text"]),
            "candidate_chars": len(canonical_json(candidate)),
            "annotation_hint_chars": len(canonical_json(annotation_hints)) if annotation_hints else 0,
            "model_input_chars": len(prompt),
            "model_input_utf8_bytes": len(prompt.encode("utf-8")),
        },
        "record": record,
        "candidate": candidate,
        "annotation_hints": annotation_hints,
        "annotation_mapping_receipt": annotation_mapping_receipt,
        "annotation_audit": annotation_audit,
        "preflight_issues": preflight_issues or [],
        "model_input": prompt,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a compact CEH critic packet for exactly one record"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--record-json", type=Path, help="JSON object with Id/Text or one-record wrapper")
    source.add_argument("--text-file", type=Path, help="UTF-8 text file containing one source record")
    source.add_argument("--text", help="one source record supplied directly")
    parser.add_argument("--id", help="record ID used with --text or --text-file")
    parser.add_argument("--candidate", type=Path, required=True, help="one-record ceh-cluster-v3 draft")
    parser.add_argument(
        "--extractor-packet",
        type=Path,
        required=True,
        help="v2 extractor packet used to create the candidate",
    )
    parser.add_argument("--preflight-report", type=Path, help="optional validator report; only compact issues are sent")
    parser.add_argument(
        "--profile",
        choices=tuple(PROTOCOL_PATHS),
        default="compact",
        help="compact by default; use full only for a demonstrated hard case",
    )
    parser.add_argument("--output", default="-", help="packet JSON path; default stdout")
    args = parser.parse_args()

    try:
        guard_output_path(
            args.output,
            {
                "--record-json": args.record_json,
                "--text-file": args.text_file,
                "--candidate": args.candidate,
                "--extractor-packet": args.extractor_packet,
                "--preflight-report": args.preflight_report,
            },
            output_label="--output",
        )
    except ValueError as exc:
        parser.error(str(exc))

    try:
        record = load_record(args)
        candidate = normalize_candidate(load_json(args.candidate), record)
        extractor_packet = load_json(args.extractor_packet)
        (
            hints,
            hints_hash,
            extractor_packet_id,
            mapping_receipt,
            mapping_receipt_hash,
            annotation_audit,
            annotation_audit_hash,
        ) = validate_extractor_packet(
            extractor_packet, record
        )
        preflight_issues = (
            compact_preflight(
                load_json(args.preflight_report), candidate, record
            )
            if args.preflight_report
            else []
        )
        protocol = PROTOCOL_PATHS[args.profile].read_text(encoding="utf-8")
        packet = build_packet(
            record,
            candidate,
            protocol,
            profile=args.profile,
            extractor_packet_id=extractor_packet_id,
            annotation_hints=hints,
            annotation_hints_sha256=hints_hash,
            annotation_mapping_receipt=mapping_receipt,
            annotation_mapping_receipt_sha256=mapping_receipt_hash,
            annotation_audit=annotation_audit,
            annotation_audit_sha256=annotation_audit_hash,
            preflight_issues=preflight_issues,
        )
        write_json(packet, args.output)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"PACKET_READY: critic for {record['Id']} "
        f"({packet['cost_metrics']['model_input_chars']} model-input chars, delta response)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
