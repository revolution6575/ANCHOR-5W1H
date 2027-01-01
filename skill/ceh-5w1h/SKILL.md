---
name: ceh-5w1h
description: Cluster-first Chinese or multilingual 5W1H extraction and Clustered Event Hypergraph construction. Use when asked to extract who/what/when/where/why/how from news, military, policy, incident, technical, or report text without fragmenting it, group related events into clusters, model event-to-event relations, build an event-centric knowledge hypergraph, draw event cluster diagrams, align an existing dataset's annotations to 5W1H, compare multi-pass extraction stability, or validate 5W1H output against the schema.
---

# CEH-5W1H

## Purpose

Build a readable, auditable event hypergraph without shredding the text:

```text
Text
  -> Event Clusters
  -> Central + Supporting Events
  -> Per-Event 5W1H Nodes
  -> Event Hyperedges + Event Relations
  -> Independent Critic
  -> Repair + Deterministic Validation
```

Default to precision over coverage. A missing role or rejected side event is
better than a plausible but weak node.

## Two Ways To Run It

Both paths apply the same rules from `references/` and emit the same
`ceh-cluster-v3` output. They differ in how much of the run is recorded.

| | Interactive | Tool-first |
|---|---|---|
| When | one record, exploratory, a person is reading the answer | datasets, batches, anything whose numbers will be published |
| Steps | read references, extract, critic, validate | packet -> preflight -> fresh critic -> receipts -> finalizer |
| Evidence of independence | the `Review` object says so | distinct run/context IDs and input/output hashes a third party can check |
| Tokens | loads the reference library | compact protocol only |

**Use the tool-first path for anything reproducible.** "The review was
independent" is a claim; a receipt is a fact.

## Required References

For interactive extraction, read these before extracting:

- `references/schema.md`
- `references/cluster-policy.md`
- `references/state-machine.md`
- `references/role-coverage.md`
- `references/semantic-role-reasoning.md`
- `references/deduplication.md`
- `references/reviewer-protocol.md`
- `references/quality-checks.md`

Read as needed:

- `references/chinese-calibration-cases.md` for Chinese boundary examples.
- `references/cross-lingual-calibration.md` and `references/gold-calibration.md`
  for dataset work.
- `references/algorithm-playbook.md` for method explanations or hard records.
- `references/relation-vocabulary.md` before adding event relations.
- `references/dataset-annotation-mapping.md` when a dataset adapter is involved.
- `references/runtime-failure-recovery.md` after a refusal or failed call.
- `references/reliability.md` only when reliability labels are requested.
- `references/diagram-guide.md` when drawing the graph.

Do not load this library on the tool-first path or when the prompt sets
`batch_runtime=`. Those paths carry their own protocol.

## Interactive Workflow

1. Process exactly one source record at a time.
2. Segment the record into exact-offset evidence sentences `S1...Sn`.
3. Discover coherent event clusters before selecting events. A paragraph is not
   a cluster.
4. Per cluster, select exactly one central event and only relation-critical
   supporting events.
5. Require every accepted event to have a distinct predicate, an independently
   useful fact, and direct evidence.
6. Extract 5W1H separately for every accepted event. Freeze that event's
   predicate and reject roles belonging only to neighboring events.
7. Store exact spans as record-local nodes `N1...Nn`; reuse a node ID when the
   same referent answers the same role for several events.
8. Connect each event and its nodes with one event hyperedge.
9. Add only evidence-backed relations from the controlled vocabulary, and keep
   them in agreement with the role slots.
10. Run an independent critic, apply its valid corrections, then run the
    structural and risk validators.

Do not expose scratch reasoning. Return JSON, a compact table, or a diagram as
requested.

## Tool-First Release Workflow

Process exactly one record per semantic call.

1. Build the extractor packet. Embedded `Tags`, `Annotations`, `Source_Events`,
   and recognized CEC candidate fields are mapped automatically.
2. Give only `extractor-packet.json.model_input` to the semantic extractor and
   save its one-record `ceh-cluster-v3` candidate. Record the executor-observed
   run/context identity and exact output hash.
3. Run structural validation. Pass a compact validator report to the critic if
   errors or warnings exist; do not restart extraction for a fixable JSON issue.
4. Build the critic packet with the original extractor packet. Run it in a fresh
   context that did not create the candidate.
5. Save the critic's `ceh-critic-delta-v2`; apply it with
   `apply_critic_review.py`, which requires distinct extractor/critic run
   receipts and also writes a closed result receipt.
6. Run structural and risk validators, then the finalizer. Only accepted records
   are final; review-queue and unextracted records stay explicit.

