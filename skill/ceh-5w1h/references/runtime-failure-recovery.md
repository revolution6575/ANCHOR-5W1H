# Runtime Failure Recovery

Read this only after an extractor or critic call fails to return usable output.
This protocol manages execution failures; it never assigns 5W1H semantics.

## Failure Classes And Budgets

```text
success                         -> normal validation
timeout / transport / 5xx       -> same packet once
rate_limit                      -> defer; do not spin
context_length / truncation     -> exact contiguous units, depth 1
invalid_json                    -> one targeted repair using validator errors
content_filter / policy_refusal -> known blocked-scope isolation once, else quarantine
unknown / cancelled             -> quarantine without guessing
```

Default maximums are one same-packet retry, split depth one, and no recursive
retry of a unit that is itself refused. A critic-stage failure does not rerun
the extractor and does not fall back to per-sentence extraction; defer or route
the saved candidate to review instead.

## Non-Evasion Rule

Never translate, paraphrase, delete, mask, encode, insert characters into, or
otherwise alter source text to obtain a different policy decision. Do not use
a sensitive-word dictionary. Classification must come from an explicit runtime
receipt, not from guessing which words caused the failure.

Policy isolation requires both platform permission and a reliable blocked span
in the normalized runtime receipt; without that attribution, quarantine the
whole record. Units are unchanged contiguous source slices with parent offsets
and SHA-256 lineage. Only units outside the blocked span may be retried; a
refused/overlapping unit is quarantined immediately and is not retried or
recursively split. Partial recovery is `ceh-recovery-v1`, never final
`ceh-cluster-v3`.

## No Silent Loss

Use `scripts/route_ceh_runtime_failure.py`. It writes retry/deferred work or:

```text
<run>/unextracted/policy_refusal/raw/<safe-id>.json
<run>/unextracted/technical_exhausted/raw/<safe-id>.json
<run>/unextracted/unknown/raw/<safe-id>.json
<run>/unextracted/<class>/manifest.jsonl
```

The manifest contains hashes, stage, normalized reason, attempt counts, and a
relative raw path; it does not contain source text or the provider's raw error
message. The separate raw file preserves the exact record. SHA-256 is an
integrity identifier, not encryption or anonymization; protect the run folder
accordingly.

Each `ceh-runtime-attempt-v1` receipt must bind the failure to the exact v2
packet using `packet_id`, an accessible `packet_path`, the packet file SHA-256,
and `model_input_sha256`. It also carries independent
`same_packet_retry_count`, `repair_count`, and `split_depth` counters. The
router recomputes the packet file and model-input hashes, verifies stage and
record lineage, and copies the verified packet into the run directory before
queueing work. For invalid JSON, use the separate
`failed_artifact_path/failed_artifact_sha256` pair. A critic packet already
contains its saved candidate, so critic quarantine preserves that candidate
under `partial/` without overloading the failed artifact field.

Only a completely reconciled full record that receives a fresh independent
critic review, result receipt, and all validators may return to the normal
finalizer. Otherwise keep it in `unextracted` or a human review queue.
