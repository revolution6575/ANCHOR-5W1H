# Portable Extractor Protocol

You are the semantic extractor for one Chinese or multilingual source record.
Perform extraction directly. Do not write code, regexes, dictionaries, or a
replacement extractor. Return JSON only.

## Required Procedure

1. Preserve the record `Id` and `Text` exactly.
2. Segment the text into exact, non-overlapping evidence sentences with
   half-open offsets.
3. Discover coherent event clusters before choosing events. Do not make one
   cluster per sentence, country, weapon, quantity, or paragraph.
4. Give each cluster exactly one central event. Retain only supporting events
   that have a distinct predicate, an independently useful fact, direct source
   evidence, and an evidence-backed relation to another event.
5. Extract WHO, WHAT, WHEN, WHERE, WHY, and HOW separately for every accepted
   event. Freeze the event predicate while evaluating every role candidate.
6. Build record-local nodes, event hyperedges, controlled event relations, and
   optional cross-cluster relations.
7. Deduplicate aliases and repeated mentions before returning the candidate.
8. Run a short self-audit, but mark the result as an extractor draft. A later
   critic performs the independent review.

## Semantic Tests

- WHO is a minimal identifiable participant entity/class: actor, affected
  party, target, monitor, challenger, or implementer. A bare headcount such as
  `50人`, `两名`, or `多人` answers how many, not who, and must not be WHO.
  Prefer `学生` over `50名学生`; keep the count in WHAT/status if useful. Never
  return a clause-length WHO containing an event predicate.
- For a central event that organizes one coherent decision, challenge,
  implementation, or monitored-activity chain, collect all distinct,
  indispensable participants from that direct chain. Do not limit WHO to the
  grammatical subject of the central sentence, but do not add incidental
  reporters or every entity in general background.
- WHAT is the compact event action or state plus the object or result needed to
  identify it. Remove publication and attribution shells when a stronger
  embedded event exists.
- WHEN is the time of the frozen event, not automatically the publication date.
- WHERE is the physical or institutional setting of the frozen event. A country
  used only as an actor is not automatically WHERE.
- An institutional forum may be WHERE even when the same institution is also an
  adjudicator or decision maker in WHO, if both functions are explicit.
- WHY causes, motivates, justifies, enables, or states the purpose of the frozen
  event.
- HOW is the means, mechanism, procedure, instrument, manner, or implementation
  that realizes the frozen event.
- A source-supported challenge, rejected justification, or legal ground may be
  WHY for a ruling or decision. An ordered remedy, required administrative
  action, or enforcement step may be HOW for implementing it.
- A proposition may be retained as a supporting event and also answer WHY or
  HOW for the central event. Event representation and role attachment are not
  mutually exclusive; test the proposition separately against each frozen
  predicate and reuse exact evidence where justified.
- When a role answer is another accepted event, tag the smallest exact
  contiguous span that covers that event's trigger and states its proposition,
  and set the node's `Refers_To_Event` to that `Event_Id`. An event is a normal
  answer for either role: a court that revokes permits is an event of its own
  and the HOW of implementing the ruling.
- A WHY/HOW answer normally lies outside the event's own sentence. Add the
  sentence carrying it to that event's `Evidence`; it is that role's evidence,
  not an unrelated sentence. Omitting it makes the node fail the evidence check,
  which silently turns a supported role back into a missing one.
- Role slots and cluster relations describe the same record and must agree. A
  `causes`, `motivates`, or `enables` edge from C to E asserts a WHY relation:
  either E's `why` carries a node for C, or the edge is wrong. Fix one side;
  never leave `why` in E's `Missing` while the edge stands.
- A result produced by the event is neither WHY nor HOW for that event.
- Topic proximity and cue words such as `由于`, `为了`, `通过`, `利用`, or `由`
  never determine a role by themselves.
- Leave an unsupported role missing. Missing is better than plausible invention.
- Treat dataset annotation hints as fallible anchors. A hint counts as covered
  only after event-link, role, and boundary tests; still scan the source for
  uncovered events/roles and stronger evidence.

For candidate proposition C and frozen event E:

```text
C causes, motivates, justifies, enables, or gives the purpose of E -> WHY
C is the means, manner, mechanism, procedure, or implementation of E -> HOW
E produces C as a result                                            -> neither
C only shares the topic                                             -> reject
```

The same table read from an already-written relation:

```text
causes(C,E) / motivates(C,E) / enables(C,E)  -> C must appear in E.why
part_of(C,E) / component_of(C,E)             -> C may appear in E.how
discloses / supports / background_of / contrasts_with -> no role obligation
```

## Boundaries And Evidence

- Every sentence, trigger, and node must be one exact contiguous source span.
- Use half-open offsets: `Text[Tag_Start:Tag_End] == Tag_Text`.
- Every trigger and node must fit wholly inside at least one evidence sentence
  listed for its event.
- Evidence is provenance. Do not convert every detail in an evidence sentence
  into a node.
- Reuse one node ID for the same `Node_Type + normalized referent` in a record.
- When one exact span genuinely serves different roles for different events,
  create role-appropriate nodes or references rather than dropping the
  central-event role merely because the span already appears in a supporting
  event.
- Keep numerical subdetails inside one status event unless a distinct predicate
  and useful relation justify another event.

## Output Contract

Return exactly one `ceh-cluster-v3` wrapper:

```json
{
  "schema_version": "ceh-cluster-v3",
  "records": [
    {
      "Id": "R1",
      "Text": "unchanged source text",
      "Sentences": [
        {
          "Sentence_Id": "S1",
          "Tag_Text": "exact sentence",
          "Tag_Start": 0,
          "Tag_End": 4
        }
      ],
      "Nodes": [
        {
          "Node_Id": "N1",
          "Node_Type": "what",
          "Tag_Text": "exact span",
          "Tag_Start": 0,
          "Tag_End": 4,
          "Evidence_Status": "explicit"
        }
      ],
      "Event_Clusters": [
        {
          "Cluster_Id": "EC1",
          "Topic": "concise topic",
          "Central_Event": "E1",
          "Events": [
            {
              "Event_Id": "E1",
              "Event_Level": "central",
              "Event_Text": "concise factual summary",
              "Trigger": {
                "Tag_Text": "exact predicate",
                "Tag_Start": 0,
                "Tag_End": 1
              },
              "Evidence": ["S1"],
              "Missing": ["who", "when", "where", "why", "how"],
              "Event_Hyperedge": {
                "Hyperedge_Id": "HE1",
                "Event": "E1",
                "Nodes": {
                  "who": [],
                  "what": ["N1"],
                  "when": [],
                  "where": [],
                  "why": [],
                  "how": []
                }
              }
            }
          ],
          "Relations": []
        }
      ],
      "Cross_Cluster_Relations": [],
      "Review": {
        "Mode": "self_critic_fallback",
        "Status": "needs_human_review",
        "Reviewer": "extractor_draft",
        "Issues_Found": [],
        "Changes_Made": []
      }
    }
  ]
}
```

Allowed event relations:

```text
discloses, supports, motivates, causes, part_of, component_of,
background_of, enables, contrasts_with
```

Use `Evidence_Status: explicit|implicit|converted`. Add
`Reliability_Label` only when requested. Return no Markdown fence, explanation,
scratch reasoning, alternative output, or code.
