"""Exercise the public lifecycle commands with a real, small Rasa model."""

import csv
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import URLError
from urllib.request import build_opener, ProxyHandler, Request


CHATU = Path(__file__).resolve().parents[1]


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
        (fixture / "domain.yml").write_text("intents:\n- greet\n- goodbye\n- thanks\n- confirm\n", encoding="utf-8")
        examples = (
            'version: "3.1"\nnlu:\n- intent: greet\n  examples: |\n    - hello\n'
            "- intent: goodbye\n  examples: |\n    - goodbye\n"
            "- intent: thanks\n  examples: |\n    - thanks\n"
            "- intent: confirm\n  examples: |\n    - okay\n"
        )
        (fixture / "data/nlu.yml").write_text(examples, encoding="utf-8")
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
        self.assertIn("4 passed, 0 failed", command("train", "fixture", "--generate").stdout)
        models_dir = root / ".runtime/bots/fixture/models"
        archives = sorted(models_dir.glob("*.tar.gz"))
        self.assertEqual(sum(not model.is_symlink() for model in archives), 1)
        opener = build_opener(ProxyHandler({}))
        try:
            command("start", "fixture")
            wait_until_ready()
            self.assertEqual(parse("hello"), "greet")

            # KeywordIntentClassifier drops the shorter keyword shared by these two intents.
            revised = examples.replace("- goodbye\n", "- hello goodbye\n")
            (fixture / "data/nlu.yml").write_text(revised, encoding="utf-8")
            warning = command("train", "fixture", "--generate")
            self.assertIn("3 passed, 1 failed", warning.stdout)
            self.assertIn("1/4 incorrect top intents (25.0%)", warning.stderr)
            released = set(models_dir.glob("*.tar.gz"))
            self.assertEqual(len(released - set(archives)), 1)
            mailbox = root / "test-mail.jsonl"
            mail, = (json.loads(line) for line in mailbox.read_text().splitlines())
            self.assertEqual(mail["to"], ["test@example.invalid"])
            self.assertIn("CRITICAL", mail["subject"])
            self.assertIn("expected greet (unavailable, absent from ranking)", mail["body"])

            (fixture / "data/nlu.yml").write_text(revised.replace("- okay\n", "- thanks okay\n"), encoding="utf-8")
            rejected = command("train", "fixture", "--generate", check=False)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Above the 25% limit", rejected.stderr)
            self.assertEqual(set(models_dir.glob("*.tar.gz")), released)
            _, rejection_mail = (json.loads(line) for line in mailbox.read_text().splitlines())
            self.assertIn("expected greet", rejection_mail["body"])
            self.assertIn("expected thanks", rejection_mail["body"])

            command("restart", "fixture")
            wait_until_ready()
            self.assertIsNone(parse("hello"))
            self.assertEqual(parse("hello goodbye"), "goodbye")
            self.assertEqual(parse("thanks"), "thanks")
        finally:
            command("stop")
        self.assertEqual(command("status", "--session-only", check=False).returncode, 1)
        with self.assertRaises(URLError):
            opener.open(f"http://127.0.0.1:{port}/status", timeout=3).close()
