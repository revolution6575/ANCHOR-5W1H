#!/usr/bin/env python3
"""Project existing exact-span dataset labels into compact CEH hint candidates.

The mapper validates and compresses annotations. It never decides event
semantics and never promotes a projected label directly to final CEH output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from ceh_path_safety import guard_output_path
from ceh_who_rules import is_who_count_only as is_bare_headcount


SCHEMA_VERSION = "ceh-annotation-hints-v1"
ROLE_ALIASES = {
    "WHO": "who",
    "PARTICIPANT": "who",
    "SUBJECT": "who",
    "MILITARYFORCE": "who",
    "WHAT": "what",
    "WHAT_CANDIDATE": "what",
    "OBJECT": "what",
    "EQUIPMENT": "what",
    "MATERIALS": "what",
    "CONTENT": "what",
    "WHEN": "when",
    "TIME": "when",
    "DATE": "when",
    "WHERE": "where",
    "LOCATION": "where",
    "AREA": "where",
    "WHY": "why",
    "CAUSE": "why",
    "PURPOSE": "why",
    "HOW": "how",
    "MEAN": "how",
    "MEANS": "how",
    "METHOD": "how",
}
TRUSTED_STATUSES = {"reviewed", "gold", "adjudicated_gold"}
CANONICAL_ROLES = {"who", "what", "when", "where", "why", "how"}
RELATION_CANDIDATES = {
    "discloses",
    "supports",
    "motivates",
    "causes",
    "part_of",
    "component_of",
    "background_of",
    "enables",
    "contrasts_with",
}
GENERIC_ANNOTATION_FIELDS = (
    "Annotations",
    "annotations",
    "Existing_Annotations",
    "existing_annotations",
    "Labels",
    "labels",
    "Tags",
    "tags",
)
EMBEDDED_ANNOTATION_FIELDS = (
    *GENERIC_ANNOTATION_FIELDS,
    "Source_Events",
    "source_events",
    "CEH_Candidate_Hints",
    "Source_Relations",
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def unwrap_record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        records = value["records"]
        if len(records) != 1 or not isinstance(records[0], dict):
            raise ValueError("record wrapper must contain exactly one record")
        value = records[0]
    if not isinstance(value, dict):
        raise ValueError("record JSON must be an object")
    if not isinstance(value.get("Id"), str) or not value["Id"].strip():
        raise ValueError("record Id must be a non-empty string")
    if not isinstance(value.get("Text"), str) or not value["Text"].strip():
        raise ValueError("record Text must be a non-empty string")
    return value


def first_value(item: dict[str, Any], names: Iterable[str]) -> Any:
    for name in names:
        if name in item:
            return item[name]
    return None


def role_key(value: str) -> str:
    return re.sub(r"[\s-]+", "_", value.strip()).upper()


def validate_role_map(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("role map must be a JSON object")
    result: dict[str, str] = {}
    for source_role, target_role in value.items():
        if not isinstance(source_role, str) or not source_role.strip():
            raise ValueError("role map keys must be non-empty strings")
        if not isinstance(target_role, str):
            raise ValueError(f"role map target for {source_role!r} must be a string")
        canonical = ROLE_ALIASES.get(role_key(target_role))
        if canonical not in CANONICAL_ROLES:
            raise ValueError(f"role map target for {source_role!r} is not WHO..HOW")
        result[role_key(source_role)] = canonical
    return result


def normalized_role(value: Any, role_map: dict[str, str] | None = None) -> str | None:
    if not isinstance(value, str):
        return None
    key = role_key(value)
    if role_map and key in role_map:
        return role_map[key]
    return ROLE_ALIASES.get(key)


def source_status(record: dict[str, Any]) -> str:
    value = first_value(
        record,
        ("Annotation_Status", "annotation_status", "Gold_Status", "gold_status"),
    )
    return str(value).strip() if value is not None else "unreviewed"


def extract_span(item: dict[str, Any]) -> tuple[str | None, int | None, int | None]:
    nested = first_value(item, ("Span", "span", "Argument", "argument"))
    if isinstance(nested, dict):
        item = {**nested, **item}
    text = first_value(item, ("Tag_Text", "tag_text", "text", "Text"))
    start = first_value(item, ("Tag_Start", "tag_start", "start", "Start"))
    end = first_value(item, ("Tag_End", "tag_end", "end", "End"))
    return (
        text if isinstance(text, str) else None,
        start if isinstance(start, int) and not isinstance(start, bool) else None,
        end if isinstance(end, int) and not isinstance(end, bool) else None,
    )


def build_hint_bundle(
    value: Any,
    *,
    offset_convention: str = "half-open",
    role_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    if offset_convention not in {"half-open", "inclusive-end"}:
        raise ValueError("offset_convention must be half-open or inclusive-end")
    record = unwrap_record(value)
    record_id = record["Id"]
    text = record["Text"]
    annotation_status = source_status(record)
    trust = "reviewed_anchor" if annotation_status.casefold() in TRUSTED_STATUSES else "candidate"

    spans: list[dict[str, Any]] = []
    triggers: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_spans: set[tuple[Any, ...]] = set()
    seen_triggers: set[tuple[Any, ...]] = set()
    seen_relations: set[tuple[Any, ...]] = set()

    def reject(reason: str, source: str, item: Any, **extra: Any) -> None:
        entry: dict[str, Any] = {"Reason": reason, "Source": source}
        if isinstance(item, dict):
            span_text, start, end = extract_span(item)
            if span_text is not None:
                entry["Tag_Text"] = span_text
            if start is not None:
                entry["Tag_Start"] = start
            if end is not None:
                entry["Tag_End"] = end
        entry.update(extra)
        rejected.append(entry)

    def add_span(
        item: dict[str, Any],
        *,
        proposed_role: Any,
        source: str,
        event_ref: Any = None,
    ) -> None:
        role = normalized_role(proposed_role, role_map)
        if role is None:
            reject("UNSUPPORTED_ROLE", source, item, Proposed_Role=proposed_role)
            return
        span_text, start, end = extract_span(item)
        mapping_status = "exact"
        if span_text is not None and (start is None or end is None):
            occurrences = [match.start() for match in re.finditer(re.escape(span_text), text)]
            if len(occurrences) == 1:
                start = occurrences[0]
                end = start + len(span_text)
                mapping_status = "unique_text_resolved"
            elif not occurrences:
                reject("TEXT_NOT_FOUND", source, item, Proposed_Role=role)
                return
            else:
                reject("AMBIGUOUS_TEXT", source, item, Proposed_Role=role)
                return
        if span_text is None or start is None or end is None:
            reject("SPAN_FIELDS_MISSING", source, item, Proposed_Role=role)
            return
        if offset_convention == "inclusive-end":
            end += 1
            mapping_status = "inclusive_end_converted"
        if start < 0 or end < start or end > len(text) or text[start:end] != span_text:
            reject("OFFSET_MISMATCH", source, item, Proposed_Role=role)
            return
        if role == "who" and is_bare_headcount(span_text):
            reject(
                "WHO_HEADCOUNT_ONLY",
                source,
                item,
                Proposed_Role="who",
                Demoted_To="quantity_context",
            )
            return
        event_value = event_ref if isinstance(event_ref, str) and event_ref else None
        key = (role, span_text.casefold(), start, end, event_value)
        if key in seen_spans:
            return
        seen_spans.add(key)
        hint: dict[str, Any] = {
            "Role_Candidate": role,
            "Tag_Text": span_text,
            "Tag_Start": start,
            "Tag_End": end,
            "Source": source,
            "Trust": trust,
            "Mapping_Status": mapping_status,
        }
        if event_value:
            hint["Event_Ref"] = event_value
        for previous in spans:
            previous_start = previous["Tag_Start"]
            previous_end = previous["Tag_End"]
            overlaps = max(start, previous_start) < min(end, previous_end)
            if not overlaps:
                continue
            if previous["Role_Candidate"] != role and previous_start == start and previous_end == end:
                conflicts.append(
                    {
                        "Code": "ROLE_COLLISION",
                        "Hint_Ids": [previous.get("Hint_Id"), None],
                        "Roles": [previous["Role_Candidate"], role],
                        "Tag_Start": start,
                        "Tag_End": end,
                        "Status": "pending_semantic_resolution",
                    }
                )
            elif previous["Role_Candidate"] == role and (
                previous_start != start or previous_end != end
            ):
                conflicts.append(
                    {
                        "Code": "BOUNDARY_CONFLICT",
                        "Hint_Ids": [previous.get("Hint_Id"), None],
                        "Role": role,
                        "Spans": [[previous_start, previous_end], [start, end]],
                        "Status": "pending_semantic_resolution",
                    }
                )
        spans.append(hint)

    def add_trigger(item: dict[str, Any], *, source: str, event_ref: Any = None) -> None:
        span_text, start, end = extract_span(item)
        if span_text is None or start is None or end is None:
            reject("TRIGGER_FIELDS_MISSING", source, item)
            return
        mapping_status = "exact"
        if offset_convention == "inclusive-end":
            end += 1
            mapping_status = "inclusive_end_converted"
        if start < 0 or end < start or end > len(text) or text[start:end] != span_text:
            reject("TRIGGER_OFFSET_MISMATCH", source, item)
            return
        event_value = event_ref if isinstance(event_ref, str) and event_ref else None
        key = (span_text.casefold(), start, end, event_value)
        if key in seen_triggers:
            return
        seen_triggers.add(key)
        hint: dict[str, Any] = {
            "Tag_Text": span_text,
            "Tag_Start": start,
            "Tag_End": end,
            "Source": source,
            "Trust": trust,
            "Mapping_Status": mapping_status,
        }
        if event_value:
            hint["Event_Ref"] = event_value
        triggers.append(hint)

    for field in GENERIC_ANNOTATION_FIELDS:
        items = record.get(field)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                reject("ANNOTATION_NOT_OBJECT", f"generic:{field}", item)
                continue
            role = first_value(
                item,
                ("5W1H_Label", "Suggested_Role", "suggested_role", "Role", "role", "Label", "label"),
            )
            event_ref = first_value(item, ("Event_Id", "event_id", "Source_Event_Id", "source_event_id"))
            add_span(item, proposed_role=role, source=f"generic:{field}", event_ref=event_ref)

    source_events = record.get("Source_Events")
    if not isinstance(source_events, list):
        source_events = record.get("source_events")
    if isinstance(source_events, list):
        for event in source_events:
            if not isinstance(event, dict):
                reject("SOURCE_EVENT_NOT_OBJECT", "source_event", event)
                continue
            event_ref = first_value(event, ("Source_Event_Id", "source_event_id", "Event_Id", "event_id"))
            event_triggers = first_value(event, ("Triggers", "triggers", "Denoters", "denoters"))
            if isinstance(event_triggers, list):
                for trigger in event_triggers:
                    if isinstance(trigger, dict):
                        add_trigger(trigger, source="source_event:trigger", event_ref=event_ref)
            arguments = first_value(event, ("Arguments", "arguments"))
            if isinstance(arguments, list):
                for argument in arguments:
                    if not isinstance(argument, dict):
                        reject("ARGUMENT_NOT_OBJECT", "source_event:argument", argument)
                        continue
                    role = first_value(
                        argument,
                        ("Suggested_Role", "suggested_role", "5W1H_Label", "Role", "role", "Source_Tag", "source_tag"),
                    )
                    add_span(
                        argument,
                        proposed_role=role,
                        source="source_event:argument",
                        event_ref=event_ref,
                    )

    candidate_hints = record.get("CEH_Candidate_Hints")
    if isinstance(candidate_hints, dict):
        for item in candidate_hints.get("HOW_From_Means_Spans", []):
            if isinstance(item, dict) and isinstance(item.get("Span"), dict):
                add_span(
                    item["Span"],
                    proposed_role="how",
                    source="ceh_candidate:means",
                    event_ref=item.get("Target_Source_Event"),
                )
        for item in candidate_hints.get("WHY_From_Causal_Relations", []):
            if not isinstance(item, dict):
                continue
            source_refs = item.get("Cause_Source_Events")
            target_ref = item.get("Target_Source_Event")
            if not isinstance(source_refs, list) or not isinstance(target_ref, str):
                reject("RELATION_FIELDS_MISSING", "ceh_candidate:causal", item)
                continue
            for source_ref in source_refs:
                if not isinstance(source_ref, str):
                    continue
                key = (source_ref, "causes", target_ref)
                if key in seen_relations:
                    continue
                seen_relations.add(key)
                relations.append(
                    {
                        "Source_Event_Ref": source_ref,
                        "Relation_Candidate": "causes",
                        "Target_Event_Ref": target_ref,
                        "Source": "ceh_candidate:causal",
                        "Trust": trust,
                    }
                )

    source_relations = record.get("Source_Relations", [])
    if not isinstance(source_relations, list):
        source_relations = []
    for source_relation in source_relations:
        if not isinstance(source_relation, dict):
            continue
        relation_type = str(source_relation.get("Source_Relation_Type", "")).casefold()
        resolved = source_relation.get("Resolved_Event_References")
        if relation_type != "causal" or not isinstance(resolved, dict):
            continue
        sources = resolved.get("cause_eid", [])
        targets = resolved.get("effect_eid", [])
        if not isinstance(sources, list) or not isinstance(targets, list):
            continue
        for source_ref in sources:
            for target_ref in targets:
                if not isinstance(source_ref, str) or not isinstance(target_ref, str):
                    continue
                key = (source_ref, "causes", target_ref)
                if key in seen_relations:
                    continue
                seen_relations.add(key)
                relations.append(
                    {
                        "Source_Event_Ref": source_ref,
                        "Relation_Candidate": "causes",
                        "Target_Event_Ref": target_ref,
                        "Source": "source_relation:causal",
                        "Trust": trust,
                    }
                )

    for index, hint in enumerate(spans, start=1):
        hint["Hint_Id"] = f"H{index}"
    for conflict in conflicts:
        ids: list[str] = []
        if conflict["Code"] == "ROLE_COLLISION":
            for hint in spans:
                if (
                    hint["Tag_Start"] == conflict["Tag_Start"]
                    and hint["Tag_End"] == conflict["Tag_End"]
                    and hint["Role_Candidate"] in conflict["Roles"]
                ):
                    ids.append(hint["Hint_Id"])
        else:
            wanted = {tuple(value) for value in conflict["Spans"]}
            for hint in spans:
                if hint["Role_Candidate"] == conflict["Role"] and (
                    hint["Tag_Start"], hint["Tag_End"]
                ) in wanted:
                    ids.append(hint["Hint_Id"])
        conflict["Hint_Ids"] = list(dict.fromkeys(ids))
    for index, hint in enumerate(triggers, start=1):
        hint["Hint_Id"] = f"T{index}"
    for index, hint in enumerate(relations, start=1):
        hint["Hint_Id"] = f"R{index}"

    return {
        "schema_version": SCHEMA_VERSION,
        "record_id": record_id,
        "text_sha256": sha256_text(text),
        "source_annotation_status": annotation_status,
        "policy": "candidate_only_align_then_complete",
        "offset_convention": "half-open",
        "source_offset_convention": offset_convention,
        "role_map_sha256": sha256_json(role_map) if role_map else None,
        "spans": spans,
        "event_triggers": triggers,
        "relation_candidates": relations,
        "conflicts": conflicts,
        "rejected": rejected,
        "summary": {
            "spans": len(spans),
            "event_triggers": len(triggers),
            "relation_candidates": len(relations),
            "conflicts": len(conflicts),
            "rejected": len(rejected),
        },
    }


def revalidate_hint_bundle(
    bundle: Any,
    record: dict[str, str],
) -> dict[str, Any]:
    """Rebuild a precomputed hint bundle from validated, bounded fields only."""
    if not isinstance(bundle, dict) or bundle.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"annotation hint schema must be {SCHEMA_VERSION}")
    if bundle.get("record_id") != record["Id"]:
        raise ValueError("annotation hint record_id does not match the record")
    if bundle.get("text_sha256") != sha256_text(record["Text"]):
        raise ValueError("annotation hint text hash does not match the record")

    source_text = record["Text"]
    spans: list[dict[str, Any]] = []
    triggers: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_spans: set[tuple[Any, ...]] = set()
    seen_triggers: set[tuple[Any, ...]] = set()
    seen_relations: set[tuple[Any, ...]] = set()

    def valid_span_fields(item: Any) -> tuple[str, int, int] | None:
        if not isinstance(item, dict):
            return None
        span_text = item.get("Tag_Text")
        start = item.get("Tag_Start")
        end = item.get("Tag_End")
        if (
            not isinstance(span_text, str)
            or not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
            or start < 0
            or end < start
            or end > len(source_text)
            or source_text[start:end] != span_text
        ):
            return None
        return span_text, start, end

    raw_spans = bundle.get("spans", [])
    if not isinstance(raw_spans, list):
        raw_spans = []
        rejected.append({"Reason": "SPANS_NOT_ARRAY"})
    for index, item in enumerate(raw_spans, start=1):
        fields = valid_span_fields(item)
        role = item.get("Role_Candidate") if isinstance(item, dict) else None
        if fields is None:
            rejected.append({"Reason": "PREBUILT_SPAN_INVALID", "Index": index})
            continue
        if role not in CANONICAL_ROLES:
            rejected.append({"Reason": "PREBUILT_ROLE_INVALID", "Index": index})
            continue
        span_text, start, end = fields
        if role == "who" and is_bare_headcount(span_text):
            rejected.append(
                {
                    "Reason": "WHO_HEADCOUNT_ONLY",
                    "Index": index,
                    "Demoted_To": "quantity_context",
                }
            )
            continue
        event_ref = item.get("Event_Ref")
        event_ref = event_ref if isinstance(event_ref, str) and event_ref else None
        key = (role, span_text.casefold(), start, end, event_ref)
        if key in seen_spans:
            continue
        seen_spans.add(key)
        spans.append(
            {
                "Hint_Id": f"H{len(spans) + 1}",
                "Role_Candidate": role,
                "Tag_Text": span_text,
                "Tag_Start": start,
                "Tag_End": end,
                "Event_Ref": event_ref,
            }
        )

    raw_triggers = bundle.get("event_triggers", [])
    if not isinstance(raw_triggers, list):
        raw_triggers = []
        rejected.append({"Reason": "TRIGGERS_NOT_ARRAY"})
    for index, item in enumerate(raw_triggers, start=1):
        fields = valid_span_fields(item)
        if fields is None:
            rejected.append({"Reason": "PREBUILT_TRIGGER_INVALID", "Index": index})
            continue
        span_text, start, end = fields
        event_ref = item.get("Event_Ref") if isinstance(item, dict) else None
        event_ref = event_ref if isinstance(event_ref, str) and event_ref else None
        key = (span_text.casefold(), start, end, event_ref)
        if key in seen_triggers:
            continue
        seen_triggers.add(key)
        triggers.append(
            {
                "Hint_Id": f"T{len(triggers) + 1}",
                "Tag_Text": span_text,
                "Tag_Start": start,
                "Tag_End": end,
                "Event_Ref": event_ref,
            }
        )

    raw_relations = bundle.get("relation_candidates", [])
    if not isinstance(raw_relations, list):
        raw_relations = []
        rejected.append({"Reason": "RELATIONS_NOT_ARRAY"})
    for index, item in enumerate(raw_relations, start=1):
        if not isinstance(item, dict):
            rejected.append({"Reason": "PREBUILT_RELATION_INVALID", "Index": index})
            continue
        source_ref = item.get("Source_Event_Ref")
        relation = item.get("Relation_Candidate")
        target_ref = item.get("Target_Event_Ref")
        if (
            not isinstance(source_ref, str)
            or not source_ref
            or relation not in RELATION_CANDIDATES
            or not isinstance(target_ref, str)
            or not target_ref
        ):
            rejected.append({"Reason": "PREBUILT_RELATION_INVALID", "Index": index})
            continue
        key = (source_ref, relation, target_ref)
        if key in seen_relations:
            continue
        seen_relations.add(key)
        relations.append(
            {
                "Hint_Id": f"R{len(relations) + 1}",
                "Source_Event_Ref": source_ref,
                "Relation_Candidate": relation,
                "Target_Event_Ref": target_ref,
            }
        )

    source_status = bundle.get("source_annotation_status", "unreviewed")
    if not isinstance(source_status, str):
        source_status = "unreviewed"
    source_status = source_status[:64]
    conflicts = bundle.get("conflicts", [])
    conflict_count = len(conflicts) if isinstance(conflicts, list) else 0
    prior_rejected = bundle.get("rejected", [])
    prior_rejected_count = len(prior_rejected) if isinstance(prior_rejected, list) else 0
    return {
        "schema_version": SCHEMA_VERSION,
        "record_id": record["Id"],
        "text_sha256": sha256_text(source_text),
        "source_annotation_status": source_status,
        "policy": "candidate_only_align_then_complete",
        "spans": spans,
        "event_triggers": triggers,
        "relation_candidates": relations,
        "conflicts": [{"Code": "PREBUILT_CONFLICT", "Count": conflict_count}]
        if conflict_count
        else [],
        "rejected": [
            *([{"Reason": "PREBUILT_REJECTED", "Count": prior_rejected_count}]
              if prior_rejected_count
              else []),
            *rejected,
        ],
        "summary": {
            "spans": len(spans),
            "event_triggers": len(triggers),
            "relation_candidates": len(relations),
            "conflicts": conflict_count,
            "rejected": prior_rejected_count + len(rejected),
        },
    }


def compact_hint_bundle(
    bundle: dict[str, Any],
    max_hints: int = 20,
    max_chars: int = 2800,
) -> dict[str, Any] | None:
    if bundle.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"annotation hint schema must be {SCHEMA_VERSION}")
    if max_hints < 1:
        raise ValueError("max_hints must be positive")
    if max_chars < 256:
        raise ValueError("max_chars must be at least 256")

    groups: dict[str, list[dict[str, Any]]] = {}
    for field in ("spans", "event_triggers", "relation_candidates"):
        values = bundle.get(field, [])
        groups[field] = [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []
    # Preserve stable source order within each role while round-robining roles,
    # so an annotation-heavy WHO list cannot consume the whole hint budget.
    role_buckets = {
        role: [
            value
            for value in groups["spans"]
            if value.get("Role_Candidate") == role
        ]
        for role in ("who", "what", "when", "where", "why", "how")
    }
    balanced_spans: list[dict[str, Any]] = []
    role_index = 0
    while any(role_index < len(values) for values in role_buckets.values()):
        for role in ("who", "what", "when", "where", "why", "how"):
            values = role_buckets[role]
            if role_index < len(values):
                balanced_spans.append(values[role_index])
        role_index += 1
    known_ids = {id(value) for value in balanced_spans}
    balanced_spans.extend(value for value in groups["spans"] if id(value) not in known_ids)
    groups["spans"] = balanced_spans
    total = sum(len(values) for values in groups.values())
    if not total:
        return None

    compact: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_id": bundle.get("record_id"),
        "text_sha256": bundle.get("text_sha256"),
        "source_annotation_status": bundle.get("source_annotation_status", "unreviewed"),
        "policy": "candidate_only_align_then_complete",
        "span_row": ["id", "role", "text", "start", "end", "event_ref"],
        "trigger_row": ["id", "text", "start", "end", "event_ref"],
        "relation_row": ["id", "source_event", "relation", "target_event"],
        "spans": [],
        "event_triggers": [],
        "relation_candidates": [],
        "hint_count_total": total,
        "hint_count_sent": 0,
        "truncated": False,
        "rejected_count": (
            bundle.get("summary", {}).get("rejected", 0)
            if isinstance(bundle.get("summary"), dict)
            else 0
        ),
        "conflict_count": (
            bundle.get("summary", {}).get("conflicts", 0)
            if isinstance(bundle.get("summary"), dict)
            else 0
        ),
    }

    def row(field: str, value: dict[str, Any]) -> list[Any]:
        if field == "spans":
            return [
                value.get("Hint_Id"),
                value.get("Role_Candidate"),
                value.get("Tag_Text"),
                value.get("Tag_Start"),
                value.get("Tag_End"),
                value.get("Event_Ref"),
            ]
        if field == "event_triggers":
            return [
                value.get("Hint_Id"),
                value.get("Tag_Text"),
                value.get("Tag_Start"),
                value.get("Tag_End"),
                value.get("Event_Ref"),
            ]
        return [
            value.get("Hint_Id"),
            value.get("Source_Event_Ref"),
            value.get("Relation_Candidate"),
            value.get("Target_Event_Ref"),
        ]

    # Preserve a mixture of role spans and event anchors. Relations are rare and
    # get first opportunity; spans get two turns for each trigger turn.
    cursors = {field: 0 for field in groups}
    schedule = ("relation_candidates", "spans", "spans", "event_triggers")
    while compact["hint_count_sent"] < max_hints:
        progressed = False
        for field in schedule:
            index = cursors[field]
            if index >= len(groups[field]) or compact["hint_count_sent"] >= max_hints:
                continue
            value = row(field, groups[field][index])
            trial = dict(compact)
            trial["spans"] = list(compact["spans"])
            trial["event_triggers"] = list(compact["event_triggers"])
            trial["relation_candidates"] = list(compact["relation_candidates"])
            trial[field].append(value)
            trial["hint_count_sent"] += 1
            if len(canonical_json(trial)) > max_chars:
                cursors[field] += 1
                continue
            compact = trial
            cursors[field] += 1
            progressed = True
        if not progressed:
            break
        if all(cursors[field] >= len(groups[field]) for field in groups):
            break
    compact["truncated"] = compact["hint_count_sent"] < total
    return compact


def write_json(value: dict[str, Any], destination: str) -> None:
    if destination == "-":
        json.dump(value, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Map existing exact-span annotations into CEH candidate hints"
    )
    parser.add_argument("input", type=Path, help="annotated one-record JSON")
    parser.add_argument("--output", default="-", help="hint bundle path; default stdout")
    parser.add_argument(
        "--offset-convention",
        choices=("half-open", "inclusive-end"),
        default="half-open",
        help="source offset convention; conversion is never guessed",
    )
    parser.add_argument(
        "--role-map",
        type=Path,
        help="explicit JSON object mapping dataset labels to WHO..HOW",
    )
    args = parser.parse_args()

    try:
        guard_output_path(
            args.output,
            {"input": args.input, "--role-map": args.role_map},
            output_label="--output",
        )
    except ValueError as exc:
        parser.error(str(exc))

    try:
        role_map = validate_role_map(load_json(args.role_map)) if args.role_map else None
        bundle = build_hint_bundle(
            load_json(args.input),
            offset_convention=args.offset_convention,
            role_map=role_map,
        )
        write_json(bundle, args.output)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        "HINTS_READY: "
        f"{bundle['summary']['spans']} span(s), "
        f"{bundle['summary']['event_triggers']} trigger(s), "
        f"{bundle['summary']['rejected']} rejected",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
