#!/usr/bin/env python3
"""Route CEH runtime failures to bounded retry, defer, or unextracted queues."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


RECEIPT_VERSION = "ceh-runtime-attempt-v1"
RECOVERY_VERSION = "ceh-recovery-v1"
UNEXTRACTED_VERSION = "ceh-unextracted-v1"
OUTCOMES = {
    "timeout",
    "transport",
    "server_error",
    "rate_limit",
    "context_length",
    "truncated",
    "invalid_json",
    "content_filter",
    "policy_refusal",
    "cancelled",
    "unknown",
}
STAGES = {"extractor", "critic"}
TRANSIENT = {"timeout", "transport", "server_error"}
SCOPE_RECOVERY = {"context_length", "truncated"}
POLICY_FAILURES = {"content_filter", "policy_refusal"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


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
            raise ValueError("record wrapper must contain exactly one record")
        value = records[0]
    if not isinstance(value, dict):
        raise ValueError("record must be an object")
    record_id = value.get("Id")
    text = value.get("Text")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError("record Id must be non-empty")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("record Text must be non-empty")
    return {"Id": record_id, "Text": text}


def normalize_receipt(value: Any, record: dict[str, str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("attempt receipt must be an object")
    if value.get("receipt_version") != RECEIPT_VERSION:
        raise ValueError(f"receipt_version must be {RECEIPT_VERSION}")
    if value.get("record_id") != record["Id"]:
        raise ValueError("attempt receipt record_id mismatch")
    if value.get("record_sha256") != sha256_json(record):
        raise ValueError("attempt receipt record hash mismatch")
    stage = value.get("stage")
    outcome = value.get("outcome")
    attempt = value.get("attempt_number")
    attempt_id = value.get("attempt_id")
    packet_id = value.get("packet_id")
    packet_path = value.get("packet_path")
    packet_sha256 = value.get("packet_sha256")
    model_input_sha256 = value.get("model_input_sha256")
    same_packet_retry_count = value.get("same_packet_retry_count")
    repair_count = value.get("repair_count")
    split_depth = value.get("split_depth")
    if stage not in STAGES:
        raise ValueError(f"invalid stage: {stage!r}")
    if outcome not in OUTCOMES:
        raise ValueError(f"invalid outcome: {outcome!r}")
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        raise ValueError("attempt_number must be a positive integer")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise ValueError("attempt_id must be non-empty")
    if not isinstance(packet_id, str) or not packet_id.strip():
        raise ValueError("packet_id must be non-empty")
    if not isinstance(packet_path, str) or not packet_path.strip():
        raise ValueError("packet_path must be non-empty")
    if not isinstance(packet_sha256, str) or not SHA256_RE.fullmatch(packet_sha256):
        raise ValueError("packet_sha256 must be a lowercase SHA-256 hex digest")
    if not isinstance(model_input_sha256, str) or not SHA256_RE.fullmatch(model_input_sha256):
        raise ValueError("model_input_sha256 must be a lowercase SHA-256 hex digest")
    for field_name, counter in (
        ("same_packet_retry_count", same_packet_retry_count),
        ("repair_count", repair_count),
        ("split_depth", split_depth),
    ):
        if not isinstance(counter, int) or isinstance(counter, bool) or counter < 0:
            raise ValueError(f"{field_name} must be a non-negative integer")
    if split_depth > 1:
        raise ValueError("split_depth cannot exceed 1")
    parent_attempt_id = value.get("parent_attempt_id")
    parent_record_sha256 = value.get("parent_record_sha256")
    if split_depth == 1:
        if not isinstance(parent_attempt_id, str) or not parent_attempt_id.strip():
            raise ValueError("split child receipt requires parent_attempt_id")
        if (
            not isinstance(parent_record_sha256, str)
            or not SHA256_RE.fullmatch(parent_record_sha256)
        ):
            raise ValueError("split child receipt requires parent_record_sha256")
    blocked = value.get("blocked_span")
    if blocked is not None:
        if not isinstance(blocked, dict):
            raise ValueError("blocked_span must be an object")
        start, end = blocked.get("start"), blocked.get("end")
        if not isinstance(start, int) or not isinstance(end, int):
            raise ValueError("blocked_span start/end must be integers")
        if start < 0 or end <= start or end > len(record["Text"]):
            raise ValueError("blocked_span is outside the source record")
        blocked = {"start": start, "end": end}
    failed_artifact_path = value.get("failed_artifact_path")
    failed_artifact_sha256 = value.get("failed_artifact_sha256")
    if (failed_artifact_path is None) != (failed_artifact_sha256 is None):
        raise ValueError("failed_artifact_path and failed_artifact_sha256 must be supplied together")
    if failed_artifact_path is not None:
        if not isinstance(failed_artifact_path, str) or not failed_artifact_path.strip():
            raise ValueError("failed_artifact_path must be non-empty")
        if (
            not isinstance(failed_artifact_sha256, str)
            or not SHA256_RE.fullmatch(failed_artifact_sha256)
        ):
            raise ValueError("failed_artifact_sha256 must be a lowercase SHA-256 hex digest")
    return {
        "receipt_version": RECEIPT_VERSION,
        "attempt_id": attempt_id,
        "record_id": record["Id"],
        "record_sha256": sha256_json(record),
        "stage": stage,
        "outcome": outcome,
        "attempt_number": attempt,
        "packet_id": packet_id,
        "packet_path": packet_path,
        "packet_sha256": packet_sha256,
        "model_input_sha256": model_input_sha256,
        "same_packet_retry_count": same_packet_retry_count,
        "repair_count": repair_count,
        "split_depth": split_depth,
        "parent_attempt_id": parent_attempt_id if split_depth == 1 else None,
        "parent_record_sha256": parent_record_sha256 if split_depth == 1 else None,
        "provider_code": value.get("provider_code") if isinstance(value.get("provider_code"), str) else None,
        "finish_reason": value.get("finish_reason") if isinstance(value.get("finish_reason"), str) else None,
        "blocked_span": blocked,
        "failed_artifact_path": failed_artifact_path,
        "failed_artifact_sha256": failed_artifact_sha256,
    }


def safe_record_name(record: dict[str, str]) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", record["Id"]).strip("._") or "record"
    return f"{slug[:48]}-{sha256_json(record)[:12]}"


def safe_token(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._") or "attempt"
    return f"{slug[:40]}-{sha256_text(value)[:8]}"


def split_exact_units(text: str, max_chars: int) -> list[dict[str, Any]]:
    if max_chars < 32:
        raise ValueError("max_chars must be at least 32")
    boundaries = [0]
    for match in re.finditer(r"[。！？!?；;\n]+", text):
        if match.end() > boundaries[-1]:
            boundaries.append(match.end())
    if boundaries[-1] != len(text):
        boundaries.append(len(text))

    raw_ranges: list[tuple[int, int]] = []
    for start, end in zip(boundaries, boundaries[1:]):
        cursor = start
        while end - cursor > max_chars:
            window_end = cursor + max_chars
            window = text[cursor:window_end]
            candidates = [
                match.end()
                for match in re.finditer(r"[，,、：:\s]", window)
                if match.end() >= max_chars // 2
            ]
            cut = cursor + (candidates[-1] if candidates else max_chars)
            raw_ranges.append((cursor, cut))
            cursor = cut
        if cursor < end:
            raw_ranges.append((cursor, end))

    units: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(raw_ranges, start=1):
        unit_text = text[start:end]
        units.append(
            {
                "Unit_Id": f"U{index}",
                "Tag_Start": start,
                "Tag_End": end,
                "Text": unit_text,
                "Unit_SHA256": sha256_text(unit_text),
            }
        )
    if not units or units[0]["Tag_Start"] != 0 or units[-1]["Tag_End"] != len(text):
        raise ValueError("failed to create full-coverage exact units")
    for left, right in zip(units, units[1:]):
        if left["Tag_End"] != right["Tag_Start"]:
            raise ValueError("recovery units are not contiguous")
    if "".join(unit["Text"] for unit in units) != text:
        raise ValueError("recovery units do not reconstruct the source")
    return units


def write_json_idempotent(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        existing = load_json(path)
        if existing != value:
            raise ValueError(f"existing file differs from deterministic output: {path}")
        return
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def append_manifest_once(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = canonical_json(entry)
    if path.exists():
        existing = path.read_text(encoding="utf-8").splitlines()
        if line in existing:
            return
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")


def write_bytes_idempotent(payload: bytes, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.read_bytes() != payload:
            raise ValueError(f"existing artifact differs from deterministic output: {destination}")
        return
    with destination.open("xb") as handle:
        handle.write(payload)


def stage_exact_packet(
    root: Path,
    record: dict[str, str],
    receipt: dict[str, Any],
) -> dict[str, Any]:
    source = Path(receipt["packet_path"]).resolve(strict=True)
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != receipt["packet_sha256"]:
        raise ValueError("packet file SHA-256 does not match attempt receipt")
    try:
        packet = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("packet_path is not valid UTF-8 JSON") from exc
    expected_task = (
        "ceh_semantic_extraction" if receipt["stage"] == "extractor" else "ceh_independent_critic"
    )
    if not isinstance(packet, dict) or packet.get("packet_version") != "ceh-portable-task-v2":
        raise ValueError("attempt packet is not ceh-portable-task-v2")
    if packet.get("task") != expected_task or packet.get("packet_id") != receipt["packet_id"]:
        raise ValueError("attempt packet stage/id mismatch")
    model_input = packet.get("model_input")
    if (
        not isinstance(model_input, str)
        or sha256_text(model_input) != packet.get("model_input_sha256")
        or packet.get("model_input_sha256") != receipt["model_input_sha256"]
    ):
        raise ValueError("attempt packet model_input hash mismatch")
    if packet.get("record") != record or packet.get("record_sha256") != receipt["record_sha256"]:
        raise ValueError("attempt packet record lineage mismatch")
    destination = (
        root
        / "runtime_packets"
        / f"{safe_token(receipt['packet_id'])}-{receipt['packet_sha256'][:12]}.json"
    )
    write_bytes_idempotent(payload, destination)
    receipt["packet_path"] = str(source)
    return {
        "Packet_Id": receipt["packet_id"],
        "Packet_Relative_Path": destination.relative_to(root).as_posix(),
        "Packet_SHA256": receipt["packet_sha256"],
        "Model_Input_SHA256": receipt["model_input_sha256"],
    }


def preserve_critic_candidate(
    root: Path,
    base: Path,
    record: dict[str, str],
    receipt: dict[str, Any],
) -> tuple[str, str | None]:
    packet_relative_path = receipt.get("staged_packet_relative_path")
    if not isinstance(packet_relative_path, str) or not packet_relative_path:
        return "missing", None
    try:
        packet = load_json(root / packet_relative_path)
        candidate = packet.get("candidate") if isinstance(packet, dict) else None
        if not isinstance(candidate, dict):
            return "missing", None
        if packet.get("candidate_sha256") != sha256_json(candidate):
            return "hash_mismatch", None
        if not isinstance(candidate, dict) or candidate.get("schema_version") != "ceh-cluster-v3":
            return "invalid_candidate", None
        records = candidate.get("records")
        if (
            not isinstance(records, list)
            or len(records) != 1
            or not isinstance(records[0], dict)
            or records[0].get("Id") != record["Id"]
            or records[0].get("Text") != record["Text"]
        ):
            return "candidate_record_mismatch", None
        destination = (
            base
            / "partial"
            / f"{safe_record_name(record)}-{safe_token(receipt['attempt_id'])}.json"
        )
        write_json_idempotent(destination, candidate)
        return "preserved", destination.relative_to(root).as_posix()
    except (OSError, ValueError, json.JSONDecodeError):
        return "unreadable", None


def stage_failed_artifact(
    root: Path,
    record: dict[str, str],
    receipt: dict[str, Any],
) -> dict[str, Any] | None:
    source_path = receipt.get("failed_artifact_path")
    expected_hash = receipt.get("failed_artifact_sha256")
    if not isinstance(source_path, str) or not source_path or not expected_hash:
        return None
    source = Path(source_path).resolve(strict=True)
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_hash:
        raise ValueError("failed artifact SHA-256 does not match attempt receipt")
    destination = (
        root
        / "failed_artifacts"
        / f"{safe_record_name(record)}-{safe_token(receipt['attempt_id'])}.bin"
    )
    write_bytes_idempotent(payload, destination)
    receipt["failed_artifact_path"] = str(source)
    return {
        "Artifact_Relative_Path": destination.relative_to(root).as_posix(),
        "Artifact_SHA256": expected_hash,
    }


def queue_payload(
    root: Path,
    folder: str,
    record: dict[str, str],
    receipt: dict[str, Any],
    payload: dict[str, Any],
) -> Path:
    name = safe_record_name(record)
    path = root / folder / f"{name}-{safe_token(receipt['attempt_id'])}.json"
    write_json_idempotent(path, payload)
    return path


def quarantine(
    root: Path,
    category: str,
    record: dict[str, str],
    receipt: dict[str, Any],
) -> tuple[str, Path]:
    name = safe_record_name(record)
    base = root / "unextracted" / category
    raw_path = base / "raw" / f"{name}.json"
    raw_value = {
        "schema_version": UNEXTRACTED_VERSION,
        "record": record,
        "record_sha256": sha256_json(record),
    }
    write_json_idempotent(raw_path, raw_value)
    relative_raw = raw_path.relative_to(root).as_posix()
    manifest_entry = {
        "schema_version": UNEXTRACTED_VERSION,
        "record_id": record["Id"],
        "record_sha256": sha256_json(record),
        "stage": receipt["stage"],
        "reason": receipt["outcome"],
        "attempt_id": receipt["attempt_id"],
        "attempt_number": receipt["attempt_number"],
        "packet_id": receipt["packet_id"],
        "packet_sha256": receipt["packet_sha256"],
        "model_input_sha256": receipt["model_input_sha256"],
        "packet_relative_path": receipt.get("staged_packet_relative_path"),
        "split_depth": receipt["split_depth"],
        "raw_relative_path": relative_raw,
        "blocked_span": receipt.get("blocked_span"),
    }
    if receipt["stage"] == "critic":
        partial_status, partial_path = preserve_critic_candidate(
            root, base, record, receipt
        )
        manifest_entry["partial_candidate_status"] = partial_status
        manifest_entry["partial_candidate_relative_path"] = partial_path
    append_manifest_once(base / "manifest.jsonl", manifest_entry)
    return "quarantined", raw_path


def route_failure(
    record: dict[str, str],
    receipt: dict[str, Any],
    root: Path,
    *,
    max_same_packet_retries: int = 1,
    max_json_repairs: int = 1,
    max_segment_chars: int = 480,
    allow_policy_scope_retry: bool = False,
) -> dict[str, Any]:
    outcome = receipt["outcome"]
    stage = receipt["stage"]
    exact_packet = stage_exact_packet(root, record, receipt)
    receipt["staged_packet_relative_path"] = exact_packet["Packet_Relative_Path"]
    same_retry_available = receipt["same_packet_retry_count"] < max_same_packet_retries
    repair_available = receipt["repair_count"] < max_json_repairs
    split_available = receipt["split_depth"] == 0

    if outcome in TRANSIENT and same_retry_available:
        payload = {
            "schema_version": RECOVERY_VERSION,
            "Disposition": "retry_same_packet",
            "record": record,
            "Parent_Attempt": receipt,
            "Next_Attempt_Number": receipt["attempt_number"] + 1,
            "Next_Same_Packet_Retry_Count": receipt["same_packet_retry_count"] + 1,
            "Stage": stage,
            "Exact_Packet": exact_packet,
        }
        path = queue_payload(root, "retry_queue", record, receipt, payload)
        return {"disposition": "retry_same_packet", "path": str(path)}

    if outcome == "rate_limit":
        payload = {
            "schema_version": RECOVERY_VERSION,
            "Disposition": "deferred_rate_limit",
            "record": record,
            "Parent_Attempt": receipt,
            "Stage": stage,
            "Exact_Packet": exact_packet,
        }
        path = queue_payload(root, "deferred/rate_limit", record, receipt, payload)
        return {"disposition": "deferred_rate_limit", "path": str(path)}

    failed_artifact = (
        stage_failed_artifact(root, record, receipt)
        if outcome == "invalid_json" and repair_available
        else None
    )
    if outcome == "invalid_json" and repair_available and failed_artifact is not None:
        payload = {
            "schema_version": RECOVERY_VERSION,
            "Disposition": "targeted_json_repair",
            "record": record,
            "Parent_Attempt": receipt,
            "Failed_Artifact": failed_artifact,
            "Next_Attempt_Number": receipt["attempt_number"] + 1,
            "Next_Repair_Count": receipt["repair_count"] + 1,
            "Stage": stage,
            "Exact_Packet": exact_packet,
        }
        path = queue_payload(root, "retry_queue", record, receipt, payload)
        return {"disposition": "targeted_json_repair", "path": str(path)}

    policy_scope_allowed = (
        outcome in POLICY_FAILURES
        and allow_policy_scope_retry
        and isinstance(receipt.get("blocked_span"), dict)
    )
    can_segment = stage == "extractor" and (
        outcome in SCOPE_RECOVERY or policy_scope_allowed
    )
    if can_segment and split_available:
        units = split_exact_units(record["Text"], max_segment_chars)
        blocked = receipt.get("blocked_span")
        if isinstance(blocked, dict):
            for unit in units:
                overlaps = max(unit["Tag_Start"], blocked["start"]) < min(
                    unit["Tag_End"], blocked["end"]
                )
                unit["Policy_Scope"] = "blocked" if overlaps else "eligible"
                unit["Retry_Allowed"] = not overlaps
            eligible_units = [unit for unit in units if unit["Retry_Allowed"]]
            if not eligible_units:
                disposition, path = quarantine(root, "policy_refusal", record, receipt)
                return {
                    "disposition": disposition,
                    "category": "policy_refusal",
                    "path": str(path),
                }
            _, quarantine_path = quarantine(root, "policy_refusal", record, receipt)
            blocked_units = [
                {
                    key: unit[key]
                    for key in ("Unit_Id", "Tag_Start", "Tag_End", "Unit_SHA256", "Policy_Scope", "Retry_Allowed")
                }
                for unit in units
                if not unit["Retry_Allowed"]
            ]
            queued_units = eligible_units
        else:
            quarantine_path = None
            blocked_units = []
            queued_units = units
        payload = {
            "schema_version": RECOVERY_VERSION,
            "Disposition": "exact_scope_retry",
            "Parent_Record": {
                "Id": record["Id"],
                "Text_SHA256": sha256_text(record["Text"]),
                "Record_SHA256": sha256_json(record),
                "Text_Length": len(record["Text"]),
            },
            "Parent_Attempt": receipt,
            "Stage": stage,
            "Next_Attempt_Number": receipt["attempt_number"] + 1,
            "Split_Depth": 1,
            "No_Recursive_Split": True,
            "Source_Text_Transformation": "none",
            "Exact_Parent_Packet": exact_packet,
            "Child_Receipt_Contract": {
                "split_depth": 1,
                "parent_attempt_id": receipt["attempt_id"],
                "parent_record_sha256": receipt["record_sha256"],
            },
            "Units": queued_units,
            "Blocked_Units": blocked_units,
            "Release_Status": "partial_not_final",
        }
        path = queue_payload(root, "retry_queue", record, receipt, payload)
        result = {
            "disposition": "exact_scope_retry",
            "path": str(path),
            "units": len(queued_units),
        }
        if quarantine_path is not None:
            result["quarantined_parent"] = str(quarantine_path)
        return result

    if outcome in POLICY_FAILURES:
        category = "policy_refusal"
    elif outcome in TRANSIENT | SCOPE_RECOVERY | {"invalid_json"}:
        category = "technical_exhausted"
    else:
        category = "unknown"
    disposition, path = quarantine(root, category, record, receipt)
    return {"disposition": disposition, "category": category, "path": str(path)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Route one CEH runtime failure")
    parser.add_argument("--record-json", type=Path, required=True)
    parser.add_argument("--attempt-receipt", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--max-same-packet-retries", type=int, default=1)
    parser.add_argument("--max-json-repairs", type=int, default=1)
    parser.add_argument("--max-segment-chars", type=int, default=480)
    parser.add_argument(
        "--allow-policy-scope-retry",
        action="store_true",
        help="one exact-text split only; never rewrites or recursively retries a refused unit",
    )
    args = parser.parse_args()
    if args.max_same_packet_retries not in {0, 1}:
        parser.error("--max-same-packet-retries must be 0 or 1")
    if args.max_json_repairs not in {0, 1}:
        parser.error("--max-json-repairs must be 0 or 1")

    try:
        record = normalize_record(load_json(args.record_json))
        receipt = normalize_receipt(load_json(args.attempt_receipt), record)
        result = route_failure(
            record,
            receipt,
            args.output_root,
            max_same_packet_retries=args.max_same_packet_retries,
            max_json_repairs=args.max_json_repairs,
            max_segment_chars=args.max_segment_chars,
            allow_policy_scope_retry=args.allow_policy_scope_retry,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(canonical_json(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
