"""Exercise the public lifecycle commands with a real, small Rasa model."""

import csv
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import URLError
from urllib.request import build_opener, ProxyHandler, Request

import yaml

from training_data import CHATU, training_data


def keyword_examples():
    """Find real phrases that can trigger the keyword classifier's ambiguity rule."""
    _, corpora = training_data()
    for corpus in corpora.values():
        words = {text: label for label, texts in corpus.items() for text in sorted(texts)
                 if text.isalpha() and len(text) > 2}
        baseline = {}
        conflicts = {}
        for label, texts in sorted(corpus.items()):
            if label in baseline:
                continue
            for phrase in sorted(texts, key=lambda text: (len(text), text)):
                if not re.fullmatch(r"\w+(?: \w+)+", phrase):
                    continue
                short = next((w for w in phrase.split() if w in words and words[w] != label
                              and words[w] not in baseline), None)
                if not short or any(old.casefold() in phrase.casefold() for old in baseline.values()):
                    continue
                other = next((w for w, owner in words.items() if owner == label
                              and w.casefold() not in short.casefold()
                              and all(w.casefold() not in t.casefold() for _, t in conflicts.values())), None)
                if other is None or any(short.casefold() in t.casefold() for _, t in conflicts.values()):
                    continue
                baseline[words[short]] = short
                baseline[label] = other
                conflicts[words[short]] = (label, phrase)
                if len(conflicts) == 2:
                    return baseline, conflicts
                break
    raise AssertionError("Need two independent keyword overlaps from the current NLU data")


