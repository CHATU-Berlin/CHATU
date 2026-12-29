"""Check routing samples against the training data in the assembled workspace."""

from collections import defaultdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from training_data import intent_samples, training_data
from check_routing import archive_cases, check_gateway, load_examples, sample_cases, text_key


class RoutingCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.services, cls.corpora = training_data()
        cls.direct = list(cls.corpora)
        cls.labels = {}
        cls.owners = defaultdict(set)
        for bot, examples in cls.corpora.items():
            labels = defaultdict(set)
            for intent, texts in examples.items():
                for text in texts:
                    key = text_key(text)
                    labels[key].add(intent)
                    if bot != "chatu":
                        cls.owners[key].add(bot)
            cls.labels[bot] = labels

    def test_both_rasa_formats_preserve_current_intents_and_texts(self):
        for bot in self.direct:
            examples = dict(intent_samples(bot))
            self.assertTrue(examples)
            for structured in (False, True):
                with self.subTest(bot=bot, structured=structured), tempfile.TemporaryDirectory() as folder:
                    records = []
                    for intent, text in examples.items():
                        values = [{"text": text}] if structured else f"- {text}\n- /{intent}\n"
                        records.append({"intent": intent, "examples": values})
                    path = Path(folder) / "nlu.yml"
                    path.write_text(yaml.safe_dump({"nlu": records}, allow_unicode=True), encoding="utf-8")
                    self.assertEqual(load_examples(path.parent), {label: {text} for label, text in examples.items()})

    def test_candidate_covers_each_current_intent_once(self):
        self.assertTrue(self.corpora)
        for bot, examples in self.corpora.items():
            with self.subTest(bot=bot):
                cases = list(archive_cases(self.corpora, self.services, bot, None, 1, 42))
                self.assertCountEqual([case["expected"] for case in cases], examples.keys())
                for case in cases:
                    intent = case["expected"]
                    self.assertEqual(case["bot"], bot)
                    eligible = {text for text in examples[intent]
                                if self.labels[bot][text_key(text)] == {intent}}
                    if eligible:
                        self.assertIn(case["text"], eligible)
                    else:
                        self.assertIn("skipped", case)

    def test_gateway_uses_current_specialist_and_local_intents(self):
        cases = list(sample_cases(self.corpora, self.services, self.direct, None, 1, 42,
                                  through_gateway=True))
        expected = [(bot, intent) for bot, examples in self.corpora.items() for intent in examples
                    if bot != "chatu" or intent not in self.direct]
        self.assertTrue(expected)
        self.assertCountEqual([(case["bot"], case["expected"]) for case in cases], expected)
        for case in cases:
            bot, intent = case["bot"], case["expected"]
            with self.subTest(bot=bot, intent=intent):
                texts = self.corpora[bot][intent]
                if "text" not in case:
                    self.assertIn("skipped", case)
                    self.assertFalse(any(self.labels[bot][text_key(text)] == {intent} for text in texts))
                    continue
                self.assertIn(case["text"], texts)
                key = text_key(case["text"])
                self.assertEqual(self.labels[bot][key], {intent})
                if bot != "chatu":
                    conflicts = self.owners[key] != {bot} or self.labels["chatu"].get(key, {bot}) != {bot}
                    self.assertEqual("skipped" in case, conflicts)

    def test_nlu_routes_use_the_bot_that_supplied_the_utterance(self):
        cases = list(sample_cases(self.corpora, self.services, self.direct, None, 1, 42))
        routes = [(case["expected"], case["text"]) for case in cases if case["kind"] == "gateway_nlu"]
        specialists = []
        for case in cases:
            if case["kind"] != "intent" or "text" not in case:
                continue
            bot = case["bot"]
            self.assertIn(case["text"], self.corpora[bot][case["expected"]])
            if bot != "chatu":
                specialists.append((bot, case["text"]))
        self.assertCountEqual(routes, specialists)

    def test_gateway_checks_the_returned_specialist_and_its_tracker_label(self):
        # Exercise the response checker locally without creating a conversation.
        cases = sample_cases(self.corpora, self.services, self.direct, None, 1, 42, through_gateway=True)
        for case in cases:
            bot = case["bot"]
            if bot == "chatu" or "skipped" in case:
                continue
            label = case["expected"]
            reply = [{"custom": {"bot": bot}}]
            tracker = {"events": [{"event": "user", "parse_data": {"intent": {"name": label}}}]}
            for responses, passed in (([reply, tracker], True), ([reply, {"events": []}], False),
                                      ([[], tracker], False)):
                with self.subTest(bot=bot, intent=label), patch("check_routing.request", side_effect=responses) as call:
                    result, = check_gateway(None, [case], self.services)
                    self.assertEqual(result["passed"], passed, result)
                    payload = call.call_args_list[0].kwargs["payload"]
                    self.assertEqual(payload["message"], case["text"])
                    self.assertEqual(call.call_args.args[1], self.services[bot])
                    self.assertIn(f"/{payload['sender']}/tracker", call.call_args.args[2])
