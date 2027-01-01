#!/usr/bin/env python3
"""Repair records where a causal relation was written but the WHY slot was not.

A `causes`/`motivates`/`enables` edge from C to E asserts that C answers WHY for
E. Older extractions wrote the edge into `Relations` and then left `why` empty
and listed under `Missing`. The result is a false `Missing`: the record contains
the cause, but every reader and every fill-rate metric is told it does not.

This repair is deterministic and adds no judgement. The causal claim was already
made by the extractor; the script only writes the second half of it into the
role slot, using spans that already exist in the record. It never invents
causality, never edits a slot that already answers the relation, and never
touches a record whose two views already agree.

Cases it cannot repair without judgement -- no exact span covering the source
trigger, or a full `why` slot already pointing elsewhere -- are left untouched
and listed in the report for a critic pass.

    python scripts/repair_role_relation_divergence.py in.json --output out.json
    python scripts/repair_role_relation_divergence.py in.json --report r.json

Without --output nothing is written: the run is a dry audit.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

WHY_RELATIONS = frozenset({"causes", "motivates", "enables"})
WHY_CAP = 2
CLAUSE_BREAKS = "，,。；;！？!?"
TRAILING = "。！？!?；;，,、 \t\r\n"


def normalize(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value).casefold().strip())


def next_node_id(nodes: list[dict[str, Any]]) -> str:
    used = {
        int(m.group(1))
        for node in nodes
        if isinstance(node.get("Node_Id"), str)
        for m in [re.fullmatch(r"N([1-9][0-9]*)", node["Node_Id"])]
        if m
    }
    return "N%d" % (max(used) + 1 if used else 1)


def pick_span(text: str, source: dict[str, Any],
              sentence_span: tuple[int, int] | None) -> tuple[str, int, int] | None:
    """Smallest exact contiguous span that states C and covers C's trigger.

    Preference order: the event summary when it happens to be verbatim source
    text, otherwise the evidence sentence with its terminator trimmed. Both must
    contain the trigger, which is what the structural validator checks.
    """
    trigger = source.get("Trigger") or {}
    t_start, t_end = trigger.get("Tag_Start"), trigger.get("Tag_End")
    if not isinstance(t_start, int) or not isinstance(t_end, int):
        return None

    summary = source.get("Event_Text")
    if isinstance(summary, str) and summary:
        start = text.find(summary)
        if start >= 0 and start <= t_start and t_end <= start + len(summary):
            return summary, start, start + len(summary)

    if sentence_span is None:
        return None
    # Fall back to the clause holding the trigger, not the whole sentence. A
    # sentence often chains several propositions, and handing all of them to one
    # WHY slot is a boundary error even when the causal claim is right.
    start, end = sentence_span
    for lo, hi in clauses(text, start, end):
        if lo <= t_start and t_end <= hi:
            return text[lo:hi], lo, hi
    lo, hi = trim(text, start, end)
    if lo <= t_start and t_end <= hi and hi > lo:
        return text[lo:hi], lo, hi
    return None


def trim(text: str, start: int, end: int) -> tuple[int, int]:
    while end > start and text[end - 1] in TRAILING:
        end -= 1
    while start < end and text[start] in TRAILING:
        start += 1
    return start, end


def clauses(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Clause spans inside one sentence, longest-trigger-bearing first.

    Returns single clauses before adjacent pairs, so the narrowest span that
    still states the proposition wins.
    """
    cuts = [start]
    for i in range(start, end):
        if text[i] in CLAUSE_BREAKS:
            cuts.append(i + 1)
    cuts.append(end)
    parts = []
    for a, b in zip(cuts, cuts[1:]):
        lo, hi = trim(text, a, b)
        if hi > lo:
            parts.append((lo, hi))
    singles = list(parts)
    pairs = [(parts[i][0], parts[i + 1][1]) for i in range(len(parts) - 1)]
    return singles + pairs