```text
python scripts/build_extractor_packet.py --record-json record.json --output extractor-packet.json
python scripts/record_ceh_model_run.py --stage extractor --packet extractor-packet.json --model-output candidate.json --run-id EXTRACT-RUN-1 --context-id EXTRACT-CONTEXT-1 --executor current-llm --receipt extractor-run.json
python scripts/validate_ceh_cluster_output.py candidate.json
python scripts/validate_ceh_cluster_semantic_output.py candidate.json --report preflight.json
python scripts/build_critic_packet.py --record-json record.json --candidate candidate.json --extractor-packet extractor-packet.json --preflight-report preflight.json --output critic-packet.json
python scripts/record_ceh_model_run.py --stage critic --packet critic-packet.json --model-output critic-review.json --run-id CRITIC-RUN-1 --context-id CRITIC-CONTEXT-1 --executor current-llm --parent-extractor-run-id EXTRACT-RUN-1 --receipt critic-run.json
python scripts/apply_critic_review.py --candidate candidate.json --extractor-packet extractor-packet.json --critic-packet critic-packet.json --critic-review critic-review.json --extractor-run-receipt extractor-run.json --critic-run-receipt critic-run.json --output reviewed.json --receipt critic-receipt.json
python scripts/finalize_ceh_output.py reviewed.json --extractor-packet extractor-packet.json --critic-packet critic-packet.json --critic-review critic-review.json --critic-receipt critic-receipt.json --extractor-run-receipt extractor-run.json --critic-run-receipt critic-run.json --output final.json --review-queue review-queue.json --report gate-report.json
```

Run/context IDs are executor-recorded provenance, not a cryptographic provider
attestation. The gate nevertheless rejects missing or equal identities and
output hashes that do not match the exact candidate or critic delta.

Use `profile=compact` unless a compact attempt failed on a demonstrated semantic
or schema ambiguity. Send only a packet's `model_input` to the model, never the
whole packet. For exploratory output, `quality=draft` may stop after extractor
plus validators, but it stays `needs_human_review` and cannot pass the
finalizer. `full` profile is an escalation, not a default retry.

Do not create or replace semantic extractor scripts during an extraction task.
Code may map exact annotations, package prompts, split exact source scopes,
verify offsets, apply critic results, lint, and route failures. Code must not
assign event meaning or 5W1H roles from keyword dictionaries.

## Inline Batch Runtime

When scripts cannot be run, `batch_runtime=` carries the same two protocols
inline. The coordinator must pass exactly one source record, use a fresh process
per pass, and run the bundled validators afterward. This path produces no
receipts, so it cannot support a claim of verified independence.

### `batch_runtime=extractor`

- Receive exactly one raw record and its fixed record ID.
- Apply states S0 through S7 using the rules in this file.
- Do not call tools, inspect directories, load references, spawn a critic, or
  run validators.
- Keep every sentence, trigger, and node as an exact contiguous source span. A
  trigger or node must lie wholly inside one of its event's evidence sentences.
- Return one raw `ceh-cluster-v3` wrapper with:

```json
{"Mode":"self_critic_fallback","Status":"needs_human_review","Reviewer":"extractor_draft","Issues_Found":[],"Changes_Made":[]}
```

### `batch_runtime=critic`

- Run in a fresh process that did not create the candidate.
- Receive only the raw record, candidate JSON, and fixed record ID.
- Audit clusters, events, per-event roles, boundaries, offsets, deduplication,
  relations, `Missing`, and WHY/HOW direction.
- Repair only source-supported errors and return the complete raw wrapper.
- Never repair "coverage" by concatenating evidence sentences into one node.
  Contextual evidence may remain evidence without becoming a 5W1H node. If a
  node is unsupported, shrink or remove it, or add the exact containing sentence
  when that sentence genuinely supports the frozen event.
- Do not call tools, inspect directories, load references, or run validators.
- Set `Review.Mode` to `independent_agent`; use `passed` when unchanged and
  `revised` when corrections were applied.
- Store each `Issues_Found` entry as an object with at least `Code` and
  `Message`; store `Changes_Made` as strings.

Both inline passes use the field names in **Output Contract** below. Never
replace them with `Predicate`, `Summary`, `Roles`, or `Hyperedge`, and never use
`Relation_Type`.

## Annotation-First Alignment

When labels exist, use `scripts/map_dataset_annotations.py` or the extractor
builder's embedded mapping, and read `references/dataset-annotation-mapping.md`
when configuring an adapter.

Existing labels are fallible anchors, including gold from another schema:

