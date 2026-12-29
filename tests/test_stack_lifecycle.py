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


class LifecycleTests(unittest.TestCase):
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
        self.assertEqual(commands[-1][2], "chatu")
        self.assertTrue(all(command[3:] == ["--train", "--generate"] for command in commands))
        pair = shlex.split(self.cli("modular/stack.py", "train", "az", "--dry-run"))
        self.assertEqual(pair[2:], ["sekretariat", "--train"])
        for script in sorted((CHATU / "scripts").glob("*.sh")):
            subprocess.run(["bash", "-n", str(script)], check=True, timeout=10)
        daily = self.cli("modular/maintenance.py", "daily", "--dry-run")
        self.assertEqual([shlex.split(line)[2:] for line in daily.splitlines()], [["sekretariat", "--scrape"]])
        for job, expected in (
            ("weekly", [["sekretariat", "--scrape"],
                        ["sekretariat", "--generate", "--train", "--restart"],
                        ["chatu", "--generate", "--train", "--restart"]]),
        ):
            output = subprocess.check_output(
                ["bash", str(CHATU / "scripts" / f"{job}.sh"), "--dry-run"],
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
            self.assertEqual(command[4] == "nlu", bot == "az")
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
        self.assertEqual(checked, [bot for bot in trained if bot != "az"])
        self.assertEqual(trained[-1], "chatu")
        self.assertEqual(trained.index("az"), trained.index("sekretariat") + 1)
        for bot in trained:
            self.assertTrue((self.workspace / f"bots/{bot}/models/test.tar.gz").is_file())
        self.assertEqual(staged.with_name("current_sekretariat_mapping.csv").read_text(), "test mapping")

    def test_train_failure_leaves_the_previous_pair_and_mapping_in_place(self):
        old_mapping = self.workspace / "az/current_sekretariat_mapping.csv"
        old_mapping.write_text("previous")
        old_models = [self.workspace / f"bots/{bot}/models/previous.tar.gz"
                      for bot in ("sekretariat", "az")]
        for model in old_models:
            model.touch()

        def compiler(bot, mode, output_dir):
            if bot == "az":
                raise subprocess.CalledProcessError(1, ["rasa", "train", "nlu"])
            (output_dir / "candidate.tar.gz").touch()

        manager = load_bot_manager("az", self.workspace, self.services)
        with patch.object(manager, "train_model", side_effect=compiler), \
                patch.object(manager, "validate_model"), self.assertRaises(subprocess.CalledProcessError):
            manager.dispatch(train=True)
        self.assertEqual(old_mapping.read_text(), "previous")
        for model in old_models:
            self.assertEqual(list(model.parent.iterdir()), [model])

    def test_mixed_intent_warnings_are_emailed_once_and_release_at_25_percent(self):
        for owner, pair in (("mts", ["mts"]), ("sekretariat", ["sekretariat", "az"])):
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

                def validate(command, **kwargs):
                    self.assertEqual(command[command.index("--bot") + 1], owner)
                    report = Path(command[command.index("--output") + 1])
                    report.write_text(json.dumps({"results": [
                        {"passed": False, "text": "How does this work?", "expected": "help",
                         "expected_rank": 2, "expected_confidence": 0.25, "actual": "sekretariat", "actual_confidence": 0.75},
                        {"passed": False, "text": "Nice to meet you", "expected": "greet",
                         "expected_rank": None, "expected_confidence": None, "actual": "goodbye", "actual_confidence": 0.9},
                        *([{"passed": True}] * 6),
                    ]}))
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
                self.assertIn("predicted sekretariat (75.00%); expected help (25.00%, rank 2)", body)
                self.assertIn("expected greet (unavailable, absent from ranking)", body)
                self.assertEqual(recipients, ["test@example.invalid"])
                for model in old_models:
                    self.assertEqual(model.read_text(), "previous model")
                    self.assertTrue(model.with_name("candidate.tar.gz").is_file())
                if owner == "sekretariat":
                    self.assertEqual(mapping.read_text(), "candidate mapping")
                    self.assertFalse(staged.exists())

    def test_unusable_model_check_keeps_the_previous_archive(self):
        manager = load_bot_manager("mts", self.workspace, self.services)
        old_model = self.workspace / "bots/mts/models/previous.tar.gz"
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
        manager = load_bot_manager("mts", self.workspace, self.services)

        def train(bot, mode, *, output_dir):
            (output_dir / "candidate.tar.gz").touch()

        def validate(command, **kwargs):
            report = Path(command[command.index("--output") + 1])
            report.write_text(json.dumps({"results": [
                {"passed": False, "text": "Which module?", "expected": "request", "actual": "add",
                 "expected_rank": 2, "actual_confidence": 0.8, "expected_confidence": 0.2},
                {"passed": True}, {"passed": True}, {"skipped": "ambiguous"},
            ]}))
            return subprocess.CompletedProcess(command, 1)

        with patch.object(manager, "train_model", side_effect=train), \
                patch.object(manager, "restart") as restart, \
                patch("modules.manager_base.subprocess.run", side_effect=validate):
            with self.assertRaisesRegex(ModelValidationError, "Above the 25% limit"):
                manager.dispatch(train=True, restart=True)
        restart.assert_not_called()
        self.assertEqual(list((self.workspace / "bots/mts/models").iterdir()), [])
        self.mail.assert_called_once()
        subject, body, _ = self.mail.call_args.args
        self.assertIn("CRITICAL", subject)
        self.assertIn("1/3 incorrect top intents (33.3%)", body)

    def test_stack_groups_multiple_child_warnings_and_errors_into_one_email(self):
        def worker(command, *, env, **kwargs):
            bot = command[2]
            with Path(env[TRAINING_REPORT_ENV]).open("a") as report:
                level = "warning" if bot == "mentor" else "error"
                report.write(json.dumps({"level": level, "message": f"{bot} diagnostic"}) + "\n")
            if bot == "mts":
                raise subprocess.CalledProcessError(1, command)

        with patch.object(stack.subprocess, "run", side_effect=worker), redirect_stdout(StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                stack.train(["mentor", "mts"], generate=False, dry_run=False)
        self.launcher_mail.assert_called_once()
        subject, body, _ = self.launcher_mail.call_args.args
        self.assertIn("CRITICAL", subject)
        self.assertIn("[WARNING] mentor diagnostic", body)
        self.assertIn("[ERROR] mts diagnostic", body)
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
        running = {"sekretariat": "bot", "az": "bot", "chatu": "bot"}
        with patch.object(stack, "managed_sessions", return_value=running), \
                patch.object(stack.subprocess, "run") as tmux:
            stack.restart("az")
            self.assertCountEqual([call.args[0][6] for call in tmux.call_args_list],
                                  ["sekretariat:rasa", "az:rasa"])
            tmux.reset_mock()
            stack.stop()
            self.assertEqual(tmux.call_args_list[0].args[0][-1], "=chatu")
            self.assertCountEqual([call.args[0][-1] for call in tmux.call_args_list],
                                  ["=chatu", "=sekretariat", "=az"])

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
            if command[2] == "chatu":
                maintenance.run("daily")

        with patch.object(stack, "managed_sessions", return_value=sessions), \
                patch.object(maintenance.subprocess, "check_output", side_effect=plans), \
                patch.object(maintenance.subprocess, "run", side_effect=run_job), \
                patch.object(maintenance, "wait_for_rasa"):
            maintenance.run("weekly")
        self.assertEqual(actions[-2:], [["chatu", "--generate"], ["sekretariat", "--scrape"]])

    def test_missing_session_times_out_as_a_failure(self):
        with patch.object(stack, "managed_sessions", return_value={}):
            with self.assertRaisesRegex(RuntimeError, "chatu tmux session"):
                maintenance.wait_for_session("chatu", timeout=0)

    def test_failed_scrape_stops_weekly_training(self):
        (self.workspace / "process-logs").mkdir()
        (self.workspace / "config.json").write_text(json.dumps({
            "conda_path": str(Path(sys.executable).parents[3] / "etc/profile.d/conda.sh")
        }))
        jobs = self.cli("main.py", "--schedule", "weekly")
        with patch.object(stack, "managed_sessions", return_value={"sekretariat": "bot"}), \
                patch.object(maintenance.subprocess, "check_output", return_value=jobs), \
                patch.object(maintenance.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "scrape")) as job, \
                self.assertRaises(subprocess.CalledProcessError):
            maintenance.run("weekly")
        job.assert_called_once()
        self.assertEqual(job.call_args.args[0][2:], ["sekretariat", "--scrape"])

    def test_weekly_waits_for_the_specialists_before_restarting_gateway(self):
        log_dir = self.workspace / "process-logs"
        log_dir.mkdir()
        (self.workspace / "config.json").write_text(json.dumps({
            "conda_path": str(Path(sys.executable).parents[3] / "etc/profile.d/conda.sh")
        }))
        jobs = self.cli("main.py", "--schedule", "weekly")
        actions = []
        specialist = {"sekretariat": "bot"}
        sessions = [specialist, specialist, specialist, {"chatu": "bot"}]
        with patch.object(stack, "managed_sessions", side_effect=sessions), \
                patch.object(maintenance.time, "sleep", side_effect=lambda _: actions.append(["wait for session"])), \
                patch.object(maintenance.subprocess, "check_output", return_value=jobs), \
                patch.object(maintenance.subprocess, "run", side_effect=lambda command, **_: actions.append(command[2:])), \
                patch.object(maintenance, "wait_for_rasa", side_effect=lambda bot: actions.append(["wait", bot])):
            maintenance.run("weekly")
        self.assertEqual(actions, [
            ["sekretariat", "--scrape"],
            ["sekretariat", "--generate", "--train", "--restart"],
            ["wait", "sekretariat"],
            ["wait for session"],
            ["chatu", "--generate", "--train", "--restart"],
            ["wait", "chatu"],
        ])
