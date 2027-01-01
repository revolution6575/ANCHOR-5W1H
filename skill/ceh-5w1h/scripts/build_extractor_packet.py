#!/usr/bin/env python3
"""Build one compact, provider-neutral CEH extraction task packet."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from map_dataset_annotations import (  # noqa: E402
    SCHEMA_VERSION as HINT_SCHEMA_VERSION,
    EMBEDDED_ANNOTATION_FIELDS,
    build_hint_bundle,
    compact_hint_bundle,
    revalidate_hint_bundle,
    validate_role_map,
    sha256_json,
    sha256_text,
)
from ceh_path_safety import guard_output_path  # noqa: E402


SKILL_ROOT = SCRIPT_DIR.parent
PROTOCOL_PATHS = {
    "compact": SKILL_ROOT / "references" / "extractor-protocol-compact.md",
    "full": SKILL_ROOT / "references" / "extractor-protocol.md",
}
PACKET_VERSION = "ceh-portable-task-v2"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def unwrap_record_value(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        records = value["records"]
        if len(records) != 1 or not isinstance(records[0], dict):
            raise ValueError("record JSON wrapper must contain exactly one record")
        value = records[0]
    if not isinstance(value, dict):
        raise ValueError("record JSON must be an object")
    return value


def normalize_record(value: Any) -> dict[str, str]:
    value = unwrap_record_value(value)
    record_id = value.get("Id")
    text = value.get("Text")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError("record Id must be a non-empty string")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("record Text must be a non-empty string")
    return {"Id": record_id, "Text": text}


def load_record_source(args: argparse.Namespace) -> tuple[dict[str, str], dict[str, Any]]:
    if args.record_json:
        raw_value = load_json(args.record_json)
        return normalize_record(raw_value), unwrap_record_value(raw_value)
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
    value = {"Id": args.id, "Text": text}
    return normalize_record(value), value


def has_embedded_annotations(record: dict[str, Any]) -> bool:
    return any(key in record for key in EMBEDDED_ANNOTATION_FIELDS)


def normalize_hint_bundle(
    value: Any,
    record: dict[str, str],
    *,
    max_hints: int,
    max_hint_chars: int,
    offset_convention: str = "half-open",
    role_map: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, Any]]:
    if not isinstance(value, dict):
        raise ValueError("annotation hints must be a JSON object")
    source_bundle_hash = sha256_json(value)
    if value.get("schema_version") != HINT_SCHEMA_VERSION:
        value = build_hint_bundle(
            value,
            offset_convention=offset_convention,
            role_map=role_map,
        )
    mapping_receipt = value
    value = revalidate_hint_bundle(value, record)
    compact = compact_hint_bundle(
        value, max_hints=max_hints, max_chars=max_hint_chars
    )
    summary = value.get("summary", {}) if isinstance(value.get("summary"), dict) else {}
    audit = {
        "schema_version": HINT_SCHEMA_VERSION,
        "source_bundle_sha256": source_bundle_hash,
        "validated_bundle_sha256": sha256_json(value),
        "mapping_receipt_sha256": sha256_json(mapping_receipt),
        "total": sum(
            len(value.get(field, [])) if isinstance(value.get(field), list) else 0
            for field in ("spans", "event_triggers", "relation_candidates")
        ),
        "sent": compact.get("hint_count_sent", 0) if compact else 0,
        "truncated": compact.get("truncated", False) if compact else False,
        "rejected": summary.get("rejected", 0),
        "conflicts": summary.get("conflicts", 0),
    }
    return compact, audit, mapping_receipt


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
    protocol: str,
    *,
    profile: str = "compact",
    annotation_hints: dict[str, Any] | None = None,
    annotation_audit: dict[str, Any] | None = None,
    annotation_mapping_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if profile not in PROTOCOL_PATHS:
        raise ValueError(f"unknown protocol profile: {profile}")
    if annotation_hints is not None and annotation_mapping_receipt is None:
        raise ValueError("annotation hints require a full mapping receipt")
    record_hash = sha256_json(record)
    task_data: dict[str, Any] = {"record": record}
    if annotation_hints is not None:
        task_data["annotation_hints"] = annotation_hints
    task_json = canonical_json(task_data)
    prompt = f"{protocol.rstrip()}\n\nTASK={task_json}\n"
    hint_hash = sha256_json(annotation_hints) if annotation_hints is not None else None
    mapping_receipt_hash = (
        sha256_json(annotation_mapping_receipt)
        if annotation_mapping_receipt is not None
        else None
    )
    if annotation_audit is not None and (
        annotation_audit.get("mapping_receipt_sha256") != mapping_receipt_hash
    ):
        raise ValueError("annotation audit mapping receipt hash mismatch")
    audit_value = annotation_audit or {
        "schema_version": HINT_SCHEMA_VERSION,
        "total": 0,
        "sent": 0,
        "truncated": False,
        "rejected": 0,
        "conflicts": 0,
        "mapping_receipt_sha256": None,
    }
    audit_hash = sha256_json(audit_value)
    return {
        "packet_version": PACKET_VERSION,
        "task": "ceh_semantic_extraction",
        "packet_id": f"extract-{record['Id']}-{record_hash[:12]}",
        "record_id": record["Id"],
        "record_sha256": record_hash,
        "protocol_profile": profile,
        "protocol_id": f"extractor-{profile}-v2",
        "protocol_sha256": sha256_text(protocol),
        "model_input_sha256": sha256_text(prompt),
        "annotation_hints_sha256": hint_hash,
        "annotation_mapping_receipt_sha256": mapping_receipt_hash,
        "annotation_audit_sha256": audit_hash,
        "execution_contract": {
            "records_per_call": 1,
            "semantic_engine": "current_llm",
            "send_to_model": "model_input_only",
            "write_substitute_extractor": False,
            "lexical_role_assignment": False,
            "annotation_policy": "candidate_only_align_then_complete",
            "expected_schema": "ceh-cluster-v3",
            "next_required_step": "preflight_then_independent_critic",
        },
        "cost_metrics": {
            "protocol_chars": len(protocol),
            "record_chars": len(record["Text"]),
            "annotation_hint_chars": len(canonical_json(annotation_hints)) if annotation_hints else 0,
            "model_input_chars": len(prompt),
            "model_input_utf8_bytes": len(prompt.encode("utf-8")),
        },
        "record": record,
        "annotation_hints": annotation_hints,
        "annotation_mapping_receipt": annotation_mapping_receipt,
        "annotation_audit": audit_value,
        "model_input": prompt,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a compact CEH extractor packet for exactly one record"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--record-json", type=Path, help="one record; embedded labels are auto-mapped")
    source.add_argument("--text-file", type=Path, help="UTF-8 text file containing one source record")
    source.add_argument("--text", help="one source record supplied directly")
    parser.add_argument("--id", help="record ID used with --text or --text-file")
    parser.add_argument(
        "--annotation-hints",
        type=Path,
        help="ceh-annotation-hints-v1 bundle or annotated one-record JSON",
    )
    parser.add_argument(
        "--ignore-embedded-annotations",
        action="store_true",
        help="do not auto-map recognized annotation fields in --record-json",
    )
    parser.add_argument(
        "--max-annotation-hints",
        type=int,
        default=20,
        help="maximum compact hints sent to the model; default 20",
    )
    parser.add_argument(
        "--max-annotation-hint-chars",
        type=int,
        default=2800,
        help="maximum serialized hint context; default 2800 chars",
    )
    parser.add_argument(
        "--offset-convention",
        choices=("half-open", "inclusive-end"),
        default="half-open",
        help="source annotation offsets; conversion is never guessed",
    )
    parser.add_argument(
        "--role-map",
        type=Path,
        help="explicit JSON object mapping dataset labels to WHO..HOW",
    )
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
                "--annotation-hints": args.annotation_hints,
                "--role-map": args.role_map,
            },
            output_label="--output",
        )
    except ValueError as exc:
        parser.error(str(exc))

    if args.max_annotation_hints < 1 or args.max_annotation_hints > 256:
        parser.error("--max-annotation-hints must be between 1 and 256")
    if args.max_annotation_hint_chars < 256 or args.max_annotation_hint_chars > 20000:
        parser.error("--max-annotation-hint-chars must be between 256 and 20000")

    try:
        record, raw_record = load_record_source(args)
        hints_value: Any | None = None
        if args.annotation_hints:
            hints_value = load_json(args.annotation_hints)
        elif args.record_json and not args.ignore_embedded_annotations:
            recognized = has_embedded_annotations(raw_record)
            if recognized:
                # Let normalize_hint_bundle retain the full mapper receipt
                # outside model_input before producing its compact projection.
                hints_value = raw_record

        compact_hints: dict[str, Any] | None = None
        annotation_audit: dict[str, Any] | None = None
        annotation_mapping_receipt: dict[str, Any] | None = None
        role_map = validate_role_map(load_json(args.role_map)) if args.role_map else None
        if hints_value is not None:
            compact_hints, annotation_audit, annotation_mapping_receipt = normalize_hint_bundle(
                hints_value,
                record,
                max_hints=args.max_annotation_hints,
                max_hint_chars=args.max_annotation_hint_chars,
                offset_convention=args.offset_convention,
                role_map=role_map,
            )

        protocol = PROTOCOL_PATHS[args.profile].read_text(encoding="utf-8")
        packet = build_packet(
            record,
            protocol,
            profile=args.profile,
            annotation_hints=compact_hints,
            annotation_audit=annotation_audit,
            annotation_mapping_receipt=annotation_mapping_receipt,
        )
        write_json(packet, args.output)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"PACKET_READY: extractor for {record['Id']} "
        f"({packet['cost_metrics']['model_input_chars']} model-input chars, "
        f"{packet['annotation_audit']['sent']} annotation hint(s))",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