def repair_record(record: dict[str, Any], stats: Counter[str],
                  notes: list[dict[str, str]]) -> int:
    text = record.get("Text", "")
    nodes = record.get("Nodes")
    if not isinstance(nodes, list):
        return 0
    record_id = str(record.get("Id", "?"))

    sentences = {
        s.get("Sentence_Id"): (s.get("Tag_Start"), s.get("Tag_End"))
        for s in record.get("Sentences", [])
        if isinstance(s, dict)
    }
    by_text = {
        (node.get("Node_Type"), normalize(node.get("Tag_Text", ""))): node
        for node in nodes
        if isinstance(node, dict)
    }

    def note(code: str, message: str) -> None:
        stats[code] += 1
        notes.append({"record_id": record_id, "code": code, "message": message})

    changed = 0
    for cluster in record.get("Event_Clusters", []):
        if not isinstance(cluster, dict):
            continue
        events = {
            e.get("Event_Id"): e
            for e in cluster.get("Events", [])
            if isinstance(e, dict)
        }
        for relation in cluster.get("Relations", []) or []:
            if not isinstance(relation, dict):
                continue
            if relation.get("Relation") not in WHY_RELATIONS:
                continue
            src_id, tgt_id = relation.get("Source_Event"), relation.get("Target_Event")
            source, target = events.get(src_id), events.get(tgt_id)
            if not isinstance(source, dict) or not isinstance(target, dict):
                continue

            hyperedge = target.get("Event_Hyperedge") or {}
            groups = hyperedge.get("Nodes") or {}
            why = groups.get("why")
            if not isinstance(why, list):
                continue

            # already answered by this source? then the two views agree
            s_trigger = source.get("Trigger") or {}
            st, se = s_trigger.get("Tag_Start"), s_trigger.get("Tag_End")
            answered = False
            for node_id in why:
                node = next((n for n in nodes if n.get("Node_Id") == node_id), None)
                if not node:
                    continue
                if node.get("Refers_To_Event") == src_id:
                    answered = True
                    break
                ns, ne = node.get("Tag_Start"), node.get("Tag_End")
                if all(isinstance(v, int) for v in (ns, ne, st, se)) and ns <= st and se <= ne:
                    answered = True
                    break
            if answered:
                stats["already_consistent"] += 1
                continue

            if len(why) >= WHY_CAP:
                note("skipped_slot_full",
                     "%s: why slot already holds %d nodes that do not answer %s"
                     % (tgt_id, len(why), src_id))
                continue

            evidence = source.get("Evidence") or []
            sent_id = evidence[0] if evidence else None
            sent_span = sentences.get(sent_id)
            if not (isinstance(sent_span, tuple)
                    and all(isinstance(v, int) for v in sent_span)):
                sent_span = None
            picked = pick_span(text, source, sent_span)
            if picked is None:
                note("skipped_no_exact_span",
                     "%s -> %s: no exact contiguous span covers %s's trigger"
                     % (src_id, tgt_id, src_id))
                continue
            span_text, start, end = picked
            if text[start:end] != span_text:
                note("skipped_offset_mismatch", "%s -> %s" % (src_id, tgt_id))
                continue

            key = ("why", normalize(span_text))
            node = by_text.get(key)
            if node is None:
                node = {
                    "Node_Id": next_node_id(nodes),
                    "Node_Type": "why",
                    "Tag_Text": span_text,
                    "Tag_Start": start,
                    "Tag_End": end,
                    "Evidence_Status": "explicit",
                    "Refers_To_Event": src_id,
                }
                nodes.append(node)
                by_text[key] = node
            elif "Refers_To_Event" not in node:
                node["Refers_To_Event"] = src_id

            why.append(node["Node_Id"])

            # the node lives in the source sentence, so that sentence is this
            # event's evidence for WHY and must be listed
            tgt_evidence = target.setdefault("Evidence", [])
            for sid, span in sentences.items():
                if not (isinstance(span, tuple) and all(isinstance(v, int) for v in span)):
                    continue
                if span[0] <= start and end <= span[1] and sid not in tgt_evidence:
                    tgt_evidence.append(sid)

            missing = target.get("Missing")
            if isinstance(missing, list) and "why" in missing:
                missing.remove("why")

            stats["repaired"] += 1
            changed += 1
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Write causal relations into the WHY slots they already assert")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path,
                        help="write the repaired wrapper here; omit for a dry audit")
    parser.add_argument("--report", type=Path, help="write the audit JSON here")
    args = parser.parse_args()

    try:
        with args.input.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2

    stats: Counter[str] = Counter()
    notes: list[dict[str, str]] = []
    touched = 0
    for record in data.get("records", []):
        if isinstance(record, dict) and repair_record(record, stats, notes):
            touched += 1

    report = {
        "tool": "ceh-role-relation-repair-v1",
        "source": str(args.input),
        "records_changed": touched,
        "counts": dict(sorted(stats.items())),
        "unrepaired": notes,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        print("repaired %d why slot(s) across %d record(s) -> %s"
              % (stats["repaired"], touched, args.output))
    else:
        print("DRY RUN: would repair %d why slot(s) across %d record(s)"
              % (stats["repaired"], touched))

    for code, count in sorted(stats.items()):
        print("  %-26s %d" % (code, count))
    print("\nRe-run the validators on the output. Repaired records are still"
          "\nextractor-grade: the causal claim is unchanged, but the span choice"
          "\nis mechanical and belongs in the next critic pass.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
