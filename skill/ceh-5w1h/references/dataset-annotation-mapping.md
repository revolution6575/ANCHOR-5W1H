# Dataset Annotation Mapping

Read this only when a source record already contains annotations or the user
supplies a separate annotation file.

## Align, Then Complete

Use existing labels as candidate anchors, not as a second full prompt:

```text
source annotations
  -> deterministic exact-span validation and role projection
  -> compact hint bundle
  -> align each hint to a frozen CEH event
  -> reuse only hints that pass event-link, role, and boundary tests
  -> scan the source for uncovered events/roles and better evidence
```

Run `scripts/map_dataset_annotations.py`, or let
`build_extractor_packet.py --record-json ...` map recognized embedded labels.
The mapper verifies offsets and compresses only useful evidence into
`ceh-annotation-hints-v1`; it does not decide event semantics.
For a dataset-specific label vocabulary, pass an explicit JSON object with
`--role-map role-map.json`; unknown labels are never guessed. Use
`--offset-convention inclusive-end` only when that source convention is known;
the mapper never auto-detects or silently repairs offsets.

## Projection Defaults

- These are dataset-specific candidate maps, not universal label meanings.
- CEC `Participant/Time/Location` -> WHO/WHEN/WHERE candidates.
- CEC `Object` -> WHAT candidate; `Mean/Means` -> HOW candidate.
- CEC `Denoter` -> trigger candidate; `Causal` -> event-relation/WHY clue.
- CMNEE actor or military-force roles -> WHO candidate; equipment/object ->
  WHAT candidate; date/location -> WHEN/WHERE candidate.
- Generic exact-span `WHO..HOW` labels retain their proposed role. Unknown
  labels are rejected unless a caller supplies an explicit mapping upstream.

`source_projected`, `silver`, `reviewed`, and `adjudicated_gold` describe the
source annotation, not automatic CEH correctness. Event alignment is still
required because a valid entity label can belong to a neighboring predicate.

Bare cardinalities such as `50人`, `两名`, and `多人` are demoted from WHO and
kept only in the mapper's rejection audit. A span containing an identity head,
such as `50名学生`, remains a candidate but should normally be minimized to
`学生` during semantic extraction.

Invalid offsets, cross-record hints, and unsupported labels stay in `rejected`.
Same-span cross-role and overlapping-boundary cases stay in `conflicts` for
semantic resolution because some WHO/WHERE reuse is legitimate. Neither list
is silently inserted into a model packet. Packet hint caps are budgets, not
coverage targets. If truncation occurs, the packet records total/sent counts.
The full deterministic mapping receipt stays in the local packet, outside
`model_input`; its hash is inherited by the critic/result receipt and checked
by the finalizer. This preserves rejected/conflicting/truncated annotation
provenance without spending model tokens on the audit payload.
