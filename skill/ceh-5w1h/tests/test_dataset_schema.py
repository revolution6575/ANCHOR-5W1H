"""A published dataset is not this skill's output, and must not be validated
as if it were.

The skill's `Review` block records a critic-review workflow: `Mode` says
whether an independent Agent reviewed the record, and `finalize_ceh_output.py`
refuses to release anything whose `Mode` is not `independent_agent`. For the
skill's own output that block is true and load-bearing.

A released gold dataset went through no such workflow. Its records come from
upstream human annotation or from a rule projection -- no Agent reviewed
anything. Carrying `Mode: independent_agent` there is a false claim about the
data, and anyone who downloads it reads it as "every record was
machine-reviewed". So released corpora declare `ceh-dataset-v1` and drop the
block.

These tests pin both halves: the dataset schema is accepted without a review
block, and the skill's own schema still demands one.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import validate_ceh_cluster_output as V


def _example() -> dict:
    path = SKILL_ROOT / "examples" / "ceh-cluster-v3-output.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _errors(record: dict, dataset: bool) -> list[str]:
    errs: list[str] = []
    V.validate_record(record, 0, errs, dataset)
    return errs


class DatasetSchemaTests(unittest.TestCase):
    def test_both_schema_versions_are_known(self):
        self.assertIn(V.SCHEMA_VERSION, V.SCHEMA_VERSIONS)
        self.assertIn(V.DATASET_SCHEMA_VERSION, V.SCHEMA_VERSIONS)
        self.assertNotEqual(V.SCHEMA_VERSION, V.DATASET_SCHEMA_VERSION)

    def test_dataset_record_needs_no_review_block(self):
        record = copy.deepcopy(_example()["records"][0])
        record.pop("Review", None)
        self.assertEqual(_errors(record, dataset=True), [])

    def test_skill_output_still_requires_a_review_block(self):
        """The release gate depends on it. Dropping it must stay an error."""
        record = copy.deepcopy(_example()["records"][0])
        record.pop("Review", None)
        errs = _errors(record, dataset=False)
        self.assertTrue(any("Review" in e for e in errs), errs)

    def test_skill_output_still_rejects_an_unknown_review_mode(self):
        record = copy.deepcopy(_example()["records"][0])
        record["Review"]["Mode"] = "rule_projection"
        errs = _errors(record, dataset=False)
        self.assertTrue(any("Review.Mode" in e for e in errs), errs)

    def test_dataset_review_block_carries_provenance_not_workflow(self):
        record = copy.deepcopy(_example()["records"][0])
        record["Review"] = {"Provenance": "rule_projection", "Tier": "L2",
                            "Reviewer": "deie_to_ceh_v3"}
        self.assertEqual(_errors(record, dataset=True), [])

    def test_dataset_provenance_fields_must_still_be_strings(self):
        record = copy.deepcopy(_example()["records"][0])
        record["Review"] = {"Provenance": 2, "Tier": "L2"}
        errs = _errors(record, dataset=True)
        self.assertTrue(any("Provenance" in e for e in errs), errs)

    def test_structure_is_checked_identically_in_both_modes(self):
        """Relaxing the review block must not relax anything structural."""
        record = copy.deepcopy(_example()["records"][0])
        record.pop("Review", None)
        record["Nodes"][0]["Tag_Start"] = 999999        # broken offset
        self.assertTrue(_errors(record, dataset=True))
        self.assertTrue(_errors(record, dataset=False))


class ReleasePolicyTests(unittest.TestCase):
    """Role caps constrain what this skill emits. They are not a claim about
    whether 5W1H data is well formed -- upstream gold routinely annotates
    fifteen `who` spans on one event because the source corpus did. Under
    `ceh-dataset-v1` they must not make a faithful corpus INVALID, but the
    counts must stay visible.
    """

    def _over_cap(self) -> dict:
        """A record whose first event carries more `who` nodes than the cap."""
        record = copy.deepcopy(_example()["records"][0])
        text = record["Text"]
        event = record["Event_Clusters"][0]["Events"][0]
        who = event["Event_Hyperedge"]["Nodes"]["who"]
        start = max(int(n["Node_Id"][1:]) for n in record["Nodes"])
        for k in range(V.ROLE_CAPS["who"] + 1):
            nid = "N%d" % (start + 1 + k)
            record["Nodes"].append({
                "Node_Id": nid, "Node_Type": "who",
                "Tag_Text": text[k:k + 2], "Tag_Start": k, "Tag_End": k + 2,
                "Evidence_Status": "explicit"})
            who.append(nid)
        return record

    def test_cap_is_an_error_for_skill_output(self):
        errs: list[str] = []
        V.validate_record(self._over_cap(), 0, errs, False, None)
        self.assertTrue(any("exceeds" in e for e in errs), errs)

    def test_cap_is_only_a_warning_for_a_published_dataset(self):
        errs: list[str] = []
        warns: list[str] = []
        V.validate_record(self._over_cap(), 0, errs, True, warns)
        self.assertTrue(any("exceeds" in w for w in warns), warns)
        self.assertFalse([e for e in errs if "exceeds" in e], errs)

    def test_warnings_fall_back_to_errors_when_no_list_is_given(self):
        """Callers that pass no `warnings` list must not lose the finding."""
        errs: list[str] = []
        V.validate_record(self._over_cap(), 0, errs, True, None)
        self.assertTrue(any("exceeds" in e for e in errs), errs)

    def test_a_real_structural_break_is_still_an_error_in_dataset_mode(self):
        record = self._over_cap()
        record["Nodes"][0]["Tag_Start"] = 999999
        errs: list[str] = []
        warns: list[str] = []
        V.validate_record(record, 0, errs, True, warns)
        self.assertTrue(errs, "broken offsets must stay errors")


if __name__ == "__main__":
    unittest.main()
