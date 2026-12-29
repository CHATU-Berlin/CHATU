import json
import unittest
from unittest.mock import patch

import requests

from modules.llm_client import LLMResponseError, complete, prompt_messages

from training_data import conversation_sample, training_data


def response(payload):
    result = requests.Response()
    result.status_code = 200
    result._content = json.dumps(payload).encode()
    return result


class LLMClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, corpora = training_data()
        cls.bot = next(bot for bot in corpora if bot != "chatu")
        cls.intent, cls.question = conversation_sample(cls.bot)

    def test_local_generation_uses_the_configured_endpoint_and_timeout(self):
        messages = prompt_messages(self.bot, self.question)
        config = {"qa_llm_url": "http://0.0.0.0:5001/generate", "qa_llm_timeout_seconds": 12}
        with patch("requests.post", return_value=response({"generate": [self.intent]})) as post:
            self.assertEqual(complete(messages, config=config, max_tokens=123), self.intent)
        post.assert_called_once_with(
            "http://127.0.0.1:5001/generate", timeout=12, headers={},
            json={"messages": messages, "max_length": 123, "temperature": 0, "do_sample": False},
        )

    def test_openai_compatible_chat_respects_caller_overrides(self):
        messages = prompt_messages(self.bot, self.question)
        with patch("requests.post", return_value=response({"choices": [{"message": {"content": self.intent}}]})) as post:
            self.assertEqual(complete(messages, config={}, endpoint="http://localhost:9000/v1/chat/completions",
                                      api_key="test-token", model="test-model", max_tokens=128), self.intent)
        call = post.call_args
        self.assertEqual(call.args[0], "http://localhost:9000/v1/chat/completions")
        self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer test-token"})
        self.assertEqual(call.kwargs["json"], {"messages": messages, "model": "test-model",
                                                "max_tokens": 128, "temperature": 0})

    def test_transport_retries_and_generator_errors(self):
        config = {"qa_llm_url": "http://localhost:5001/generate"}
        messages = prompt_messages(self.bot, self.question)
        with patch("requests.post", side_effect=[requests.Timeout(), response({"error": "unavailable"})]) as post:
            with patch("modules.llm_client.time.sleep"), self.assertRaises(LLMResponseError):
                complete(messages, config=config, temperature=None, attempts=3)
        self.assertEqual(post.call_count, 2)
        self.assertNotIn("temperature", post.call_args.kwargs["json"])
