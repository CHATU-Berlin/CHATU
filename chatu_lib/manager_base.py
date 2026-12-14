"""Default lifecycle shared by the composed Chatu bots."""

from contextlib import contextmanager, nullcontext
import fcntl
import importlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .config import Config
from .service_ports import read_service_ports


TRAINING_REPORT_ENV = "CHATU_TRAINING_REPORT"


class ModelValidationError(RuntimeError):
    """A trained model failed validation before publication."""


class TrainingReport:
    def __init__(self, path):
        self.path = path

    def add(self, level, message):
        logging.getLogger(__name__).log(logging.WARNING if level == "warning" else logging.ERROR, "%s", message)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"level": level, "message": message}) + "\n")

    def entries(self):
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def send(self, title, config):
        entries = self.entries()
        if not entries:
            return
        from .commands import send_email, warning_recipients

        severity = "CRITICAL" if any(entry["level"] != "warning" for entry in entries) else "WARNING"
        body = "\n\n".join(f"[{entry['level'].upper()}] {entry['message']}" for entry in entries)
        try:
            send_email(f"{severity}: {title}", body, warning_recipients(config), config=config)
        except (OSError, TypeError, ValueError):
            logging.getLogger(__name__).exception("Could not send training report for %s", title)


@contextmanager
def training_report(workspace, title, config):
    parent = os.getenv(TRAINING_REPORT_ENV)
    with nullcontext(None) if parent else TemporaryDirectory(prefix="training-report-", dir=workspace) as directory:
        report = TrainingReport(Path(parent) if parent else Path(directory) / "report.jsonl")
        try:
            yield report
        except Exception as error:
            # Child trainers record their own failure before the batch sees the exit code.
            if not any(entry["level"] == "error" for entry in report.entries()):
                report.add("error", f"{title}: {error}")
            raise
        finally:
            if not parent:
                report.send(title, config)


def load_bot_manager(bot_name, workspace=None, services=None):
    workspace = Path(workspace or Path.cwd()).resolve()
    if services is None:
        config = Config(workspace / "config.json", workspace / "config_local.json")
        services = read_service_ports(workspace / config.get("ports_file", "ports.csv"))
    if bot_name not in services:
        raise ValueError(f"No ports.csv entry for {bot_name}")
    bot_name = services[bot_name].get("managed_by") or bot_name
    if bot_name not in services or services[bot_name].get("managed_by"):
        raise ValueError(f"Invalid lifecycle owner in ports.csv: {bot_name}")
    module = f"bots.{bot_name}.manager"
    manager = importlib.import_module(module).BotManager if importlib.util.find_spec(module) else ManagerBase
    if not issubclass(manager, ManagerBase):
        raise TypeError(f"bots.{bot_name}.manager.BotManager must inherit ManagerBase")
    return manager(bot_name, workspace, services)


