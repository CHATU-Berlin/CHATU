from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_routing import archive_cases, check_gateway, load_examples, ranked_result, sample_cases


class RoutingCheckTests(unittest.TestCase):
    def test_reports_top_intent_and_expected_rank_and_confidences(self):
        prediction = {
            "intent": {"name": "sekretariat", "confidence": 0.7},
            "intent_ranking": [{"name": "sekretariat", "confidence": 0.7}, {"name": "help", "confidence": 0.3}],
        }
        result = ranked_result({"expected": "help"}, prediction)
        self.assertFalse(result["passed"])
        self.assertEqual(result["actual"], "sekretariat")
        self.assertEqual(result["actual_confidence"], 0.7)
        self.assertEqual(result["expected_confidence"], 0.3)
        self.assertEqual(result["expected_rank"], 2)
        self.assertEqual(result["ranking"], ["sekretariat", "help"])
        missing = ranked_result({"expected": "mentor"}, prediction)
        self.assertFalse(missing["passed"])
        self.assertIsNone(missing["expected_rank"])
        self.assertIsNone(missing["expected_confidence"])
        self.assertTrue(ranked_result({"expected": "sekretariat"}, {"intent": prediction["intent"]})["passed"])

    def test_examples_are_plain_text_and_support_both_rasa_yaml_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            (data / "examples.yml").write_text(
                'version: "3.1"\nnlu:\n'
                "- intent: help\n  examples: |\n    - Help with [ISIS](service)\n    - /help\n"
                '- intent: lookup\n  examples:\n    - text: \'Find [MOSES]{"entity":"service"}\'\n',
                encoding="utf-8",
            )
            self.assertEqual(load_examples(data), {"help": {"Help with ISIS"}, "lookup": {"Find MOSES"}})

    def test_sampling_checks_all_labels_and_flags_conflicting_gateway_examples(self):
        services = {bot: {"direct": direct} for bot, direct in
                    (("chatu", "1"), ("mentor", "1"), ("mts", "1"), ("az", "0"))}
        corpora = {
            "chatu": {"help": {"same question"}, "mentor": {"find the exam board"}},
            "mentor": {"exams": {"Find the exam board"}, "advice": {"Same question"}},
            "mts": {"modules": {"List modules"}},
            "az": {"fallback": {"Find the exam board"}},
        }
        bots = ["mentor", "az"]
        cases = list(sample_cases(corpora, services, bots, None, 1, 42))
        self.assertEqual(cases, list(sample_cases(corpora, services, bots, None, 1, 42)))
        self.assertEqual([(case["bot"], case["expected"]) for case in cases if case["kind"] == "intent"],
                         [("mentor", "advice"), ("mentor", "exams"), ("az", "fallback")])
        self.assertIn("skipped", cases[1])
        self.assertNotIn("skipped", cases[3])
        sampled = list(sample_cases(corpora, services, ["mentor"], None, 1, 42, through_gateway=True))
        self.assertEqual([case["expected"] for case in sampled], ["advice", "exams"])
        self.assertIn("skipped", sampled[0])

    def test_gateway_requires_a_specialist_reply_and_the_actual_tracker_intent(self):
        case = {"bot": "mentor", "expected": "exams", "text": "Find the exam board"}
        services = {"chatu": {"rasa_port": 1230}, "mentor": {"rasa_port": 1234}}
        reply = [{"custom": {"bot": "mentor"}}]
        for actual, expected_result in (("exams", True), ("other", False)):
            events = {"events": [{"event": "user", "parse_data": {"intent": {"name": actual}}}]}
            with patch("check_routing.request", side_effect=[reply, events]) as request:
                result, = check_gateway(None, [case], services)
            self.assertEqual(result["passed"], expected_result)
            sender = request.call_args_list[0].kwargs["payload"]["sender"]
            self.assertEqual(request.call_args_list[1].args[1], services["mentor"])
            self.assertIn(f"/{sender}/tracker", request.call_args_list[1].args[2])

    def test_candidate_checks_only_its_model_and_includes_fixed_routes_for_chatu(self):
        services = {"chatu": {"direct": "1"}, "mts": {"direct": "1"}}
        corpora = {"chatu": {"help": {"Help please"}}, "mts": {"request": {"Which modules?"}}}
        cases = list(archive_cases(corpora, services, "mts", None, 1, 42))
        self.assertEqual([(case["kind"], case["expected"]) for case in cases], [("intent", "request")])

        cases = list(archive_cases(corpora, services, "chatu", None, 1, 42))
        self.assertEqual([(case["kind"], case["bot"], case["expected"]) for case in cases], [
            ("intent", "chatu", "help"), ("gateway_nlu", "chatu", "help"), ("gateway_nlu", "mts", "mts"),
        ])