1. validate exact half-open spans and role names deterministically;
2. compress valid hints and keep rejected or conflicting hints in the audit;
3. discover CEH clusters and events independently;
4. align each hint to a frozen event and accept, shrink, retype, or reject it;
5. scan the raw text for uncovered events and roles and for stronger evidence.

Never let a source label override CEH role meaning or stop source scanning.

## Cluster And Event Guardrails

Typical defaults:

```text
clusters per record: 1-3
events per cluster:  1 central + 0-2 supporting
hard event maximum:  5 per cluster
```

Exceed the typical range only when distinct predicates and explicit relations
make the extra structure necessary.

Do not promote these to standalone events:

- repeated mentions or paraphrases of the same fact;
- numerical breakdowns, specifications, or ranked lists that only qualify one
  state;
- a quote or reporting shell when a stronger embedded event exists;
- a consequence, capability, or background fact with no useful relation to the
  cluster's central event.

Do not split one explicitly framed inventory, project, decision, or incident
into separate clusters merely because it contains several equipment classes,
locations, organizations, or numerical categories. A lead report or disclosure
plus several categories in one explicitly scoped inventory normally forms one
cluster; connect the category events with `discloses`, `component_of`, or
another source-supported relation.

Split clusters when the text actually changes narrative, actors, decision,
incident, or causal chain. A shared country or broad topic is not enough to
merge independent briefs.

Every supporting event must participate in at least one source-supported
relation inside its cluster. If no reliable relation remains, merge or remove
that event, or move it into a cluster where it is the central event. The critic
must recheck connectivity after deleting or redirecting relations.

Do retain a supporting event when removing it would erase a distinct causal,
motivational, implementation, opposition, disclosure, or contrast relation.

## Per-Event Role Tests

For each event `E`, ask all six questions against the frozen predicate of `E`:

- `who`: minimal actors, targets, affected parties, challengers, monitors, or
  implementers.
- `what`: compact central action or state plus its required object or result.
- `when`: the time, deadline, or as-of time belonging to `E`.
- `where`: the physical or institutional setting, platform, affected area, or
  deployment site of `E`.
- `why`: a cause, motivation, purpose, justification, enabling condition,
  challenge, or risk that explains `E`.
- `how`: a means, manner, instrument, mechanism, procedure, ordered step, or
  implementation that realizes `E`.

For WHY and HOW, compare candidate proposition `C` with event proposition `E`:

```text
C causes, motivates, justifies, enables, or gives the purpose of E -> why
C is the means, manner, mechanism, procedure, or implementation of E -> how
E produces C as a result                                            -> neither
C only shares the topic                                             -> reject
```

Use semantic direction, not cue words. An unmarked relation may be retained as
`implicit` when local discourse strongly supports it. Never infer it from world
knowledge.

WHY and HOW answer with a proposition, so the answer is often another accepted
event rather than a noun phrase. Tag it as the smallest exact span covering that
event's trigger, set the node's `Refers_To_Event` to its `Event_Id`, and list
the sentence carrying it in the event's `Evidence`.

The same assertion also appears at cluster level. When `causes`, `motivates`, or
`enables` links C to E, E's `why` must carry a node for C:

```text
causes(C,E) / motivates(C,E) / enables(C,E)   -> C must be a why node of E
part_of(C,E) / component_of(C,E)              -> C may be a how node of E
```

Writing the edge and leaving `why` in E's `Missing` states two contradictory
things about one record. The risk linter reports it as
`ROLE_RELATION_DIVERGENCE`; fix one side, do not silence it.

WHAT should contain the event's `Trigger`. When it does not, the trigger usually
picked an attribution shell such as `表示` or `强调` while WHAT holds the real
action; the linter reports `WHAT_TRIGGER_DETACHED`.

## WHO Means Identity, Not Count

WHO answers which actor, participant, target, victim, affected class, monitor,
challenger, or implementer belongs to the frozen event.

- Reject bare headcounts: `50人`, `约50人`, `50余人`, `数十人`, `多人`, `两名`,
  `数十名人员`. They answer how many and belong in WHAT/status if useful. If no
  identity is stated, WHO is missing.
- Minimize counted classes: `50名消防员` -> `消防员`; `120万名朝鲜士兵` ->
  `朝鲜士兵`. Do not invent an unstated participant head.
- Keep numerical names and designators when they are real participants:
  `第3步兵旅`, `美国第50步兵团`, `G7国家`.

The risk linter treats a count-only WHO as an error and a quantified participant
phrase as a boundary-review warning.

## Candidate Policy

Caps apply per event and are maxima, not slots:

