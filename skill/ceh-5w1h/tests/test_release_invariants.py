"""Invariants a public release has to hold.

These exist because the repository has already broken them:

* The rulebook was stored twice, in a stable skill and a beta one. A WHO rule
  landed in one copy and a WHY rule was dropped from the other when the compact
  protocol was written. The two copies are now one skill, and these tests keep
  SKILL.md pointing only at files that exist.
* The bundled examples are what readers and models copy. An example that does
  not show the construct the skill is built around teaches the wrong shape.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL_ROOT.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import validate_ceh_cluster_output
import validate_ceh_cluster_semantic_output
import validate_ceh_semantic_output

SKILL_MD = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")


class SkillManifestTests(unittest.TestCase):
    """Everything SKILL.md points at has to be there."""

    def cited(self, kind: str, suffix: str) -> set[str]:
        return set(re.findall(r"%s/([A-Za-z0-9_-]+\%s)" % (kind, suffix), SKILL_MD))

    def test_every_cited_reference_exists(self) -> None:
        names = self.cited("references", ".md")
        self.assertGreater(len(names), 8, "SKILL.md should cite the reference library")
        for name in sorted(names):
            with self.subTest(reference=name):
                self.assertTrue((SKILL_ROOT / "references" / name).exists(),
                                "SKILL.md cites references/%s, which does not exist" % name)

    def test_every_cited_script_exists(self) -> None:
        names = self.cited("scripts", ".py")
        self.assertGreater(len(names), 5, "SKILL.md should cite the pipeline scripts")
        for name in sorted(names):
            with self.subTest(script=name):
                self.assertTrue((SKILL_ROOT / "scripts" / name).exists(),
                                "SKILL.md cites scripts/%s, which does not exist" % name)

    def test_no_stale_portable_prefix_remains(self) -> None:
        """The skill absorbed the portable branch; its filenames should not say so."""
        stale = sorted(p.name for p in (SKILL_ROOT / "references").glob("portable-*"))
        self.assertEqual(stale, [])
        self.assertNotIn("portable-", SKILL_MD)

    def test_the_repair_tool_ships(self) -> None:
        self.assertTrue((SKILL_ROOT / "scripts" / "repair_role_relation_divergence.py").exists())


def _examples_dir():
    """Examples ship inside the skill so it stays self-contained once installed
    into a skills directory, where the repository root is no longer above it."""
    for candidate in (SKILL_ROOT / "examples", REPO_ROOT / "examples"):
        if candidate.is_dir():
            return candidate
    return None


class BundledExampleTests(unittest.TestCase):
    EXAMPLES = _examples_dir()
    CLUSTER_EXAMPLES = ("ceh-cluster-v3-output.json",
                        "ceh-cluster-v3-event-valued-why.json")

    def setUp(self) -> None:
        if self.EXAMPLES is None:
            self.skipTest("no examples directory in this checkout")

    def load(self, name: str) -> dict:
        return json.loads((self.EXAMPLES / name).read_text(encoding="utf-8"))

    def test_cluster_examples_pass_structural_validation(self) -> None:
        for name in self.CLUSTER_EXAMPLES:
            with self.subTest(example=name):
                data = self.load(name)
                errors: list[str] = []
                for index, record in enumerate(data["records"]):
                    validate_ceh_cluster_output.validate_record(record, index, errors)
                self.assertEqual(errors, [])

    def test_cluster_examples_lint_without_errors(self) -> None:
        for name in self.CLUSTER_EXAMPLES:
            with self.subTest(example=name):
                _, counts = validate_ceh_cluster_semantic_output.cluster_risks(
                    self.load(name), 100)
                offenders = [k for k in counts if k.startswith("error:")]
                self.assertEqual(offenders, [])

    def test_an_example_shows_an_event_valued_why(self) -> None:
        """The construct the paper is built on has to appear in the examples."""
        found = []
        for path in self.EXAMPLES.glob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            for record in data.get("records", []) or []:
                if not isinstance(record, dict):
                    continue
                for node in record.get("Nodes", []) or []:
                    if isinstance(node, dict) and node.get("Refers_To_Event"):
                        found.append((path.name, node["Node_Id"]))
        self.assertTrue(found, "no bundled example demonstrates Refers_To_Event")


class WhatTriggerTests(unittest.TestCase):
    """WHAT should carry the predicate the event was frozen on."""

    def record(self, what: str, trigger: str) -> dict:
        text = "某官员表示，该部门将在明年部署新型雷达。"
        def at(sub: str) -> tuple[int, int]:
            i = text.index(sub)
            return i, i + len(sub)
        w0, w1 = at(what)
        t0, t1 = at(trigger)
        return {
            "schema_version": "ceh-record-v2",
            "records": [{
                "Id": "R1",
                "Text": text,
                "Root_Event": {
                    "Event_Id": "E1",
                    "Event_Text": what,
                    "Trigger": {"Tag_Text": trigger, "Tag_Start": t0, "Tag_End": t1},
                },
                "Tags": [{"Tag_Text": what, "Tag_Start": w0, "Tag_End": w1,
                          "5W1H_Label": "WHAT", "Evidence_Status": "explicit"}],
                "Missing": ["WHO", "WHEN", "WHERE", "WHY", "HOW"],
                "Event_Hyperedge": {"event": "E1", "who": [], "what": [0],
                                    "when": [], "where": [], "why": [], "how": []},
            }],
        }

    def codes(self, data: dict) -> set[str]:
        report = validate_ceh_semantic_output.validate(data, "test", 100)
        return {issue["code"] for issue in report["issues"]}

    def test_attribution_shell_trigger_is_flagged(self) -> None:
        codes = self.codes(self.record("该部门将在明年部署新型雷达", "表示"))
        self.assertIn("WHAT_TRIGGER_DETACHED", codes)

    def test_what_containing_its_trigger_is_clean(self) -> None:
        codes = self.codes(self.record("该部门将在明年部署新型雷达", "部署"))
        self.assertNotIn("WHAT_TRIGGER_DETACHED", codes)

    def test_no_verb_whitelist_decides_this(self) -> None:
        """A predicate outside any curated verb list must still pass.

        The skill's own rule is that cue words never assign a role, so the
        check has to be positional, not lexical.
        """
        text = "研究团队反复推敲了该方案的可行性。"
        what = "反复推敲了该方案的可行性"
        i = text.index(what)
        j = text.index("推敲")
        data = {
            "schema_version": "ceh-record-v2",
            "records": [{
                "Id": "R1", "Text": text,
                "Root_Event": {"Event_Id": "E1", "Event_Text": what,
                               "Trigger": {"Tag_Text": "推敲", "Tag_Start": j,
                                           "Tag_End": j + 2}},
                "Tags": [{"Tag_Text": what, "Tag_Start": i, "Tag_End": i + len(what),
                          "5W1H_Label": "WHAT", "Evidence_Status": "explicit"}],
                "Missing": ["WHO", "WHEN", "WHERE", "WHY", "HOW"],
                "Event_Hyperedge": {"event": "E1", "who": [], "what": [0],
                                    "when": [], "where": [], "why": [], "how": []},
            }],
        }
        self.assertNotIn("WHAT_TRIGGER_DETACHED", self.codes(data))


if __name__ == "__main__":
    unittest.main()