@unittest.skipUnless(os.environ.get("CHATU_REAL_LIFECYCLE") == "1", "enable with CHATU_REAL_LIFECYCLE=1")
class RealLifecycleTests(unittest.TestCase):
    def test_prepare_train_start_restart_and_stop(self):
        with tempfile.TemporaryDirectory(prefix="chatu-rasa-") as directory:
            self.exercise_stack(Path(directory))

    def exercise_stack(self, root):
        # The launcher derives its paths from its checkout. Give it a complete
        # test checkout with a private runtime, registry and tmux socket.
        chatu = root / "CHATU"
        chatu.mkdir()
        for name in ("chatu_lib", "modular", "templates"):
            shutil.copytree(CHATU / name, chatu / name, ignore=shutil.ignore_patterns("__pycache__"))
        # Capture mail in this temporary checkout without contacting SMTP.
        with (chatu / "chatu_lib/commands.py").open("a", encoding="utf-8") as commands:
            commands.write("""

def send_email(subject, body, to_email, **kwargs):
    import json
    from pathlib import Path
    with (Path(__file__).resolve().parents[2] / 'test-mail.jsonl').open('a', encoding='utf-8') as mailbox:
        mailbox.write(json.dumps({'subject': subject, 'body': body, 'to': to_email}) + '\\n')
    return True
""")
        (chatu / "scripts").mkdir()
        shutil.copy2(CHATU / "scripts/check_routing.py", chatu / "scripts/check_routing.py")
        shutil.copy2(CHATU / "main.py", chatu / "main.py")
        (root / "Data").mkdir()
        (root / "Data/config.json").write_text(json.dumps({"inputs": {}}), encoding="utf-8")
        with socket.socket() as test_socket:
            test_socket.bind(("127.0.0.1", 0))
            port = test_socket.getsockname()[1]
        with (chatu / "ports.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("bot", "rasa", "action", "repository", "managed_by", "model"))
            writer.writerow(("fixture", port, "", "Fixture", "", "placeholder.tar.gz"))

        fixture = root / "Fixture"
        (fixture / "data").mkdir(parents=True)
        config = ("recipe: default.v1\nlanguage: en\nassistant_id: regression-fixture\n"
                  "pipeline:\n- name: KeywordIntentClassifier\npolicies: []\n")
        (fixture / "config.yml").write_text(config, encoding="utf-8")
        examples, conflicts = keyword_examples()
        (fixture / "domain.yml").write_text(yaml.safe_dump({"intents": list(examples)}), encoding="utf-8")

        def write_examples():
            records = [{"intent": label, "examples": [{"text": text}]} for label, text in examples.items()]
            (fixture / "data/nlu.yml").write_text(yaml.safe_dump({"version": "3.1", "nlu": records}), encoding="utf-8")

        write_examples()
        source = root / "source"
        models = source / "bots/fixture/models"
        models.mkdir(parents=True)
        (source / "config.json").write_text("{}")
        (models / "placeholder.tar.gz").touch()

        socket_dir = root / "tmux"
        socket_dir.mkdir()
        env = os.environ.copy()
        env.pop("TMUX", None)
        env.pop("CHATU_TRAINING_REPORT", None)
        env.update(TMUX_TMPDIR=str(socket_dir), PYTHONPATH=str(root / ".runtime"),
                   RASA_TELEMETRY_ENABLED="false", CHATU_HEALTH_WARNING_EMAILS="test@example.invalid")

        def command(*args, check=True):
            result = subprocess.run(
                [sys.executable, str(chatu / "modular/stack.py"), *args],
                cwd=root, env=env, text=True, capture_output=True, timeout=180,
            )
            if check:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result

        def wait_until_ready():
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if command("status", check=False).returncode == 0:
                    return
                time.sleep(1)
            path = root / ".runtime/process-logs/fixture-rasa.log"
            self.fail(path.read_text()[-4000:] if path.exists() else "Rasa did not start")

        def parse(text):
            request = Request(f"http://127.0.0.1:{port}/model/parse",
                              data=json.dumps({"text": text}).encode(),
                              headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=10) as response:
                return json.load(response)["intent"]["name"]

        command("prepare", "--source", str(source), "--python", sys.executable)
        total = len(examples)
        self.assertIn(f"{total} passed, 0 failed", command("train", "fixture", "--generate").stdout)
        models_dir = root / ".runtime/bots/fixture/models"
        archives = sorted(models_dir.glob("*.tar.gz"))
        self.assertEqual(sum(not model.is_symlink() for model in archives), 1)
        opener = build_opener(ProxyHandler({}))
        try:
            command("start", "fixture")
            wait_until_ready()
            for intent, text in examples.items():
                self.assertEqual(parse(text), intent)

            # Introduce one real keyword overlap at a time in the private training copy.
            first, second = conflicts
            first_text, second_text = examples[first], examples[second]
            target, phrase = conflicts[first]
            examples[target] = phrase
            write_examples()
            warning = command("train", "fixture", "--generate")
            self.assertIn(f"{total - 1} passed, 1 failed", warning.stdout)
            self.assertIn(f"1/{total} incorrect top intents ({1 / total:.1%})", warning.stderr)
            released = set(models_dir.glob("*.tar.gz"))
            self.assertEqual(len(released - set(archives)), 1)
            mailbox = root / "test-mail.jsonl"
            mail, = (json.loads(line) for line in mailbox.read_text().splitlines())
            self.assertEqual(mail["to"], ["test@example.invalid"])
            self.assertIn("CRITICAL", mail["subject"])
            self.assertIn(f"expected {first} (unavailable, absent from ranking)", mail["body"])

            second_target, second_phrase = conflicts[second]
            examples[second_target] = second_phrase
            write_examples()
            rejected = command("train", "fixture", "--generate", check=False)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Above the 25% limit", rejected.stderr)
            self.assertEqual(set(models_dir.glob("*.tar.gz")), released)
            _, rejection_mail = (json.loads(line) for line in mailbox.read_text().splitlines())
            self.assertIn(f"expected {first}", rejection_mail["body"])
            self.assertIn(f"expected {second}", rejection_mail["body"])

            command("restart", "fixture")
            wait_until_ready()
            self.assertIsNone(parse(first_text))
            self.assertEqual(parse(phrase), target)
            self.assertEqual(parse(second_text), second)
        finally:
            command("stop")
        self.assertEqual(command("status", "--session-only", check=False).returncode, 1)
        with self.assertRaises(URLError):
            opener.open(f"http://127.0.0.1:{port}/status", timeout=3).close()
