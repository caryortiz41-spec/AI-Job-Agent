"""Isolated pipeline wiring tests; no model or network dependencies are loaded."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


class PipelineVerificationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.extracted = [{"id": "R1"}, {"id": "R2"}]
        self.retrieved = [{"id": "R1", "passage": "one"},
                          {"id": "R2", "passage": "two"}]
        self.reviewed = [{"id": "R1", "classification": "direct"},
                         {"id": "R2", "classification": "transferable"}]
        self.job = "x" * 18000 + "EXCLUDED SOURCE TEXT"
        self.profile = "Full career profile " * 2000
        self.extract = Mock(return_value=self.extracted)
        self.retrieve = Mock(return_value=self.retrieved)
        self.review = Mock(side_effect=self.reviewed)
        self.checkpoint_result = {"approved": False, "provisional_score": 50}
        self.checkpoint = Mock(return_value=self.checkpoint_result)
        self.assessment = {"approved": False, "status": "BLOCKED"}
        self.verify = Mock(return_value=self.assessment)
        self.calls = Mock()
        for name in ("extract", "retrieve", "review", "checkpoint", "verify"):
            self.calls.attach_mock(getattr(self, name), name)

        def module(name, **attributes):
            result = ModuleType(name)
            result.__dict__.update(attributes)
            return result

        modules = {
            "requests": module("requests", post=Mock(
                side_effect=AssertionError("Network calls forbidden"))),
            "app.ai_matcher": module("app.ai_matcher", OLLAMA_URL="unused", MODEL="unused"),
            "app.requirement_extractor": module("app.requirement_extractor", extract_job_requirements=self.extract),
            "app.requirement_review": module("app.requirement_review", review_job_requirements=Mock()),
            "app.multi_passage_retrieval": module("app.multi_passage_retrieval", retrieve_multiple_passages=self.retrieve),
            "app.multi_evidence_review": module("app.multi_evidence_review", review_multiple_passages=self.review),
            "app.scoring_checkpoint": module("app.scoring_checkpoint", evaluate_scoring_checkpoint=self.checkpoint),
            "app.verification_assessment": module("app.verification_assessment", assess_verification=self.verify),
        }
        module_patch = patch.dict(sys.modules, modules)
        module_patch.start()
        self.addCleanup(module_patch.stop)
        path = Path(__file__).resolve().parents[1] / "app" / "match_pipeline.py"
        spec = importlib.util.spec_from_file_location("isolated_match_pipeline", path)
        self.pipeline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.pipeline)

    def run_pipeline(self):
        return self.pipeline.evaluate_provisional_match(self.job, self.profile)

    def test_invocation_source_slice_order_and_safe_statuses(self):
        for status in ("BLOCKED", "MANUAL_REVIEW_REQUIRED"):
            with self.subTest(status=status):
                self.assessment["status"] = status
                self.review.side_effect = self.reviewed
                self.calls.reset_mock()
                result = self.run_pipeline()
                self.extract.assert_called_once_with(self.job)
                self.retrieve.assert_called_once_with(self.extracted, self.profile)
                self.assertEqual(self.review.call_count, 2)
                for actual, requirement in zip(self.review.call_args_list, self.retrieved):
                    self.assertEqual(actual.args, (requirement, self.profile))
                self.checkpoint.assert_called_once_with(self.reviewed, self.job[:18000], self.profile)
                self.verify.assert_called_once_with(self.reviewed, self.job[:18000], self.profile)
                self.assertEqual([call[0] for call in self.calls.mock_calls],
                                 ["extract", "retrieve", "review", "review", "checkpoint", "verify"])
                self.assertIs(result["verification_assessment"], self.assessment)
                self.assertIs(result["verification_assessment"]["approved"], False)
                self.assertEqual(result["verification_assessment"]["status"], status)
                self.assertIs(result["provisional_only"], True)
                self.assertIs(result["checkpoint"], self.checkpoint_result)
                self.assertEqual(result["requirements"], self.reviewed)

    def test_unsafe_or_malformed_assessment_fails_closed(self):
        cases = [None, [], {}, {"approved": False},
                 {"approved": False, "status": "APPROVED"}]
        cases += [{"approved": value, "status": "BLOCKED"}
                  for value in (True, 0, None, "False")]
        for assessment in cases:
            with self.subTest(assessment=assessment):
                self.review.side_effect = self.reviewed
                self.verify.return_value = assessment
                with self.assertRaisesRegex(RuntimeError, "unsafe verification"):
                    self.run_pipeline()

    def test_unsafe_checkpoint_stops_before_verification(self):
        for approved in (True, 0, None, "False"):
            with self.subTest(approved=approved):
                self.review.side_effect = self.reviewed
                self.checkpoint.return_value = {"approved": approved}
                with self.assertRaisesRegex(RuntimeError, "provisional workflow"):
                    self.run_pipeline()
                self.verify.assert_not_called()

    def test_dependency_exceptions_fail_closed(self):
        for dependency in (self.extract, self.retrieve, self.review,
                           self.checkpoint, self.verify):
            with self.subTest(dependency=dependency):
                self.review.side_effect = self.reviewed
                prior = dependency.side_effect
                dependency.side_effect = RuntimeError("dependency failed")
                try:
                    with self.assertRaisesRegex(RuntimeError, "dependency failed"):
                        self.run_pipeline()
                finally:
                    dependency.side_effect = prior


if __name__ == "__main__":
    unittest.main()
