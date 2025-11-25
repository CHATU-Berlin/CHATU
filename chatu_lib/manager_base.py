import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

from .config import Config


class ManagerBase:

    def __init__(self, bot_name: str):
        self.bot_name = bot_name
        self.logger = logging.getLogger(f"Manager:{bot_name}")
        if not self.logger.handlers:
            logging.basicConfig(format='%(asctime)s;%(levelname)s - %(message)s', level=logging.INFO,
                                datefmt='%Y-%m-%d %H:%M:%S')
        self.config = Config(bot_name=self.bot_name)

    # Default implementations; override in per-bot managers as needed
    def initial_setup(self) -> None:
        from .rasa_builder import RasaBuilder
        from pathlib import Path
        repo_root = Path(__file__).resolve().parents[2]  # chatu/chatu_lib/manager_base.py -> repo root
        builder = RasaBuilder(repo_root=repo_root, bot_name=self.bot_name)
        builder.build(bot_name=self.bot_name)

    def scrape(self) -> None:
        # Intentionally a no-op in the generic base. Override per bot.
        self.logger.info("No default scrape implemented. Override in your bot manager if needed.")

    def generate(self) -> None:
        # Intentionally a no-op in the generic base. Override per bot.
        self.logger.info("No default generate implemented. Override in your bot manager if needed.")

    def train(self) -> None:
        self.pre_train()
        bot_dir = self._bot_dir()
        conda_env = self.config.get("conda_rasa_env_name")
        conda_path = self.config.get("conda_path")
        self.logger.info(f"Training {self.bot_name} in {bot_dir}")
        subprocess.run(
            f'''
            . {conda_path}
            conda activate {conda_env}
            cd "{bot_dir}"
            echo $CONDA_PREFIX
            CUDA_VISIBLE_DEVICES=0 TF_FORCE_GPU_ALLOW_GROWTH=true python -m rasa train --force
            ''',
            shell=True,
            check=True,
            executable='/bin/bash'
        )
        self.post_train()

    def restart(self) -> None:
        self.pre_restart()
        row = self.get_ports_row()
        gpu_flag = row.get("gpu")
        cuda_command = 'CUDA_VISIBLE_DEVICES=1' if (gpu_flag is not None and str(gpu_flag).isdigit() and int(
            gpu_flag) > 0) else 'CUDA_VISIBLE_DEVICES=""'
        rasa_port = self.get_rasa_port()
        self.logger.info(f"Restarting {self.bot_name} on port {rasa_port}")
        subprocess.run(
            f'''
            tmux send-keys -t {self.bot_name}:"rasa" C-c C-c
            tmux send-keys -t {self.bot_name}:"rasa" 'sleep 5' Enter
            tmux send-keys -t {self.bot_name}:"rasa" "{cuda_command} TF_FORCE_GPU_ALLOW_GROWTH=true python -m rasa run -p {rasa_port} --enable-api --cors='*'" Enter
            ''',
            shell=True,
            check=True,
            executable='/bin/bash'
        )
        self.post_restart()

    def check(self, server: str = "rasa") -> bool:
        self.logger.info(f"Checking {self.bot_name} {server} server")
        if server == "all":
            rasa_ok = self.check("rasa")
            action_ok = self.check("action")
            return bool(rasa_ok and action_ok)
        if server == "rasa":
            url = f"{self.get_bot_url('rasa')}/model/parse"
            data = {"text": "test"}
            try:
                r = requests.post(url, json=data, headers={'content-type': 'application/json'}).json()
                ok = ("intent" in r) and bool(r["intent"])  # minimal validation
                self.logger.info(f"rasa response ok={ok}")
                return ok
            except Exception as e:
                self.logger.info(f"rasa server check failed: {e}")
                return False
        elif server == "action":
            action_port = self.get_action_port()
            if action_port is None:
                self.logger.info("No action server configured.")
                return True
            try:
                r = requests.get(f"http://localhost:{int(action_port)}/health").json()
                ok = ("status" in r and r["status"] == "ok")
                self.logger.info(f"action response ok={ok}")
                return ok
            except Exception as e:
                self.logger.info(f"action server check failed: {e}")
                return False
        else:
            return False

    # Hooks (no-op by default)
    def pre_train(self) -> None:
        pass

    def post_train(self) -> None:
        pass

    def pre_restart(self) -> None:
        pass

    def post_restart(self) -> None:
        pass

    # Helpers
    def _bot_dir(self) -> Path:
        # Bots are at repo root (siblings of chatu/), not in a bots/ subdirectory
        here = Path.cwd()

        # If we're in chatu/, check parent directory for bots
        if here.name == "chatu":
            repo_root = here.parent
            candidate = repo_root / self.bot_name
            if candidate.exists():
                return candidate

        # Check current directory
        candidate = here / self.bot_name
        if candidate.exists():
            return candidate

        # Check parent directory (if we're in chatu/ or some subdirectory)
        candidate = here.parent / self.bot_name
        if candidate.exists():
            return candidate

        # Last resort: assume bot is at repo root (sibling of chatu/)
        # If we're in chatu/, parent is repo root
        if here.name == "chatu":
            return here.parent / self.bot_name
        # Otherwise, assume current directory is repo root
        return here / self.bot_name

    def get_ports_row(self) -> dict:
        # Build a row-like dict from per-bot config (backward compatibility)
        return {
            "rasa": self.config.get("rasa_port"),
            "action": self.config.get("action_port"),
            "status": self.config.get("status"),
            "direct": self.config.get("direct"),
            "emoji": self.config.get("emoji"),
            "boost": self.config.get("boost"),
            "gpu": self.config.get("gpu"),
        }

    def get_rasa_port(self) -> int:
        port = self.config.get("rasa_port")
        if port is not None:
            try:
                return int(port)
            except Exception:
                pass
        row = self.get_ports_row()
        rasa = row.get("rasa")
        if rasa is None:
            raise ValueError(f"Missing rasa_port in config for {self.bot_name}")
        return int(rasa)

    def get_action_port(self) -> Optional[int]:
        port = self.config.get("action_port")
        if port is not None:
            try:
                return int(port)
            except Exception:
                pass
        row = self.get_ports_row()
        action = row.get("action")
        if action is None or (isinstance(action, float) and pd.isna(action)):
            return None
        return int(action)

    def get_bot_url(self, server: str = "rasa") -> str:
        if server == "action":
            port = self.get_action_port()
        else:
            port = self.get_rasa_port()
        if port is None:
            raise ValueError(f"No port configured for {self.bot_name} {server} server")
        return f"http://localhost:{port}"

    def get_tmux_session_names(self) -> tuple[str, str]:
        # Returns (session_name, rasa_pane_name)
        return (self.bot_name, "rasa")

    def dispatch(
            self,
            *,
            initial_setup: bool = False,
            scrape: bool = False,
            generate: bool = False,
            train: bool = False,
            restart: bool = False,
            check: bool = False,
            check_server: Optional[str] = None,
    ) -> None:
        if initial_setup:
            self.initial_setup()
        if scrape:
            self.scrape()
        if generate:
            self.generate()
        if train:
            self.train()
        if restart:
            self.restart()
        if check:
            self.check(server=check_server or "rasa")


