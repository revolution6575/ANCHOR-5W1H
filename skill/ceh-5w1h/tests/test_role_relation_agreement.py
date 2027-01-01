"""Relations and role slots must tell one story.

A `causes`/`motivates`/`enables` edge from C to E asserts that C answers WHY for
E. That assertion is written in two places -- the cluster relation list and the
target event's hyperedge -- so the two can silently diverge. When they do, the
target event ends up with `why` marked as missing even though the record itself
records the cause, which corrupts the data and every fill-rate metric read from
it.

These tests pin the deterministic half of that rule so a later token-budget pass
cannot quietly drop it again.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import repair_role_relation_divergence
import validate_ceh_cluster_output
import validate_ceh_cluster_semantic_output


TEXT = "俄罗斯认为该系统会削弱其核威慑力。俄罗斯将利用建模展示该系统的危害。"
CAUSE = "俄罗斯认为该系统会削弱其核威慑力"
EFFECT_TRIGGER = "展示"
CAUSE_TRIGGER = "削弱"


def wrapper(
    *,
    relation: str | None = "motivates",
    why_nodes: list[str] | None = None,
    refers_to: str | None = "E1",
    why_missing: bool = True,
) -> dict:
    """One record with two events; the caller decides how the two views disagree."""
    cause_start = 0
    cause_end = len(CAUSE)
    sent2_start = cause_end + 1
    trigger_start = TEXT.index(EFFECT_TRIGGER)
    why_nodes = [] if why_nodes is None else why_nodes

    cause_node = {
        "Node_Id": "N3",
        "Node_Type": "why",
        "Tag_Text": CAUSE,
        "Tag_Start": cause_start,
        "Tag_End": cause_end,
        "Evidence_Status": "explicit",
    }
    if refers_to is not None:
        cause_node["Refers_To_Event"] = refers_to

    nodes = [
        {
            "Node_Id": "N1",
            "Node_Type": "what",
            "Tag_Text": "削弱其核威慑力",
            "Tag_Start": TEXT.index("削弱其核威慑力"),
            "Tag_End": TEXT.index("削弱其核威慑力") + 7,
            "Evidence_Status": "explicit",
        },
        {
            "Node_Id": "N2",
            "Node_Type": "what",
            "Tag_Text": "展示该系统的危害",
            "Tag_Start": trigger_start,
            "Tag_End": trigger_start + 8,
            "Evidence_Status": "explicit",
        },
        cause_node,
    ]

    def event(eid: str, level: str, text: str, trig: str, t0: int, sid: str,
              what_node: str, why: list[str], missing: list[str], heid: str,
              extra_evidence: list[str] | None = None) -> dict:
        return {
            "Event_Id": eid,
            "Event_Level": level,
            "Event_Text": text,
            "Trigger": {"Tag_Text": trig, "Tag_Start": t0, "Tag_End": t0 + len(trig)},
            "Evidence": [sid] + list(extra_evidence or []),
            "Missing": missing,
            "Event_Hyperedge": {
                "Hyperedge_Id": heid,
                "Event": eid,
                "Nodes": {
                    "who": [], "what": [what_node], "when": [], "where": [],
                    "why": why, "how": [],
                },
            },
        }

    e2_missing = ["who", "when", "where", "how"]
    if why_missing:
        e2_missing.append("why")

    return {
        "schema_version": "ceh-cluster-v3",
        "records": [
            {
                "Id": "R1",
                "Text": TEXT,
                "Sentences": [
                    {"Sentence_Id": "S1", "Tag_Text": TEXT[:sent2_start],
                     "Tag_Start": 0, "Tag_End": sent2_start},
                    {"Sentence_Id": "S2", "Tag_Text": TEXT[sent2_start:],
                     "Tag_Start": sent2_start, "Tag_End": len(TEXT)},
                ],
                "Nodes": nodes,
                "Event_Clusters": [
                    {
                        "Cluster_Id": "EC1",
                        "Topic": "导弹防御系统争议",
                        "Central_Event": "E2",
                        "Events": [
                            event("E1", "supporting", "俄罗斯认为该系统会削弱其核威慑力",
                                  "削弱", TEXT.index("削弱"), "S1", "N1",
                                  [], ["who", "when", "where", "why", "how"], "HE1"),
                            # 取了跨句 WHY 的事件，必须把承载它的那一句列进 Evidence
                            event("E2", "central", "俄罗斯将利用建模展示该系统的危害",
                                  EFFECT_TRIGGER, trigger_start, "S2", "N2",
                                  why_nodes, e2_missing, "HE2",
                                  extra_evidence=["S1"] if why_nodes else None),
                        ],
                        "Relations": (
                            [] if relation is None else
                            [{
                                "Relation_Id": "R1",
                                "Relation": relation,
                                "Source_Event": "E1",
                                "Target_Event": "E2",
                                "Evidence": ["S1", "S2"],
                            }]
                        ),
                    }
                ],
                "Cross_Cluster_Relations": [],
                "Review": {
                    "Mode": "self_critic_fallback",
                    "Status": "needs_human_review",
                    "Reviewer": "extractor_draft",
                    "Issues_Found": [],
                    "Changes_Made": [],
                },
            }
        ],
    }


def lint_codes(data: dict) -> set[str]:
    issues, counts = validate_ceh_cluster_semantic_output.cluster_risks(data, 100)
    return {key.split(":", 1)[1] for key in counts}


def structural_errors(data: dict) -> list[str]:
    errors: list[str] = []
    validate_ceh_cluster_output.validate_record(data["records"][0], 0, errors)
    return errors


class RoleRelationAgreementTests(unittest.TestCase):
    def test_causal_edge_with_empty_why_is_an_error(self) -> None:
        """The exact defect: the cause is in Relations, the slot says missing."""
        data = wrapper(why_nodes=[], why_missing=True)
        self.assertIn("ROLE_RELATION_DIVERGENCE", lint_codes(data))

    def test_every_why_relation_is_covered(self) -> None:
        for name in ("causes", "motivates", "enables"):
            with self.subTest(relation=name):
                data = wrapper(relation=name, why_nodes=[], why_missing=True)
                self.assertIn("ROLE_RELATION_DIVERGENCE", lint_codes(data))

    def test_non_causal_relation_imposes_no_role(self) -> None:
        for name in ("discloses", "supports", "background_of", "contrasts_with"):
            with self.subTest(relation=name):
                data = wrapper(relation=name, why_nodes=[], why_missing=True)
                self.assertNotIn("ROLE_RELATION_DIVERGENCE", lint_codes(data))

    def test_agreeing_record_is_clean(self) -> None:
        data = wrapper(why_nodes=["N3"], why_missing=False)
        codes = lint_codes(data)
        self.assertNotIn("ROLE_RELATION_DIVERGENCE", codes)
        self.assertNotIn("ROLE_RELATION_MISMATCH", codes)
        self.assertNotIn("ROLE_RELATION_UNRECORDED", codes)

    def test_span_containment_substitutes_for_the_field(self) -> None:
        """Legacy records have no Refers_To_Event; covering the trigger is enough."""
        data = wrapper(why_nodes=["N3"], refers_to=None, why_missing=False)
        self.assertNotIn("ROLE_RELATION_MISMATCH", lint_codes(data))

    def test_why_pointing_elsewhere_is_flagged(self) -> None:
        data = wrapper(why_nodes=["N3"], refers_to=None, why_missing=False)
        node = data["records"][0]["Nodes"][2]
        node.update({"Tag_Text": "该系统的危害",
                     "Tag_Start": TEXT.index("该系统的危害"),
                     "Tag_End": TEXT.index("该系统的危害") + 6})
        self.assertIn("ROLE_RELATION_MISMATCH", lint_codes(data))

    def test_role_claim_without_relation_is_flagged(self) -> None:
        data = wrapper(relation=None, why_nodes=["N3"], why_missing=False)
        self.assertIn("ROLE_RELATION_UNRECORDED", lint_codes(data))

    def test_refers_to_event_must_name_a_real_event(self) -> None:
        data = wrapper(why_nodes=["N3"], refers_to="E9", why_missing=False)
        self.assertTrue(any("Refers_To_Event references unknown event" in e
                            for e in structural_errors(data)))

    def test_an_event_is_never_its_own_cause(self) -> None:
        data = wrapper(why_nodes=["N3"], refers_to="E2", why_missing=False)
        self.assertTrue(any("refers to its own event" in e
                            for e in structural_errors(data)))

    def test_refers_to_event_span_must_cover_that_trigger(self) -> None:
        data = wrapper(why_nodes=["N3"], refers_to="E1", why_missing=False)
        node = data["records"][0]["Nodes"][2]
        node.update({"Tag_Text": "俄罗斯", "Tag_Start": 0, "Tag_End": 3})
        self.assertTrue(any("does not contain that event's trigger" in e
                            for e in structural_errors(data)))

    def test_agreeing_record_passes_structural_validation(self) -> None:
        self.assertEqual(structural_errors(wrapper(why_nodes=["N3"], why_missing=False)), [])


class RepairTests(unittest.TestCase):
    """The repair writes the second half of a claim the extractor already made."""

    def repair(self, data: dict) -> tuple[dict, object]:
        from collections import Counter
        stats: Counter = Counter()
        notes: list = []
        for record in data["records"]:
            repair_role_relation_divergence.repair_record(record, stats, notes)
        return data, stats

    def test_divergence_becomes_a_filled_slot(self) -> None:
        data, stats = self.repair(wrapper(why_nodes=[], why_missing=True))
        self.assertEqual(stats["repaired"], 1)
        event = data["records"][0]["Event_Clusters"][0]["Events"][1]
        why = event["Event_Hyperedge"]["Nodes"]["why"]
        self.assertEqual(len(why), 1)
        self.assertNotIn("why", event["Missing"])
        self.assertEqual(lint_codes(data) & {"ROLE_RELATION_DIVERGENCE"}, set())
        self.assertEqual(structural_errors(data), [])

    def test_repaired_node_points_at_the_source_event(self) -> None:
        data, _ = self.repair(wrapper(why_nodes=[], why_missing=True))
        node = next(n for n in data["records"][0]["Nodes"]
                    if n["Node_Id"] == data["records"][0]["Event_Clusters"][0]
                    ["Events"][1]["Event_Hyperedge"]["Nodes"]["why"][0])
        self.assertEqual(node["Refers_To_Event"], "E1")
        self.assertIn(CAUSE_TRIGGER, node["Tag_Text"])

    def test_the_carrying_sentence_joins_evidence(self) -> None:
        data, _ = self.repair(wrapper(why_nodes=[], why_missing=True))
        event = data["records"][0]["Event_Clusters"][0]["Events"][1]
        self.assertIn("S1", event["Evidence"])

    def test_running_twice_changes_nothing(self) -> None:
        once, _ = self.repair(wrapper(why_nodes=[], why_missing=True))
        snapshot = json.dumps(once, ensure_ascii=False, sort_keys=True)
        twice, stats = self.repair(once)
        self.assertEqual(stats["repaired"], 0)
        self.assertEqual(json.dumps(twice, ensure_ascii=False, sort_keys=True), snapshot)

    def test_non_causal_relations_are_left_alone(self) -> None:
        data, stats = self.repair(wrapper(relation="background_of",
                                          why_nodes=[], why_missing=True))
        self.assertEqual(stats["repaired"], 0)
        self.assertIn("why", data["records"][0]["Event_Clusters"][0]["Events"][1]["Missing"])

    def test_an_agreeing_record_is_not_touched(self) -> None:
        _, stats = self.repair(wrapper(why_nodes=["N3"], why_missing=False))
        self.assertEqual(stats["repaired"], 0)
        self.assertEqual(stats["already_consistent"], 1)

    def test_a_clause_is_preferred_over_the_whole_sentence(self) -> None:
        """A sentence chaining several propositions must not all become one WHY."""
        text = "今年春季，朝鲜拟对其运载火箭进行了试射，日本防务省命令自卫队做好拦截准备。"
        source = {
            "Event_Text": "朝鲜拟对其运载火箭进行试射",
            "Trigger": {"Tag_Text": "试射", "Tag_Start": text.index("试射"),
                        "Tag_End": text.index("试射") + 2},
        }
        picked = repair_role_relation_divergence.pick_span(
            text, source, (0, len(text)))
        self.assertIsNotNone(picked)
        span_text = picked[0]
        self.assertEqual(span_text, "朝鲜拟对其运载火箭进行了试射")
        self.assertNotIn("日本防务省", span_text)


class ProtocolTextTests(unittest.TestCase):
    """The rule has to survive in the prompts the model actually receives."""

    def read(self, name: str) -> str:
        return (SKILL_ROOT / "references" / name).read_text(encoding="utf-8")

    def test_compact_prompts_carry_the_consistency_rule(self) -> None:
        for name in ("extractor-protocol-compact.md",
                     "critic-protocol-compact.md"):
            with self.subTest(protocol=name):
                body = self.read(name)
                self.assertIn("causes", body)
                self.assertIn("motivates", body)
                self.assertIn("enables", body)
                self.assertIn("why", body)

    def test_full_protocols_document_refers_to_event(self) -> None:
        for name in ("extractor-protocol.md", "schema.md",
                     "relation-vocabulary.md", "semantic-role-reasoning.md"):
            with self.subTest(reference=name):
                self.assertIn("Refers_To_Event", self.read(name))


if __name__ == "__main__":
    unittest.main()
