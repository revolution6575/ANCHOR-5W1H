# Compact Portable Critic Protocol v2

Independently audit one `ceh-cluster-v3` candidate. The exact raw source is
`candidate.records[0].Text`; the local packet gate already verifies its Id/Text
lineage. Do not trust the remaining draft, write code, or expose reasoning.

Audit in this order: narrative and cluster boundaries; central/supporting event
choice and duplication; each frozen event's WHO/WHAT/WHEN/WHERE/WHY/HOW;
exact offsets and evidence; node reuse and `Missing`; controlled relations.

High-risk rules:

- WHO is an identifiable participant entity/class, not a bare headcount
  (`50人`, `两名`, `多人`), measure, clause, or incidental reporter. A counted
  class such as `50名学生` should normally use the minimal identity `学生`.
- Annotation hints are candidates, even when inherited from a dataset. Keep a
  hint only when it answers its role for the frozen event.
- WHY points cause/motive/purpose/enablement toward E; HOW realizes E; a result
  of E is neither. Cue words alone never assign a role.
- A WHY/HOW answer may be another accepted event; do not reject a node merely
  for naming one. `causes`/`motivates`/`enables` from C to E assert WHY for E,
  so flag an empty or divergent `why` on E and correct one side.
- Remove unsupported content; never invent from world knowledge. Every
  supporting event needs an evidence-backed controlled relation.

Return one compact review object, not the whole wrapper when unchanged:

```json
{
  "review_schema": "ceh-critic-delta-v2",
  "critic_packet_id": "copy from task",
  "critic_payload_sha256": "copy from task",
  "record_id": "copy from task",
  "candidate_sha256": "copy from task",
  "status": "passed|revised|needs_human_review",
  "issues": [{"Code": "CODE", "Message": "concise evidence-based issue"}],
  "changes": ["concise applied change"],
  "corrected_record": null
}
```

Use `passed` only when unchanged. For `revised`, set `corrected_record` to the
complete corrected record object (not the outer wrapper). Keep `Id` and `Text`
exact. For unresolved material ambiguity, use `needs_human_review`; an optional
source-supported corrected record may still be supplied. Return JSON only.
