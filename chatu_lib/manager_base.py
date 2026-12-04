"""Default lifecycle shared by the composed Chatu bots."""

import importlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

from .config import Config
from .service_ports import read_service_ports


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

    def train(self):
        self.pre_train()
        self.train_model(self.bot_name, self.training_mode)
        self.post_train()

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
        if initial_setup:
            self.initial_setup()
        if scrape:
            self.logger.info("Start Scraper %s", self.bot_name.title())
            self.scrape()
            self.logger.info("Scraper %s Done!", self.bot_name.title())
        if generate:
            self.logger.info("Start Generate %s", self.bot_name.title())
            (self._bot_dir() / "data").mkdir(parents=True, exist_ok=True)
            self.generate()
            self.logger.info("Generate %s Done!", self.bot_name.title())
        if train:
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
