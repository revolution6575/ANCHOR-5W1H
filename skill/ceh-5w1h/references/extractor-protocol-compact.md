# Compact Portable Extractor Protocol v2

Extract one record semantically and return one `ceh-cluster-v3` JSON wrapper.
Do not write code or expose reasoning.

1. Preserve `Id` and `Text`; use exact contiguous half-open spans.
2. Discover coherent event clusters first. Each cluster has one central event
   and only distinct, relation-critical supporting events (normally 0-2).
3. Freeze each event predicate, then attach its own sparse 5W1H:
   - `who`: a minimal identifiable participant entity or participant class.
     A bare headcount such as `50人`, `两名`, or `多人` is quantity/result
     evidence, never WHO. In `50名学生`, `学生` is the participant identity;
     retain the count with WHAT/status only when useful.
   - `what`: compact action/state plus required object or result.
   - `when` / `where`: time and setting of this event, not publication metadata
     or an actor country by default.
   - `why`: cause, motive, purpose, justification, or enabling condition of E.
   - `how`: means, mechanism, procedure, instrument, or implementation of E.
     A result produced by E is neither WHY nor HOW.
4. Treat supplied annotation hints as fallible span anchors. A slot is covered
   only after its hint passes event-link, role, and boundary tests. Reuse valid
   exact spans, reject mismatches, and still scan the raw source for uncovered
   events/roles or stronger evidence. Never treat legacy labels as auto-gold.
5. Reuse a record-local node for the same role and referent. Every supporting
   event needs a controlled, evidence-backed relation.
6. Use only: `discloses`, `supports`, `motivates`, `causes`, `part_of`,
   `component_of`, `background_of`, `enables`, `contrasts_with`.
7. A WHY/HOW answer may itself be an accepted event; tag the smallest exact
   span covering that event's trigger and list its sentence in that event's
   `Evidence`. `causes`/`motivates`/`enables` from C to E assert WHY, so E's
   `why` must carry a node for C: add it or drop the relation, and never leave
   `why` in E's `Missing` while the edge stands.
8. Mark the extractor draft:
   `Review.Mode=self_critic_fallback`, `Status=needs_human_review`,
   `Reviewer=extractor_draft`. Missing roles stay empty and appear in `Missing`.

Required fields are exactly those in `ceh-cluster-v3`: `Sentences`, `Nodes`,
`Event_Clusters`, per-event `Trigger`, `Evidence`, `Missing`,
`Event_Hyperedge`, cluster `Relations`, `Cross_Cluster_Relations`, and `Review`.
Every sentence, trigger, and node must satisfy
`Text[Tag_Start:Tag_End] == Tag_Text` and lie inside an evidence sentence for
its event. Return JSON only.

Minimal shape (arrays may be empty, named fields may not be renamed):

```json
{"schema_version":"ceh-cluster-v3","records":[{"Id":"R1","Text":"...","Sentences":[{"Sentence_Id":"S1","Tag_Text":"...","Tag_Start":0,"Tag_End":1}],"Nodes":[{"Node_Id":"N1","Node_Type":"what","Tag_Text":"...","Tag_Start":0,"Tag_End":1,"Evidence_Status":"explicit"}],"Event_Clusters":[{"Cluster_Id":"EC1","Topic":"...","Central_Event":"E1","Events":[{"Event_Id":"E1","Event_Level":"central","Event_Text":"...","Trigger":{"Tag_Text":"...","Tag_Start":0,"Tag_End":1},"Evidence":["S1"],"Missing":["who"],"Event_Hyperedge":{"Hyperedge_Id":"HE1","Event":"E1","Nodes":{"who":[],"what":["N1"],"when":[],"where":[],"why":[],"how":[]}}}],"Relations":[]}],"Cross_Cluster_Relations":[],"Review":{"Mode":"self_critic_fallback","Status":"needs_human_review","Reviewer":"extractor_draft","Issues_Found":[],"Changes_Made":[]}}]}
```