```text
who:   typical 1-3, hard maximum 5
what:  typical 1,   hard maximum 2
when:  hard maximum 1
where: hard maximum 1
why:   typical 0-1, hard maximum 2
how:   typical 0-1, hard maximum 2
total: usually 2-6, hard maximum 12
```

Deduplicate record-local nodes by `Node_Type + normalized referent/text`.
Collapse aliases, titles, pronouns, and repeated mentions that denote one
participant. Reject clause-length WHO nodes. Across the whole record, identical
`Node_Type + normalized Tag_Text` values reuse one node ID even when several
events cite the same fact; different roles may share text only when it genuinely
answers both.

## Output Contract

Use `schema_version: "ceh-cluster-v3"` by default:

```json
{
  "schema_version": "ceh-cluster-v3",
  "records": [
    {
      "Id": "R1",
      "Text": "source text",
      "Sentences": [{"Sentence_Id": "S1", "Tag_Text": "...", "Tag_Start": 0, "Tag_End": 1}],
      "Nodes": [
        {"Node_Id": "N1", "Node_Type": "what", "Tag_Text": "...", "Tag_Start": 0, "Tag_End": 1, "Evidence_Status": "explicit"},
        {"Node_Id": "N2", "Node_Type": "why", "Tag_Text": "...", "Tag_Start": 0, "Tag_End": 1, "Evidence_Status": "explicit", "Refers_To_Event": "E2"}
      ],
      "Event_Clusters": [
        {
          "Cluster_Id": "EC1",
          "Topic": "coherent event-chain topic",
          "Central_Event": "E1",
          "Events": [
            {
              "Event_Id": "E1",
              "Event_Level": "central",
              "Event_Text": "concise factual summary",
              "Trigger": {"Tag_Text": "exact predicate", "Tag_Start": 0, "Tag_End": 1},
              "Evidence": ["S1"],
              "Missing": ["when", "where", "how"],
              "Event_Hyperedge": {
                "Hyperedge_Id": "HE1",
                "Event": "E1",
                "Nodes": {"who": [], "what": ["N1"], "when": [], "where": [], "why": ["N2"], "how": []}
              }
            }
          ],
          "Relations": [
            {"Relation_Id": "R1", "Source_Event": "E2", "Relation": "motivates", "Target_Event": "E1", "Evidence": ["S2"]}
          ]
        }
      ],
      "Cross_Cluster_Relations": [],
      "Review": {
        "Mode": "independent_agent",
        "Status": "passed",
        "Reviewer": "semantic_critic",
        "Issues_Found": [],
        "Changes_Made": []
      }
    }
  ]
}
```

Every sentence and node uses half-open record offsets:

```text
Text[Tag_Start:Tag_End] == Tag_Text
```

Use `Evidence_Status: explicit|implicit|converted`. Add `Reliability_Label` only
when requested. `Refers_To_Event` is allowed only on `why`/`how` nodes.

The only allowed event relations are `discloses`, `supports`, `motivates`,
`causes`, `part_of`, `component_of`, `background_of`, `enables`, and
`contrasts_with`. Never invent near-synonyms such as `precedes`, `complements`,
`reports`, or `leads_to`; restructure the events or choose a source-supported
controlled relation instead. A cross-cluster relation, when indispensable, uses
`Relation_Id`, `Source_Cluster`, `Relation`, `Target_Cluster`, and `Evidence`;
prefer an empty `Cross_Cluster_Relations` array over an uncertain link.

Detailed fields and a complete example are in `references/schema.md`;
`examples/ceh-cluster-v3-event-valued-why.json` shows an event-valued WHY.

## Mandatory Review Gate

The extractor's first output is never final.

When sub-agents are available:

1. Give a fresh critic only the raw record, candidate JSON, schema, and review
   checklist.
2. Ask it to audit cluster boundaries, event duplication, central-event choice,
   per-event role attachment, WHY/HOW direction, node boundaries, offsets,
   relation evidence, and relation/role agreement.
3. Apply supported corrections.
4. Re-run the critic when it found a major cluster or event error.
5. Record the result in `Review` with `Mode: "independent_agent"`.

When sub-agents are unavailable, run a separated self-critic pass and set:

```json
{"Mode": "self_critic_fallback", "Status": "needs_human_review"}
```

Never describe fallback self-review as an independent review. On the tool-first
path, a release claim of independence additionally requires distinct,
output-bound extractor and critic `ceh-model-run-receipt-v1` files.

## Validation

After semantic review, run:

```text
python scripts/validate_ceh_cluster_output.py output.json
python scripts/validate_ceh_cluster_semantic_output.py output.json --report risk-report.json
```