class ManagerBase:
    training_mode = "dialogue"

    def __init__(self, bot_name, workspace, services):
        self.bot_name = bot_name
        self.workspace = workspace
        self.services = services
        self.config = Config(workspace / "config.json", workspace / "config_local.json")
        self.logger = logging.getLogger(bot_name)
        self._report = None

    def _bot_dir(self, bot_name=None):
        return self.workspace / self.config.get("bots_dir", "bots") / (bot_name or self.bot_name)

    def _python(self):
        settings = self.workspace / "local-settings.json"
        return json.loads(settings.read_text())["python"] if settings.is_file() else sys.executable

    def _launch(self, command):
        stack = Path(__file__).resolve().parents[1] / "modular/stack.py"
        subprocess.run([self._python(), str(stack), command, self.bot_name], cwd=self.workspace, check=True)

    def initial_setup(self):
        self._launch("start")

    def scrape(self):
        pass

    def generate(self):
        from .rasa_sources import render_training_inputs, service_source

        chatu = Path(__file__).resolve().parents[1]
        source = service_source(chatu, self.services, self.bot_name)
        render_training_inputs(chatu, source, self._bot_dir(), self.bot_name)

    def pre_train(self):
        pass

    def post_train(self):
        pass

    def training_plan(self):
        return ((self.bot_name, self.training_mode),)

    @contextmanager
    def _training_lock(self):
        with (self.workspace / f"{self.bot_name}-training.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    @contextmanager
    def _training_report(self):
        if self._report is not None:
            yield
            return
        with training_report(self.workspace, f"{self.bot_name.upper()} training", self.config) as report:
            self._report = report
            try:
                yield
            finally:
                self._report = None

    def train(self):
        with self._training_report(), self._training_lock():
            self._train()

    def _train(self):
        with TemporaryDirectory(prefix=f"{self.bot_name}-training-", dir=self.workspace) as temporary:
            self.pre_train()
            artifacts = []
            for name, mode in self.training_plan():
                output = Path(temporary) / name
                output.mkdir()
                self.train_model(name, mode, output_dir=output)
                archives = list(output.glob("*.tar.gz"))
                if len(archives) != 1 or not archives[0].is_file() or archives[0].is_symlink():
                    raise RuntimeError(f"Expected one trained model archive for {name} in {output}")
                artifact, = archives
                self.validate_model(name, artifact)
                artifacts.append((artifact, self._bot_dir(name) / "models" / artifact.name))

            # Start and restart share this lock with model and mapping publication.
            with (self.workspace / "start.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                published = []
                try:
                    for artifact, destination in artifacts:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        os.link(artifact, destination)
                        published.append(destination)
                    self.post_train()
                except BaseException:
                    for destination in published:
                        destination.unlink()
                    raise
            for destination in published:
                self.logger.info("Published model %s", destination)

    def validate_model(self, bot_name, artifact):
        chatu = Path(__file__).resolve().parents[1]
        report = artifact.with_name("intent-checks.json")
        command = [self._python(), "-u", str(chatu / "scripts/check_routing.py"),
                   "--workspace", str(self.workspace), "nlu", "--bot", bot_name, "--model", str(artifact),
                   "--output", str(report)]
        env = os.environ.copy()
        env.setdefault("PYTHONPATH", str(self.workspace))
        env.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   RASA_TELEMETRY_ENABLED="false", TOKENIZERS_PARALLELISM="false",
                   OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1",
                   TF_NUM_INTRAOP_THREADS="2", TF_NUM_INTEROP_THREADS="2")
        self.logger.info("Checking intents on %s candidate %s", bot_name, artifact.name)
        try:
            result = subprocess.run(command, cwd=self.workspace, env=env, timeout=3600)
            if result.returncode == 0:
                return
            if result.returncode != 1 or not report.is_file():
                result.check_returncode()
            checks = json.loads(report.read_text(encoding="utf-8"))["results"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            raise ModelValidationError(
                f"Could not check {bot_name}/{artifact.name}; previous models remain in use ({error})"
            ) from error
        self.report_intents(bot_name, artifact.name, checks)

    def report_intents(self, bot_name, model, checks):
        tested = [case for case in checks if "skipped" not in case]
        failures = [case for case in tested if not case["passed"]]
        if not tested:
            self._report.add("warning", f"{bot_name}/{model}: No eligible intent test cases.")
            return
        if not failures:
            return

        rejected = len(failures) * 4 > len(tested)
        summary = (f"{bot_name}/{model}: {len(failures)}/{len(tested)} incorrect top intents "
                   f"({len(failures) / len(tested):.1%}).")
        details = []
        for case in failures:
            rank = case.get("expected_rank")
            actual, expected = case.get("actual_confidence"), case.get("expected_confidence")
            actual_confidence = "unavailable" if actual is None else f"{actual:.2%}"
            expected_confidence = "unavailable" if expected is None else f"{expected:.2%}"
            position = f"rank {rank}" if rank else "absent from ranking"
            severity = "WARNING" if rank else "CRITICAL"
            detail = (f"{severity} {case['text']!r}: predicted {case.get('actual') or '(none)'} "
                      f"({actual_confidence}); expected {case['expected']} ({expected_confidence}, {position})")
            if case.get("error"):
                detail += f". Error: {case['error']}"
            details.append(detail)
        severity = "critical" if rejected or any(not case.get("expected_rank") for case in failures) else "warning"
        self._report.add(severity, "\n".join([summary, *details]))
        if rejected:
            raise ModelValidationError(f"{summary} Above the 25% limit; previous models remain in use.")

    def train_model(self, bot_name, mode, output_dir=None):
        from .commands import _cuda_visible_devices_for_bot
        from .rasa_sources import service_source, training_config, write_yaml

        directory = self._bot_dir(bot_name)
        chatu = Path(__file__).resolve().parents[1]
        source = service_source(chatu, self.services, bot_name)
        write_yaml(directory / "config.yml", training_config(chatu / "templates/rasa/base", source))
        command = [self._python(), "-m", "rasa", "train"]
        if mode == "nlu":
            command.extend(("nlu", "--nlu", str(directory / "data")))
        else:
            command.extend(("--domain", str(directory / "domain.yml"), "--data", str(directory / "data"), "--force"))
        command.extend(("--config", str(directory / "config.yml"), "--out", str(output_dir or directory / "models")))
        env = os.environ.copy()
        env.update(
            CUDA_VISIBLE_DEVICES=_cuda_visible_devices_for_bot(self.services, bot_name, preferred_gpu_index=0),
            TF_FORCE_GPU_ALLOW_GROWTH="true",
        )
        self.logger.info("Start Train %s", bot_name.title())
        subprocess.run(command, cwd=self.workspace, env=env, check=True)
        self.logger.info("Train %s Done!", bot_name.title())

    def health_check(self, delete_and_restart=False):
        from .commands import server_health_check

        server_health_check(self.bot_name, delete_and_restart=delete_and_restart, manager=self)
        for bot_name, row in self.services.items():
            if row.get("managed_by") == self.bot_name:
                server_health_check(bot_name)

    def pre_restart(self):
        pass

    def post_restart(self):
        pass

    def restart(self):
        self.pre_restart()
        self._launch("restart")
        self.post_restart()

    def check(self, server="rasa"):
        from .commands import check

        if server == "all":
            rasa = self.check("rasa")
            return self.check("action") and rasa
        return check(self.bot_name, server, ports=self.get_ports_row())

    def find(self):
        pass

    def get_ports_row(self):
        return self.services[self.bot_name]

    def get_rasa_port(self):
        return self.get_ports_row()["rasa_port"]

    def get_action_port(self):
        return self.get_ports_row()["action_port"]

    def get_bot_url(self, server="rasa"):
        port = self.get_action_port() if server == "action" else self.get_rasa_port()
        if port is None:
            raise ValueError(f"No {server} port configured for {self.bot_name}")
        return f"http://127.0.0.1:{port}"

    def get_tmux_session_names(self):
        return self.bot_name, "rasa"

    def dispatch(self, *, initial_setup=False, scrape=False, generate=False, train=False,
                 restart=False, check=False, check_server=None, find=False):
        with self._training_report() if train else nullcontext():
            if initial_setup:
                self.initial_setup()
            if scrape:
                self.logger.info("Start Scraper %s", self.bot_name.title())
                self.scrape()
                self.logger.info("Scraper %s Done!", self.bot_name.title())
            if generate:
                with self._training_lock():
                    self.logger.info("Start Generate %s", self.bot_name.title())
                    (self._bot_dir() / "data").mkdir(parents=True, exist_ok=True)
                    self.generate()
                    self.logger.info("Generate %s Done!", self.bot_name.title())
                    if train:
                        self._train()
            elif train:
                self.train()
            if restart:
                self.restart()
            if check:
                if check_server:
                    self.check(check_server)
                else:
                    self.health_check(delete_and_restart=train and restart)
            if find:
                self.find()
