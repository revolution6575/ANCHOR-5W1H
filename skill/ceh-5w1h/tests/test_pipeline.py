from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = SKILL_ROOT / "scripts"
REPO_ROOT = SKILL_ROOT.parent
sys.path.insert(0, str(SCRIPT_DIR))

import apply_critic_review
import build_critic_packet
import build_extractor_packet
import finalize_ceh_output
import map_dataset_annotations
import prepare_ceh_batch_jobs
import record_ceh_model_run
import route_ceh_runtime_failure
import validate_ceh_semantic_output


def candidate_wrapper() -> dict:
    text = "消防员扑灭大火。"
    return {
        "schema_version": "ceh-cluster-v3",
        "records": [
            {
                "Id": "R1",
                "Text": text,
                "Sentences": [
                    {
                        "Sentence_Id": "S1",
                        "Tag_Text": text,
                        "Tag_Start": 0,
                        "Tag_End": len(text),
                    }
                ],
                "Nodes": [
                    {
                        "Node_Id": "N1",
                        "Node_Type": "who",
                        "Tag_Text": "消防员",
                        "Tag_Start": 0,
                        "Tag_End": 3,
                        "Evidence_Status": "explicit",
                    },
                    {
                        "Node_Id": "N2",
                        "Node_Type": "what",
                        "Tag_Text": "扑灭大火",
                        "Tag_Start": 3,
                        "Tag_End": 7,
                        "Evidence_Status": "explicit",
                    },
                ],
                "Event_Clusters": [
                    {
                        "Cluster_Id": "EC1",
                        "Topic": "消防员扑灭大火",
                        "Central_Event": "E1",
                        "Events": [
                            {
                                "Event_Id": "E1",
                                "Event_Level": "central",
                                "Event_Text": "消防员扑灭大火",
                                "Trigger": {
                                    "Tag_Text": "扑灭",
                                    "Tag_Start": 3,
                                    "Tag_End": 5,
                                },
                                "Evidence": ["S1"],
                                "Missing": ["when", "where", "why", "how"],
                                "Event_Hyperedge": {
                                    "Hyperedge_Id": "HE1",
                                    "Event": "E1",
                                    "Nodes": {
                                        "who": ["N1"],
                                        "what": ["N2"],
                                        "when": [],
                                        "where": [],
                                        "why": [],
                                        "how": [],
                                    },
                                },
                            }
                        ],
                        "Relations": [],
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


def flat_who(span: str, label: str = "WHO") -> dict:
    return {
        "schema_version": "ceh-record-v2",
        "records": [
            {
                "Id": "R",
                "Text": span,
                "Root_Event": {"Event_Id": "E1", "Event_Text": span, "Trigger": {}},
                "Tags": [
                    {
                        "Tag_Text": span,
                        "Tag_Start": 0,
                        "Tag_End": len(span),
                        "5W1H_Label": label,
                        "Evidence_Status": "explicit",
                    }
                ],
                "Missing": [role for role in ("WHO", "WHAT", "WHEN", "WHERE", "WHY", "HOW") if role != label],
                "Event_Hyperedge": {
                    "event": "E1",
                    "who": [0] if label == "WHO" else [],
                    "what": [0] if label == "WHAT" else [],
                    "when": [],
                    "where": [],
                    "why": [],
                    "how": [],
                },
            }
        ],
    }


class AnnotationHintTests(unittest.TestCase):
    def test_exact_tags_and_headcount_demotion(self) -> None:
        text = "消防员救出50人。"
        value = {
            "Id": "R1",
            "Text": text,
            "Tags": [
                {"5W1H_Label": "WHO", "Tag_Text": "消防员", "Tag_Start": 0, "Tag_End": 3},
                {"5W1H_Label": "WHO", "Tag_Text": "50人", "Tag_Start": 5, "Tag_End": 8},
            ],
        }
        bundle = map_dataset_annotations.build_hint_bundle(value)
        self.assertEqual([item["Tag_Text"] for item in bundle["spans"]], ["消防员"])
        self.assertIn("WHO_HEADCOUNT_ONLY", [item["Reason"] for item in bundle["rejected"]])
        for headcount in ("fifty people", "數十人"):
            with self.subTest(headcount=headcount):
                mapped = map_dataset_annotations.build_hint_bundle(
                    {
                        "Id": "R-count",
                        "Text": f"{headcount} acted",
                        "Tags": [
                            {
                                "5W1H_Label": "WHO",
                                "Tag_Text": headcount,
                                "Tag_Start": 0,
                                "Tag_End": len(headcount),
                            }
                        ],
                    }
                )
                self.assertEqual(mapped["spans"], [])
                self.assertEqual(
                    mapped["rejected"][0]["Reason"], "WHO_HEADCOUNT_ONLY"
                )

    def test_text_only_unique_and_ambiguous(self) -> None:
        unique = map_dataset_annotations.build_hint_bundle(
            {"Id": "R", "Text": "消防员扑火", "Annotations": [{"role": "WHO", "text": "消防员"}]}
        )
        self.assertEqual(unique["spans"][0]["Mapping_Status"], "unique_text_resolved")
        ambiguous = map_dataset_annotations.build_hint_bundle(
            {"Id": "R", "Text": "学生帮助学生", "Annotations": [{"role": "WHO", "text": "学生"}]}
        )
        self.assertEqual(ambiguous["spans"], [])
        self.assertEqual(ambiguous["rejected"][0]["Reason"], "AMBIGUOUS_TEXT")

    def test_explicit_inclusive_end_converts_spans_and_triggers(self) -> None:
        value = {
            "Id": "R",
            "Text": "消防员扑火",
            "Source_Events": [
                {
                    "Event_Id": "SE1",
                    "Triggers": [{"Tag_Text": "扑火", "Tag_Start": 3, "Tag_End": 4}],
                    "Arguments": [
                        {
                            "Suggested_Role": "WHO",
                            "Tag_Text": "消防员",
                            "Tag_Start": 0,
                            "Tag_End": 2,
                        }
                    ],
                }
            ],
        }
        bundle = map_dataset_annotations.build_hint_bundle(
            value, offset_convention="inclusive-end"
        )
        self.assertEqual(bundle["spans"][0]["Tag_End"], 3)
        self.assertEqual(bundle["event_triggers"][0]["Tag_End"], 5)
        self.assertEqual(
            bundle["event_triggers"][0]["Mapping_Status"],
            "inclusive_end_converted",
        )

    def test_prebuilt_bundle_is_revalidated_before_compaction(self) -> None:
        record = {"Id": "R", "Text": "消防员救出50人。"}
        bundle = {
            "schema_version": "ceh-annotation-hints-v1",
            "record_id": "R",
            "text_sha256": map_dataset_annotations.sha256_text(record["Text"]),
            "spans": [
                {
                    "Role_Candidate": "who",
                    "Tag_Text": "消防员",
                    "Tag_Start": 999,
                    "Tag_End": 1002,
                },
                {
                    "Role_Candidate": "who",
                    "Tag_Text": "50人",
                    "Tag_Start": 5,
                    "Tag_End": 8,
                },
            ],
            "event_triggers": [],
            "relation_candidates": [],
            "conflicts": [],
            "rejected": [],
        }
        hints, audit, receipt = build_extractor_packet.normalize_hint_bundle(
            bundle, record, max_hints=20, max_hint_chars=2800
        )
        self.assertIsNone(hints)
        self.assertEqual(audit["rejected"], 2)
        self.assertEqual(len(receipt["spans"]), 2)

    def test_all_supported_embedded_label_fields_trigger_mapping(self) -> None:
        for field in ("existing_annotations", "Labels", "labels"):
            with self.subTest(field=field):
                self.assertTrue(
                    build_extractor_packet.has_embedded_annotations({field: []})
                )

    def test_explicit_role_map_handles_unknown_dataset_label(self) -> None:
        role_map = map_dataset_annotations.validate_role_map({"Victim": "WHO"})
        bundle = map_dataset_annotations.build_hint_bundle(
            {
                "Id": "R",
                "Text": "游客受伤",
                "Labels": [
                    {
                        "Label": "Victim",
                        "Tag_Text": "游客",
                        "Tag_Start": 0,
                        "Tag_End": 2,
                    }
                ],
            },
            role_map=role_map,
        )
        self.assertEqual(bundle["spans"][0]["Role_Candidate"], "who")


class WhoLintTests(unittest.TestCase):
    def codes(self, span: str, label: str = "WHO") -> set[str]:
        report = validate_ceh_semantic_output.validate(flat_who(span, label), "test", 100)
        return {issue["code"] for issue in report["issues"]}

    def test_count_only_is_error(self) -> None:
        for span in (
            "50人",
            "约50人",
            "50余人",
            "50万人",
            "1.5亿人",
            "1,200人",
            "1,234,567人",
            "数十人",
            "数名",
            "数位",
            "几十人",
            "十几人",
            "数百万人",
            "多人",
            "两名",
            "数十名人员",
            "50 people",
            "2 million people",
            "dozens of people",
            "several people",
            "many people",
            "one person",
            "two people",
            "fifty people",
            "one hundred people",
            "a dozen people",
            "scores of people",
            "兩人",
            "數十人",
            "幾十人",
            "五十餘人",
            "約五十人",
            "50餘人",
            "數名",
        ):
            with self.subTest(span=span):
                self.assertIn("WHO_COUNT_ONLY", self.codes(span))

    def test_quantified_participant_is_warning(self) -> None:
        for span in (
            "50名消防员",
            "三人委员会",
            "50 soldiers",
            "fifty firefighters",
            "50 casualties",
            "50 staff",
            "50 personnel",
        ):
            with self.subTest(span=span):
                self.assertIn("WHO_QUANTIFIED_PARTICIPANT", self.codes(span))

    def test_numeric_designators_are_not_headcounts(self) -> None:
        for span in (
            "消防员",
            "朝鲜士兵",
            "第3步兵旅",
            "美国第50步兵团",
            "G7国家",
            "八一飞行表演队",
            "360公司",
        ):
            with self.subTest(span=span):
                self.assertNotIn("WHO_COUNT_ONLY", self.codes(span))
                self.assertNotIn("WHO_QUANTIFIED_PARTICIPANT", self.codes(span))

    def test_headcount_in_what_does_not_trigger_who_rule(self) -> None:
        self.assertNotIn("WHO_COUNT_ONLY", self.codes("造成50人受伤", label="WHAT"))


class PacketAndLineageTests(unittest.TestCase):
    def run_receipts(
        self,
        extractor: dict,
        critic: dict,
        candidate: dict,
        review: dict,
    ) -> tuple[dict, dict]:
        extractor_run = record_ceh_model_run.build_receipt(
            "extractor",
            extractor,
            candidate,
            run_id="extract-run-1",
            context_id="extract-context-1",
            executor="test-executor",
        )
        critic_run = record_ceh_model_run.build_receipt(
            "critic",
            critic,
            review,
            run_id="critic-run-1",
            context_id="critic-context-1",
            executor="test-executor",
            parent_extractor_run_id="extract-run-1",
        )
        return extractor_run, critic_run

    def build_chain(self) -> tuple[dict, ...]:
        candidate = candidate_wrapper()
        record = {"Id": "R1", "Text": candidate["records"][0]["Text"]}
        extractor_protocol = (SKILL_ROOT / "references" / "extractor-protocol-compact.md").read_text(encoding="utf-8")
        extractor = build_extractor_packet.build_packet(record, extractor_protocol)
        critic_protocol = (SKILL_ROOT / "references" / "critic-protocol-compact.md").read_text(encoding="utf-8")
        critic = build_critic_packet.build_packet(
            record,
            candidate,
            critic_protocol,
            extractor_packet_id=extractor["packet_id"],
        )
        review = {
            "review_schema": "ceh-critic-delta-v2",
            "critic_packet_id": critic["packet_id"],
            "critic_payload_sha256": critic["critic_payload_sha256"],
            "record_id": "R1",
            "candidate_sha256": critic["candidate_sha256"],
            "status": "passed",
            "issues": [],
            "changes": [],
            "corrected_record": None,
        }
        extractor_run, critic_run = self.run_receipts(
            extractor, critic, candidate, review
        )
        reviewed = apply_critic_review.apply_review(candidate, review, critic)
        receipt = apply_critic_review.build_receipt(
            candidate,
            review,
            critic,
            reviewed,
            extractor_run,
            critic_run,
        )
        return (
            candidate,
            extractor,
            critic,
            review,
            reviewed,
            receipt,
            extractor_run,
            critic_run,
        )

    def test_compact_prompts_cut_v1_minimal_baseline(self) -> None:
        _, extractor, critic, _, _, _, _, _ = self.build_chain()
        combined = extractor["cost_metrics"]["model_input_chars"] + critic["cost_metrics"]["model_input_chars"]
        self.assertLess(combined, 7000)
        self.assertLess(combined, 12931 * 0.6)

    def test_preflight_is_candidate_bound_and_bounded(self) -> None:
        candidate = candidate_wrapper()
        record = {"Id": "R1", "Text": candidate["records"][0]["Text"]}
        report = {
            "validator": "ceh-cluster-risk-lint-v3",
            "input_sha256": build_critic_packet.sha256_json(candidate),
            "record_ids": ["R1"],
            "issues": [
                {
                    "severity": "warning",
                    "code": f"W{index}",
                    "record_id": "R1",
                    "message": "x" * 1000,
                }
                for index in range(100)
            ],
        }
        compact = build_critic_packet.compact_preflight(report, candidate, record)
        self.assertLessEqual(len(build_critic_packet.canonical_json(compact)), 2400)
        self.assertTrue(all(len(issue["message"]) <= 240 for issue in compact))
        report["input_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "not bound"):
            build_critic_packet.compact_preflight(report, candidate, record)

    def test_review_status_claims_must_match_material_changes(self) -> None:
        candidate, _, critic, review, _, _, _, _ = self.build_chain()
        passed_with_issue = json.loads(json.dumps(review))
        passed_with_issue["issues"] = [{"Code": "X", "Message": "material"}]
        with self.assertRaisesRegex(ValueError, "empty issues"):
            apply_critic_review.apply_review(candidate, passed_with_issue, critic)
        revised_no_change = json.loads(json.dumps(review))
        revised_no_change.update(
            {
                "status": "revised",
                "issues": [{"Code": "X", "Message": "claimed"}],
                "changes": ["claimed"],
                "corrected_record": candidate["records"][0],
            }
        )
        with self.assertRaisesRegex(ValueError, "materially change"):
            apply_critic_review.apply_review(candidate, revised_no_change, critic)

    def test_output_paths_may_not_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "same.json"
            with self.assertRaisesRegex(ValueError, "aliases"):
                apply_critic_review.ensure_distinct_paths(
                    {"--output": path, "--receipt": path}
                )
            with self.assertRaisesRegex(ValueError, "aliases"):
                finalize_ceh_output.ensure_distinct_paths(
                    {"--output": path, "--review-queue": path}
                )

    def test_packet_builder_and_validator_do_not_overwrite_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record_path = root / "record.json"
            original_record = json.dumps(
                {"Id": "R1", "Text": "消防员扑火。"}, ensure_ascii=False
            )
            record_path.write_text(original_record, encoding="utf-8")
            built = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "build_extractor_packet.py"),
                    "--record-json",
                    str(record_path),
                    "--output",
                    str(record_path),
                ],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(built.returncode, 2)
            self.assertEqual(record_path.read_text(encoding="utf-8"), original_record)

            candidate_path = root / "candidate.json"
            original_candidate = json.dumps(candidate_wrapper(), ensure_ascii=False)
            candidate_path.write_text(original_candidate, encoding="utf-8")
            linted = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "validate_ceh_cluster_semantic_output.py"),
                    str(candidate_path),
                    "--report",
                    str(candidate_path),
                ],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(linted.returncode, 2)
            self.assertEqual(
                candidate_path.read_text(encoding="utf-8"), original_candidate
            )

    def test_risk_summary_error_rejects_even_without_retained_issue(self) -> None:
        _, _, _, _, reviewed, _, _, _ = self.build_chain()
        report = {
            "validator": "ceh-cluster-risk-lint-v3",
            "input_sha256": finalize_ceh_output.sha256_json(reviewed),
            "record_ids": ["R1"],
            "status": "lint_clear",
            "summary": {"errors": 1, "warnings": 0, "issues_truncated": True},
            "issues": [],
        }
        reasons = finalize_ceh_output.risk_gate_reasons(
            report, 0, reviewed, strict_warnings=False
        )
        self.assertIn("RISK_ERROR_COUNT:1", reasons)

    def test_unreadable_risk_report_routes_record_to_review(self) -> None:
        (
            _,
            extractor,
            critic,
            review,
            reviewed,
            receipt,
            extractor_run,
            critic_run,
        ) = self.build_chain()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {
                "reviewed.json": reviewed,
                "extractor.json": extractor,
                "critic.json": critic,
                "review.json": review,
                "receipt.json": receipt,
                "extractor-run.json": extractor_run,
                "critic-run.json": critic_run,
            }
            for name, value in values.items():
                (root / name).write_text(
                    json.dumps(value, ensure_ascii=False), encoding="utf-8"
                )
            broken_validator = root / "broken-risk-validator.py"
            broken_validator.write_text(
                "import sys\nsys.exit(2)\n", encoding="utf-8"
            )
            original_validator = finalize_ceh_output.RISK_VALIDATOR
            original_argv = sys.argv
            finalize_ceh_output.RISK_VALIDATOR = broken_validator
            sys.argv = [
                "finalize_ceh_output.py",
                str(root / "reviewed.json"),
                "--extractor-packet",
                str(root / "extractor.json"),
                "--critic-packet",
                str(root / "critic.json"),
                "--critic-review",
                str(root / "review.json"),
                "--critic-receipt",
                str(root / "receipt.json"),
                "--extractor-run-receipt",
                str(root / "extractor-run.json"),
                "--critic-run-receipt",
                str(root / "critic-run.json"),
                "--output",
                str(root / "final.json"),
                "--review-queue",
                str(root / "queue.json"),
                "--report",
                str(root / "gate.json"),
            ]
            try:
                returncode = finalize_ceh_output.main()
            finally:
                finalize_ceh_output.RISK_VALIDATOR = original_validator
                sys.argv = original_argv
            self.assertEqual(returncode, 1)
            final = json.loads((root / "final.json").read_text(encoding="utf-8"))
            queue = json.loads((root / "queue.json").read_text(encoding="utf-8"))
            gate = json.loads((root / "gate.json").read_text(encoding="utf-8"))
            self.assertEqual(final["records"], [])
            self.assertEqual(len(queue["records"]), 1)
            self.assertIn(
                "RISK_REPORT_UNREADABLE", gate["decisions"][0]["Reasons"]
            )

    def test_noop_delta_and_receipt_close_lineage(self) -> None:
        (
            _,
            extractor,
            critic,
            review,
            reviewed,
            receipt,
            extractor_run,
            critic_run,
        ) = self.build_chain()
        reasons = finalize_ceh_output.trace_reasons(
            reviewed,
            extractor,
            critic,
            review,
            receipt,
            extractor_run,
            critic_run,
        )
        self.assertEqual(reasons, [])
        tampered = json.loads(json.dumps(reviewed, ensure_ascii=False))
        tampered["records"][0]["Event_Clusters"][0]["Topic"] = "tampered"
        reasons = finalize_ceh_output.trace_reasons(
            tampered,
            extractor,
            critic,
            review,
            receipt,
            extractor_run,
            critic_run,
        )
        self.assertIn("TRACE_REVIEWED_OUTPUT_MISMATCH", reasons)
        self.assertIn("TRACE_CRITIC_RECEIPT_OUTPUT", reasons)

    def test_annotation_context_is_inherited_and_hash_gated(self) -> None:
        candidate = candidate_wrapper()
        record = {"Id": "R1", "Text": candidate["records"][0]["Text"]}
        bundle = map_dataset_annotations.build_hint_bundle(
            {
                **record,
                "Tags": [
                    {
                        "5W1H_Label": "WHO",
                        "Tag_Text": "消防员",
                        "Tag_Start": 0,
                        "Tag_End": 3,
                    }
                ],
            }
        )
        hints, audit, mapping_receipt = build_extractor_packet.normalize_hint_bundle(
            bundle, record, max_hints=20, max_hint_chars=2800
        )
        extractor_protocol = (
            SKILL_ROOT / "references" / "extractor-protocol-compact.md"
        ).read_text(encoding="utf-8")
        extractor = build_extractor_packet.build_packet(
            record,
            extractor_protocol,
            annotation_hints=hints,
            annotation_audit=audit,
            annotation_mapping_receipt=mapping_receipt,
        )
        (
            inherited,
            inherited_hash,
            extractor_id,
            inherited_receipt,
            inherited_receipt_hash,
            inherited_audit,
            inherited_audit_hash,
        ) = (
            build_critic_packet.validate_extractor_packet(extractor, record)
        )
        critic_protocol = (
            SKILL_ROOT / "references" / "critic-protocol-compact.md"
        ).read_text(encoding="utf-8")
        critic = build_critic_packet.build_packet(
            record,
            candidate,
            critic_protocol,
            extractor_packet_id=extractor_id,
            annotation_hints=inherited,
            annotation_hints_sha256=inherited_hash,
            annotation_mapping_receipt=inherited_receipt,
            annotation_mapping_receipt_sha256=inherited_receipt_hash,
            annotation_audit=inherited_audit,
            annotation_audit_sha256=inherited_audit_hash,
        )
        review = {
            "review_schema": "ceh-critic-delta-v2",
            "critic_packet_id": critic["packet_id"],
            "critic_payload_sha256": critic["critic_payload_sha256"],
            "record_id": "R1",
            "candidate_sha256": critic["candidate_sha256"],
            "status": "passed",
            "issues": [],
            "changes": [],
            "corrected_record": None,
        }
        extractor_run, critic_run = self.run_receipts(
            extractor, critic, candidate, review
        )
        reviewed = apply_critic_review.apply_review(candidate, review, critic)
        receipt = apply_critic_review.build_receipt(
            candidate,
            review,
            critic,
            reviewed,
            extractor_run,
            critic_run,
        )
        self.assertEqual(
            finalize_ceh_output.trace_reasons(
                reviewed,
                extractor,
                critic,
                review,
                receipt,
                extractor_run,
                critic_run,
            ),
            [],
        )
        tampered = json.loads(json.dumps(critic, ensure_ascii=False))
        tampered["annotation_hints"]["spans"][0][2] = "游客"
        reasons = finalize_ceh_output.trace_reasons(
            reviewed,
            extractor,
            tampered,
            review,
            receipt,
            extractor_run,
            critic_run,
        )
        self.assertIn("TRACE_CRITIC_ANNOTATION_CONTEXT", reasons)

    def test_finalizer_cli_accepts_closed_lineage(self) -> None:
        (
            candidate,
            extractor,
            critic,
            review,
            reviewed,
            receipt,
            extractor_run,
            critic_run,
        ) = self.build_chain()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {
                "candidate.json": candidate,
                "extractor.json": extractor,
                "critic.json": critic,
                "review.json": review,
                "extractor-run.json": extractor_run,
                "critic-run.json": critic_run,
            }
            for name, value in values.items():
                (root / name).write_text(
                    json.dumps(value, ensure_ascii=False), encoding="utf-8"
                )
            apply_command = [
                sys.executable,
                str(SCRIPT_DIR / "apply_critic_review.py"),
                "--candidate",
                str(root / "candidate.json"),
                "--extractor-packet",
                str(root / "extractor.json"),
                "--critic-packet",
                str(root / "critic.json"),
                "--critic-review",
                str(root / "review.json"),
                "--extractor-run-receipt",
                str(root / "extractor-run.json"),
                "--critic-run-receipt",
                str(root / "critic-run.json"),
                "--output",
                str(root / "reviewed.json"),
                "--receipt",
                str(root / "receipt.json"),
            ]
            applied = subprocess.run(
                apply_command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(applied.returncode, 0, applied.stderr + applied.stdout)
            self.assertEqual(
                json.loads((root / "reviewed.json").read_text(encoding="utf-8")),
                reviewed,
            )
            self.assertEqual(
                json.loads((root / "receipt.json").read_text(encoding="utf-8")),
                receipt,
            )
            command = [
                sys.executable,
                str(SCRIPT_DIR / "finalize_ceh_output.py"),
                str(root / "reviewed.json"),
                "--extractor-packet",
                str(root / "extractor.json"),
                "--critic-packet",
                str(root / "critic.json"),
                "--critic-review",
                str(root / "review.json"),
                "--critic-receipt",
                str(root / "receipt.json"),
                "--extractor-run-receipt",
                str(root / "extractor-run.json"),
                "--critic-run-receipt",
                str(root / "critic-run.json"),
                "--output",
                str(root / "final.json"),
                "--review-queue",
                str(root / "queue.json"),
                "--report",
                str(root / "gate.json"),
            ]
            completed = subprocess.run(
                command, check=False, capture_output=True, text=True, encoding="utf-8"
            )
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            gate = json.loads((root / "gate.json").read_text(encoding="utf-8"))
            self.assertTrue(gate["portable_trace"]["passed"])
            self.assertEqual(gate["summary"]["accepted"], 1)


class RuntimeRecoveryTests(unittest.TestCase):
    def receipt(
        self,
        root: Path,
        record: dict,
        outcome: str,
        *,
        stage: str = "extractor",
        attempt: int = 1,
        attempt_id: str = "A1",
        split_depth: int = 0,
    ) -> dict:
        if stage == "extractor":
            protocol = (
                SKILL_ROOT / "references" / "extractor-protocol-compact.md"
            ).read_text(encoding="utf-8")
            packet = build_extractor_packet.build_packet(record, protocol)
        else:
            protocol = (
                SKILL_ROOT / "references" / "critic-protocol-compact.md"
            ).read_text(encoding="utf-8")
            candidate = {
                "schema_version": "ceh-cluster-v3",
                "records": [{"Id": record["Id"], "Text": record["Text"]}],
            }
            packet = build_critic_packet.build_packet(
                record,
                candidate,
                protocol,
                extractor_packet_id="extractor-parent",
            )
        packet_path = root / f"{stage}-source-packet.json"
        packet_bytes = json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8")
        packet_path.write_bytes(packet_bytes)
        return {
            "receipt_version": "ceh-runtime-attempt-v1",
            "attempt_id": attempt_id,
            "record_id": record["Id"],
            "record_sha256": route_ceh_runtime_failure.sha256_json(record),
            "stage": stage,
            "outcome": outcome,
            "attempt_number": attempt,
            "packet_id": packet["packet_id"],
            "packet_path": str(packet_path),
            "packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
            "model_input_sha256": packet["model_input_sha256"],
            "same_packet_retry_count": 0,
            "repair_count": 0,
            "split_depth": split_depth,
            **(
                {
                    "parent_attempt_id": "PARENT-A1",
                    "parent_record_sha256": route_ceh_runtime_failure.sha256_json(record),
                }
                if split_depth == 1
                else {}
            ),
        }

    def test_policy_default_quarantines_without_text_in_manifest(self) -> None:
        record = {"Id": "../R1", "Text": "第一句。第二句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = route_ceh_runtime_failure.normalize_receipt(
                self.receipt(
                    root, record, "policy_refusal", attempt_id="../A1"
                ),
                record,
            )
            result = route_ceh_runtime_failure.route_failure(record, receipt, root)
            self.assertEqual(result["disposition"], "quarantined")
            raw_path = Path(result["path"]).resolve()
            self.assertTrue(raw_path.is_relative_to(root.resolve()))
            manifest = next((root / "unextracted" / "policy_refusal").glob("manifest.jsonl"))
            self.assertNotIn(record["Text"], manifest.read_text(encoding="utf-8"))

    def test_one_level_exact_policy_scope_retry(self) -> None:
        record = {"Id": "R1", "Text": "第一句。第二句！emoji🙂第三句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = self.receipt(root, record, "content_filter")
            value["blocked_span"] = {
                "start": 4,
                "end": 8,
                "provider_message": "must not persist",
            }
            receipt = route_ceh_runtime_failure.normalize_receipt(value, record)
            self.assertEqual(receipt["blocked_span"], {"start": 4, "end": 8})
            result = route_ceh_runtime_failure.route_failure(
                record,
                receipt,
                root,
                allow_policy_scope_retry=True,
                max_segment_chars=32,
            )
            payload = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
            self.assertTrue(payload["No_Recursive_Split"])
            self.assertEqual(payload["Release_Status"], "partial_not_final")
            self.assertTrue(payload["Blocked_Units"])
            self.assertTrue(payload["Units"])
            self.assertTrue(
                all(unit["Retry_Allowed"] is False for unit in payload["Blocked_Units"])
            )
            self.assertTrue(
                all(unit["Retry_Allowed"] is True for unit in payload["Units"])
            )
            self.assertTrue(all("Text" not in unit for unit in payload["Blocked_Units"]))
            for unit in payload["Units"]:
                self.assertEqual(
                    unit["Text"], record["Text"][unit["Tag_Start"] : unit["Tag_End"]]
                )
            self.assertTrue(Path(result["quarantined_parent"]).exists())

    def test_policy_scope_flag_without_blocked_span_still_quarantines(self) -> None:
        record = {"Id": "R1", "Text": "第一句。第二句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = route_ceh_runtime_failure.normalize_receipt(
                self.receipt(root, record, "policy_refusal"), record
            )
            result = route_ceh_runtime_failure.route_failure(
                record,
                receipt,
                root,
                allow_policy_scope_retry=True,
            )
            self.assertEqual(result["disposition"], "quarantined")

    def test_policy_split_with_no_eligible_unit_quarantines(self) -> None:
        record = {"Id": "R1", "Text": "仅一句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = self.receipt(root, record, "policy_refusal")
            value["blocked_span"] = {"start": 0, "end": len(record["Text"])}
            receipt = route_ceh_runtime_failure.normalize_receipt(value, record)
            result = route_ceh_runtime_failure.route_failure(
                record,
                receipt,
                root,
                allow_policy_scope_retry=True,
            )
            self.assertEqual(result["disposition"], "quarantined")
            self.assertFalse((root / "retry_queue").exists())

    def test_packet_model_input_is_recomputed_before_retry(self) -> None:
        record = {"Id": "R1", "Text": "第一句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = self.receipt(root, record, "timeout")
            packet_path = Path(value["packet_path"])
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
            packet["model_input"] += "tampered"
            packet_bytes = json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8")
            packet_path.write_bytes(packet_bytes)
            value["packet_sha256"] = hashlib.sha256(packet_bytes).hexdigest()
            receipt = route_ceh_runtime_failure.normalize_receipt(value, record)
            with self.assertRaisesRegex(ValueError, "model_input hash"):
                route_ceh_runtime_failure.route_failure(record, receipt, root)

    def test_exhausted_policy_child_is_not_split_again(self) -> None:
        record = {"Id": "R1", "Text": "第一句。第二句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = self.receipt(
                root,
                record,
                "policy_refusal",
                attempt=1,
                split_depth=1,
            )
            value["blocked_span"] = {"start": 0, "end": 4}
            receipt = route_ceh_runtime_failure.normalize_receipt(value, record)
            result = route_ceh_runtime_failure.route_failure(
                record,
                receipt,
                root,
                allow_policy_scope_retry=True,
                max_same_packet_retries=1,
            )
            self.assertEqual(result["disposition"], "quarantined")

    def test_critic_policy_failure_never_falls_back_to_extraction_units(self) -> None:
        record = {"Id": "R1", "Text": "第一句。第二句。"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = self.receipt(
                root, record, "policy_refusal", stage="critic"
            )
            receipt = route_ceh_runtime_failure.normalize_receipt(value, record)
            result = route_ceh_runtime_failure.route_failure(
                record,
                receipt,
                root,
                allow_policy_scope_retry=True,
            )
            self.assertEqual(result["disposition"], "quarantined")
            manifest = json.loads(
                (root / "unextracted" / "policy_refusal" / "manifest.jsonl")
                .read_text(encoding="utf-8")
                .strip()
            )
            self.assertEqual(manifest["partial_candidate_status"], "preserved")
            self.assertTrue(
                (root / manifest["partial_candidate_relative_path"]).exists()
            )


class BatchPreservationTests(unittest.TestCase):
    def test_line_content_preserves_outer_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "records.txt"
            path.write_text("  保留空格  \n\n", encoding="utf-8")
            records = list(prepare_ceh_batch_jobs.iter_records(path))
            self.assertEqual(records[0]["Text"], "  保留空格  ")

    def test_nonempty_output_dir_is_rejected_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "records.txt"
            source.write_text("一条记录\n", encoding="utf-8")
            output = root / "jobs"
            output.mkdir()
            stale = output / "stale.jsonl"
            stale.write_text("do-not-overwrite", encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "prepare_ceh_batch_jobs.py"),
                    str(source),
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(completed.returncode, 2)
            self.assertEqual(stale.read_text(encoding="utf-8"), "do-not-overwrite")


if __name__ == "__main__":
    unittest.main()
