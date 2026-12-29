from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.manager_base import ModelValidationError, TRAINING_REPORT_ENV, load_bot_manager

CHATU = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHATU / "modular"))
import maintenance
import stack
from training_data import intent_samples, training_data
from check_routing import ranked_result


def validation_results(bot, total, failures):
    """Exercise release policy by moving real labels down or out of the ranking."""
    _, corpora = training_data()
    samples = list(intent_samples(bot))
    if len(samples) < 2:
        raise AssertionError(f"{bot} needs two distinct intents to test misclassification")
    if len(samples) < total:
        samples.extend((intent, text) for intent, texts in sorted(corpora[bot].items())
                       for text in sorted(texts) if (intent, text) not in samples)
    if len(samples) < total:
        raise AssertionError(f"{bot} needs {total} training examples for the release boundary")
    results = []
    for index, (intent, text) in enumerate(samples[:total]):
        case = {"expected": intent, "text": text}
        actual = intent
        if index < failures:
            actual = next(other for other, _ in samples if other != intent)
        prediction = {"intent": {"name": actual, "confidence": 0.75}}
        if index == 0:
            prediction["intent_ranking"] = [prediction["intent"], {"name": intent, "confidence": 0.25}]
        results.append(ranked_result(case, prediction))
    return results


class LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        services, corpora = training_data()
        owners = {row["managed_by"] for row in services.values() if row["managed_by"]}
        specialists = [bot for bot in corpora if bot != "chatu"]
        cls.standalone = max((bot for bot in specialists if bot not in owners),
                             key=lambda bot: len(corpora[bot]))
        cls.validation_owners = [cls.standalone, *sorted(owners.intersection(corpora))]

    def setUp(self):
        mail = patch("modules.commands.send_email", return_value=True)
        self.mail = mail.start()
        self.addCleanup(mail.stop)
        launcher_mail = patch("chatu_lib.commands.send_email", return_value=True)
        self.launcher_mail = launcher_mail.start()
        self.addCleanup(launcher_mail.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.bots = stack.configured_bots(stack.PORTS)
        self.services = stack.read_service_ports(stack.PORTS)
        self.scrapers = [bot for bot, row in self.services.items() if row["daily_scrape"] == "1"]
        self.weekly = [bot for _, bot in sorted((int(row["weekly_order"]), bot)
                       for bot, row in self.services.items() if row["weekly_order"])]
        self.gateway = "chatu"
        self.child = next(bot for bot, row in self.services.items() if row["managed_by"])
        self.owner = self.services[self.child]["managed_by"]
        (self.workspace / "ports.csv").symlink_to(stack.PORTS)
        (self.workspace / "config.json").write_text(json.dumps({
            "az_data_dir": "az", "health_warning_emails": ["test@example.invalid"],
        }))
        (self.workspace / "local-settings.json").write_text(json.dumps({
            "python": sys.executable, "source": str(self.workspace),
        }))
        for bot in self.bots:
            for folder in ("data", "models"):
                (self.workspace / "bots" / bot["id"] / folder).mkdir(parents=True)
        (self.workspace / "az").mkdir()
        state = patch.object(stack, "STATE", self.workspace)
        state.start()
        self.addCleanup(state.stop)

    def cli(self, path, *args):
        return subprocess.check_output([sys.executable, str(CHATU / path), *args],
                                       cwd=self.workspace, text=True, timeout=30)

    def test_cli_lists_owners_and_plans_training_and_maintenance(self):
        owners = [name for name, row in self.services.items() if not row["managed_by"]]
        self.assertCountEqual(self.cli("main.py", "--list-managers").splitlines(), owners)
        commands = [shlex.split(line) for line in
                    self.cli("modular/stack.py", "train", "--generate", "--dry-run").splitlines()]
        self.assertCountEqual([command[2] for command in commands], owners)
        self.assertEqual(commands[-1][2], self.gateway)
        self.assertTrue(all(command[3:] == ["--train", "--generate"] for command in commands))
        pair = shlex.split(self.cli("modular/stack.py", "train", self.child, "--dry-run"))
        self.assertEqual(pair[2:], [self.owner, "--train"])
        for script in sorted((CHATU / "scripts").glob("*.sh")):
            subprocess.run(["bash", "-n", str(script)], check=True, timeout=10)
        daily = [[bot, "--scrape"] for bot in self.scrapers]
        weekly = daily + [[bot, "--generate", "--train", "--restart"] for bot in self.weekly]
        for job, expected in (("daily", daily), ("weekly", weekly)):
            output = subprocess.check_output(
                [sys.executable, str(CHATU / "modular/maintenance.py"), job, "--dry-run"],
                cwd=self.workspace, text=True, timeout=30,
            )
            self.assertEqual([shlex.split(line)[2:] for line in output.splitlines()], expected)

    def test_training_calls_each_rasa_worker_and_publishes_the_az_pair(self):
        def worker(command, **kwargs):
            if Path(command[2]).name == "check_routing.py":
                bot = command[command.index("--bot") + 1]
                archive = Path(command[command.index("--model") + 1])
                self.assertTrue(archive.is_file())
                self.assertFalse((self.workspace / f"bots/{bot}/models/{archive.name}").exists())
                self.assertEqual(kwargs["env"]["CUDA_VISIBLE_DEVICES"], "")
                checked.append(bot)
                return subprocess.CompletedProcess(command, 0)
            self.assertEqual(command[1:3], ["-m", "rasa"])
            self.assertEqual(command[3], "train")
            source = Path(command[command.index("--config") + 1])
            self.assertTrue(source.is_file())
            bot = source.parent.name
            self.assertEqual(command[4] == "nlu", bot == self.child)
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["cwd"], self.workspace)
            (Path(command[command.index("--out") + 1]) / "test.tar.gz").touch()
            trained.append(bot)

        trained = []
        checked = []
        staged = self.workspace / "az/current_sekretariat_mapping.staged.csv"
        staged.write_text("test mapping")
        with patch("modules.commands._cuda_visible_devices_for_bot", return_value=""), \
                patch("modules.manager_base.subprocess.run", side_effect=worker):
            for bot in self.bots:
                if bot["id"] == bot["owner_id"]:
                    load_bot_manager(bot["id"], self.workspace, self.services).dispatch(train=True)
        self.assertCountEqual(trained, self.services.keys())
        self.assertEqual(checked, [bot for bot in trained if bot != self.child])
        self.assertEqual(trained[-1], self.gateway)
        self.assertEqual(trained.index(self.child), trained.index(self.owner) + 1)
        for bot in trained:
            self.assertTrue((self.workspace / f"bots/{bot}/models/test.tar.gz").is_file())
        self.assertEqual(staged.with_name("current_sekretariat_mapping.csv").read_text(), "test mapping")

    def test_train_failure_leaves_the_previous_pair_and_mapping_in_place(self):
        old_mapping = self.workspace / "az/current_sekretariat_mapping.csv"
        old_mapping.write_text("previous")
        old_models = [self.workspace / f"bots/{bot}/models/previous.tar.gz"
                      for bot in (self.owner, self.child)]
        for model in old_models:
            model.touch()

        def compiler(bot, mode, output_dir):
            if bot == self.child:
                raise subprocess.CalledProcessError(1, ["rasa", "train", "nlu"])
            (output_dir / "candidate.tar.gz").touch()

        manager = load_bot_manager(self.child, self.workspace, self.services)
        with patch.object(manager, "train_model", side_effect=compiler), \
                patch.object(manager, "validate_model"), self.assertRaises(subprocess.CalledProcessError):
            manager.dispatch(train=True)
        self.assertEqual(old_mapping.read_text(), "previous")
        for model in old_models:
            self.assertEqual(list(model.parent.iterdir()), [model])

    def test_mixed_intent_warnings_are_emailed_once_and_release_at_25_percent(self):
        for owner in self.validation_owners:
            pair = [bot["id"] for bot in self.bots if bot["owner_id"] == owner]
            with self.subTest(owner=owner):
                old_models = [self.workspace / f"bots/{bot}/models/previous.tar.gz" for bot in pair]
                for model in old_models:
                    model.write_text("previous model")
                mapping = self.workspace / "az/current_sekretariat_mapping.csv"
                mapping.write_text("previous mapping")
                staged = mapping.with_suffix(".staged.csv")
                staged.write_text("candidate mapping")
                manager = load_bot_manager(owner, self.workspace, self.services)

                def train(bot, mode, *, output_dir):
                    (output_dir / "candidate.tar.gz").touch()

                results = validation_results(owner, total=8, failures=2)
                ranked, missing = results[:2]

                def validate(command, **kwargs):
                    self.assertEqual(command[command.index("--bot") + 1], owner)
                    report = Path(command[command.index("--output") + 1])
                    report.write_text(json.dumps({"results": results}))
                    return subprocess.CompletedProcess(command, 1)

                with patch.object(manager, "train_model", side_effect=train), \
                        patch.object(manager, "restart") as restart, \
                        patch.dict(os.environ, {"CHATU_HEALTH_WARNING_EMAILS": ""}), \
                        patch("modules.manager_base.subprocess.run", side_effect=validate):
                    with self.assertLogs("modules.manager_base", "WARNING"):
                        manager.dispatch(train=True, restart=True)
                restart.assert_called_once()
                self.mail.assert_called_once()
                subject, body, recipients = self.mail.call_args.args
                self.mail.reset_mock()
                self.assertIn(owner.upper(), subject)
                self.assertIn("CRITICAL", subject)
                self.assertIn("2/8 incorrect top intents (25.0%)", body)
                self.assertIn(f"predicted {ranked['actual']} ({ranked['actual_confidence']:.2%}); "
                              f"expected {ranked['expected']} ({ranked['expected_confidence']:.2%}, rank 2)", body)
                self.assertIn(f"expected {missing['expected']} (unavailable, absent from ranking)", body)
                self.assertEqual(recipients, ["test@example.invalid"])
                for model in old_models:
                    self.assertEqual(model.read_text(), "previous model")
                    self.assertTrue(model.with_name("candidate.tar.gz").is_file())
                if len(pair) > 1:
                    self.assertEqual(mapping.read_text(), "candidate mapping")
                    self.assertFalse(staged.exists())

    def test_unusable_model_check_keeps_the_previous_archive(self):
        owner = self.standalone
        manager = load_bot_manager(owner, self.workspace, self.services)
        old_model = self.workspace / f"bots/{owner}/models/previous.tar.gz"
        old_model.touch()

        def train(bot, mode, *, output_dir):
            (output_dir / "candidate.tar.gz").touch()

        with patch.object(manager, "train_model", side_effect=train), \
                patch.object(manager, "restart") as restart, \
                patch("modules.manager_base.subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(ModelValidationError, "previous models remain in use"):
                manager.dispatch(train=True, restart=True)
        restart.assert_not_called()
        self.assertEqual(list(old_model.parent.iterdir()), [old_model])

    def test_exceeding_limit_rejects_even_when_expected_intent_is_ranked(self):
        owner = self.standalone
        manager = load_bot_manager(owner, self.workspace, self.services)

        def train(bot, mode, *, output_dir):
            (output_dir / "candidate.tar.gz").touch()

        def validate(command, **kwargs):
            report = Path(command[command.index("--output") + 1])
            results = validation_results(owner, total=3, failures=1)
            results.append({"skipped": "ambiguous"})
            report.write_text(json.dumps({"results": results}))
            return subprocess.CompletedProcess(command, 1)

        with patch.object(manager, "train_model", side_effect=train), \
                patch.object(manager, "restart") as restart, \
                patch("modules.manager_base.subprocess.run", side_effect=validate):
            with self.assertRaisesRegex(ModelValidationError, "Above the 25% limit"):
                manager.dispatch(train=True, restart=True)
        restart.assert_not_called()
        self.assertEqual(list((self.workspace / f"bots/{owner}/models").iterdir()), [])
        self.mail.assert_called_once()
        subject, body, _ = self.mail.call_args.args
        self.assertIn("CRITICAL", subject)
        self.assertIn("1/3 incorrect top intents (33.3%)", body)

    def test_stack_groups_multiple_child_warnings_and_errors_into_one_email(self):
        first, second = sorted(bot for bot, row in self.services.items()
                               if not row["managed_by"] and bot != "chatu")[:2]

        def worker(command, *, env, **kwargs):
            bot = command[2]
            with Path(env[TRAINING_REPORT_ENV]).open("a") as report:
                level = "warning" if bot == first else "error"
                report.write(json.dumps({"level": level, "message": f"{bot} diagnostic"}) + "\n")
            if bot == second:
                raise subprocess.CalledProcessError(1, command)

        with patch.object(stack.subprocess, "run", side_effect=worker), redirect_stdout(StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                stack.train([first, second], generate=False, dry_run=False)
        self.launcher_mail.assert_called_once()
        subject, body, _ = self.launcher_mail.call_args.args
        self.assertIn("CRITICAL", subject)
        self.assertIn(f"[WARNING] {first} diagnostic", body)
        self.assertIn(f"[ERROR] {second} diagnostic", body)
        self.assertNotIn("returned non-zero", body)

    def test_start_creates_rasa_and_action_windows_for_the_registry(self):
        with patch.object(stack, "managed_sessions", return_value={}), \
                patch.object(stack, "require_free_ports") as check_ports, \
                patch.object(stack.subprocess, "run") as tmux, redirect_stdout(StringIO()):
            stack.start([])
        check_ports.assert_called_once_with(self.bots)
        self.assertCountEqual([call.args[0][6] for call in tmux.call_args_list], self.services.keys())
        for call, bot in zip(tmux.call_args_list, self.bots):
            command = call.args[0]
            self.assertIn("new-session", command)
            self.assertIn(stack.service_command(sys.executable, bot["id"], "rasa"), command)
            self.assertEqual("new-window" in command, bot["action_port"] is not None)
            if bot["action_port"] is not None:
                path = self.workspace / f"bots/{bot['id']}/endpoints.yml"
                self.assertIn(f":{bot['action_port']}/webhook", path.read_text())

    def test_restart_expands_the_lifecycle_owner_and_stop_removes_managed_sessions(self):
        running = {bot: "bot" for bot in self.services}
        with patch.object(stack, "managed_sessions", return_value=running), \
                patch.object(stack.subprocess, "run") as tmux:
            stack.restart(self.child)
            self.assertCountEqual([call.args[0][6] for call in tmux.call_args_list],
                                  [f"{bot['id']}:rasa" for bot in self.bots if bot["owner_id"] == self.owner])
            tmux.reset_mock()
            stack.stop()
            self.assertEqual(tmux.call_args_list[0].args[0][-1], "=chatu")
            self.assertCountEqual([call.args[0][-1] for call in tmux.call_args_list],
                                  [f"={bot}" for bot in running])

    def test_status_checks_the_configured_endpoints_and_fails_if_one_is_down(self):
        with patch.object(stack, "managed_sessions", return_value={bot: "bot" for bot in self.services}), \
                patch.object(stack, "endpoint_status", return_value=True) as health, redirect_stdout(StringIO()):
            self.assertEqual(stack.status(), 0)
            self.assertCountEqual([call.args for call in health.call_args_list], [
                (port, path) for bot in self.bots
                for port, path in ((bot["rasa_port"], "status"), (bot["action_port"], "health"))
                if port is not None
            ])
            health.return_value = False
            self.assertEqual(stack.status(), 1)

    def test_daily_scrape_can_start_during_weekly_gateway_training(self):
        (self.workspace / "process-logs").mkdir()
        (self.workspace / "config.json").write_text(json.dumps({
            "conda_path": str(Path(sys.executable).parents[3] / "etc/profile.d/conda.sh")
        }))
        plans = [self.cli("main.py", "--schedule", schedule) for schedule in ("weekly", "daily")]
        sessions = {bot["id"]: "bot" for bot in self.bots}
        actions = []

        def run_job(command, **kwargs):
            actions.append(command[2:4])
            if command[2:4] == [self.gateway, "--generate"]:
                maintenance.run("daily")

        with patch.object(stack, "managed_sessions", return_value=sessions), \
                patch.object(maintenance.subprocess, "check_output", side_effect=plans), \
                patch.object(maintenance.subprocess, "run", side_effect=run_job), \
                patch.object(maintenance, "wait_for_rasa"):
            maintenance.run("weekly")
        self.assertTrue(self.scrapers)
        start = actions.index([self.gateway, "--generate"])
        self.assertEqual(actions[start + 1:], [[bot, "--scrape"] for bot in self.scrapers])

    def test_missing_session_times_out_as_a_failure(self):
        with patch.object(stack, "managed_sessions", return_value={}):
            with self.assertRaisesRegex(RuntimeError, f"{self.gateway} tmux session"):
                maintenance.wait_for_session(self.gateway, timeout=0)

    def test_failed_scrape_stops_weekly_training(self):
        (self.workspace / "process-logs").mkdir()
        (self.workspace / "config.json").write_text(json.dumps({
            "conda_path": str(Path(sys.executable).parents[3] / "etc/profile.d/conda.sh")
        }))
        jobs = self.cli("main.py", "--schedule", "weekly")
        with patch.object(stack, "managed_sessions", return_value={self.scrapers[0]: "bot"}), \
                patch.object(maintenance.subprocess, "check_output", return_value=jobs), \
                patch.object(maintenance.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "scrape")) as job, \
                self.assertRaises(subprocess.CalledProcessError):
            maintenance.run("weekly")
        job.assert_called_once()
        self.assertEqual(job.call_args.args[0][2:], [self.scrapers[0], "--scrape"])

    def test_weekly_waits_for_the_specialists_before_restarting_gateway(self):
        log_dir = self.workspace / "process-logs"
        log_dir.mkdir()
        (self.workspace / "config.json").write_text(json.dumps({
            "conda_path": str(Path(sys.executable).parents[3] / "etc/profile.d/conda.sh")
        }))
        jobs = self.cli("main.py", "--schedule", "weekly")
        actions = []
        # Make the gateway available only after its first session check.
        online = {bot: "bot" for bot in self.services if bot != self.gateway}
        sessions = [online] * len(jobs.splitlines()) + [{**online, self.gateway: "bot"}]
        with patch.object(stack, "managed_sessions", side_effect=sessions), \
                patch.object(maintenance.time, "sleep", side_effect=lambda _: actions.append(["wait for session"])), \
                patch.object(maintenance.subprocess, "check_output", return_value=jobs), \
                patch.object(maintenance.subprocess, "run", side_effect=lambda command, **_: actions.append(command[2:])), \
                patch.object(maintenance, "wait_for_rasa", side_effect=lambda bot: actions.append(["wait", bot])):
            maintenance.run("weekly")
        expected = [[bot, "--scrape"] for bot in self.scrapers]
        for bot in self.weekly:
            if bot == self.gateway:
                expected.append(["wait for session"])
            expected.append([bot, "--generate", "--train", "--restart"])
            expected.append(["wait", bot])
        self.assertEqual(actions, expected)