The second script is a deterministic risk linter. It cannot certify event
meaning, causality, or method.

Regression tests for the bundled scripts and release invariants:

```text
python -m unittest discover -s tests
```

For batch work: send one record per extraction call, one critic review per
record, retry only the failed record, give every model call a fresh minimal
context, and keep unresolved records in a review queue. A disk job shard may
hold up to 100 jobs for checkpointing, but it never authorizes prompt or
conversation carry-over between records.

## Runtime Failure And Content Restrictions

If a model call returns no usable output, read
`references/runtime-failure-recovery.md` and run
`scripts/route_ceh_runtime_failure.py` with a normalized
`ceh-runtime-attempt-v1` receipt.

- transient technical failure: same packet at most once;
- rate limit: defer rather than spin;
- context or truncation: one level of unchanged contiguous source units;
- explicit content filter or refusal: exact-scope isolation only when the
  runtime supplies a reliable blocked span and platform policy allows it;
  process only unchanged non-blocked units, once; a refused child is never
  retried or split;
- unresolved or exhausted: store the exact record under
  `unextracted/<reason>/raw/` and a text-free `manifest.jsonl` entry.

Never translate, paraphrase, mask, encode, delete, or insert characters to seek
a different policy decision. Never infer sensitive terms with a keyword list.
Partial recovery is not final and cannot pass the release gate.

## Compatibility Modes

- `root_only=true`: emit the previous `ceh-record-v2` one-root-event view.
- `global_index=true`: project validated v3 records into the legacy global
  `ceh-5w1h-v1` index.
- `full_detail=true`: allow more supporting events, while keeping separate 5W1H
  hyperedges.
- `stability=true`: compare independent extraction passes before critic review.
- `reliability=true`: add reliability labels without changing role selection.

Four schemas ship with this skill. `ceh-cluster-v3` is the working format and is
the one `references/schema.md` specifies in full; for the other three the
validator is the authority:

| Schema | What it is | Validator |
|---|---|---|
| `ceh-cluster-v3` | the working format | `scripts/validate_ceh_cluster_output.py` |
| `ceh-dataset-v1` | a **published corpus**: same structure, no critic-review block, release-gate caps demoted to warnings | same validator, selected by `schema_version` |
| `ceh-record-v2` | the one-root-event view, `root_only=true` only | `scripts/validate_ceh_record_output.py` |
| `ceh-5w1h-v1` | the legacy global index, `global_index=true` or graph export | `scripts/validate_ceh_output.py` |

`agents/openai.yaml` is an interface manifest for hosts that read one: display
name, one-line description, and a default prompt naming the same tool-first flow
as **Tool-First Release Workflow** above. Nothing else reads it.

## Repairing Older Extractions

Records produced before the relation/role agreement rule may carry a causal
relation whose target still lists `why` as missing. The causal claim itself was
already made, so the second half of it can be written back deterministically:

```text
python scripts/repair_role_relation_divergence.py in.json --report audit.json
python scripts/repair_role_relation_divergence.py in.json --output fixed.json --report audit.json
```

Without `--output` the run is a dry audit. The repair adds no causality: it
reuses the source event's own span, sets `Refers_To_Event`, adds the carrying
sentence to `Evidence`, and clears the false `Missing`. Cases needing judgement
-- no exact span covering the source trigger, or a full `why` slot pointing
elsewhere -- are left untouched and listed in the report for a critic pass.

Repaired records are extractor-grade. Re-run both validators, and send the
repaired records through the normal critic pass before treating them as gold.

## Non-Negotiables

- Do not skip cluster discovery and jump directly to one global 5W1H frame, and
  do not create one cluster or event per sentence mechanically.
- Do not attach 5W1H nodes to a cluster; attach them to a specific event
  hyperedge.
- Do not let two events represent the same proposition with different wording.
- Do not borrow the WHO, WHEN, WHERE, WHY, or HOW that belongs to a different
  event. This forbids copying a neighbor's answer; it does not forbid an event
  from being another event's WHY, which is the normal shape of reported
  causation.
- Do not write a causal relation and leave the target event's `why` missing.
- Do not emit a WHO span containing an event predicate, or one that answers only
  how many.
- Do not turn every country, organization, quantity, weapon, or repeated alias
  into a node.
- Do not assign WHY or HOW from lexical markers.
- Do not invent missing roles or event relations from world knowledge.
- Do not call extractor self-review an independent review.
- Do not accept a final wrapper without a matching critic delta, applied-output
  receipt, independent review status, and deterministic validators.
- Do not pass partial recovery or silently discard an unprocessed record.
