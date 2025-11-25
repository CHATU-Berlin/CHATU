import os
import shutil
from pathlib import Path
from typing import Optional
import yaml

import pandas as pd

from .config import Config


class RasaBuilder:

    def __init__(self, repo_root: Optional[Path] = None, bot_name: Optional[str] = None) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.config = Config(bot_name=bot_name)
        self.bot_name = bot_name

    def build(self, *, bot_name: str, output_dir: Optional[Path] = None) -> None:
        target_dir = Path(output_dir) if output_dir is not None else self._bot_dir(bot_name)
        target_dir.mkdir(parents=True, exist_ok=True)

        # Resolve bot directory for template lookup
        bot_dir = self._bot_dir(bot_name)
        bot_templates = bot_dir / "templates" / "rasa" if (bot_dir / "templates" / "rasa").exists() else None
        shared_templates = self.repo_root / "chatu" / "templates" / "rasa"
        fallback_templates = self._bot_template_dir()

        # credentials.yml - prefer bot template, generate from config if missing
        bot_creds = bot_templates / "credentials.yml" if bot_templates else None
        if bot_creds and bot_creds.exists():
            self._copy_file(bot_creds, target_dir / "credentials.yml")
            self._inject_rasa_port_into_credentials(target_dir / "credentials.yml", bot_name)
        else:
            # Generate from template or create default
            fallback_creds = fallback_templates / "credentials.yml" if fallback_templates else None
            if fallback_creds and fallback_creds.exists():
                self._copy_file(fallback_creds, target_dir / "credentials.yml")
            else:
                # Create default credentials.yml
                self._create_default_credentials(target_dir / "credentials.yml")
            self._inject_rasa_port_into_credentials(target_dir / "credentials.yml", bot_name)

        # endpoints.yml with action port injection
        bot_endpoints = bot_templates / "endpoints.yml" if bot_templates else None
        if bot_endpoints and bot_endpoints.exists():
            self._write_endpoints_with_action_port(bot_endpoints, target_dir / "endpoints.yml", bot_name)
        else:
            self._write_endpoints_with_action_port(shared_templates / "endpoints.yml", target_dir / "endpoints.yml",
                                                   bot_name)

        # Ensure basic files exist (config.yml left to bots if custom)
        if not (target_dir / "config.yml").exists():
            default_config = self._bot_template_dir() / "config.yml"
            if default_config.exists():
                self._copy_file(default_config, target_dir / "config.yml")

    def _bot_dir(self, bot_name: str) -> Path:
        # Bots are at repo root (siblings of chatu/), not in a bots/ subdirectory
        # First, ensure we have the correct repo_root
        repo_root = self.repo_root
        # If repo_root is chatu/, go up one level
        if repo_root.name == "chatu":
            repo_root = repo_root.parent

        # Check if bot exists at repo root
        candidate = repo_root / bot_name
        if candidate.exists():
            return candidate

        # If bot doesn't exist yet (during initial_setup), return the expected location at repo root
        # Don't fall back to bots_dir from config - that's legacy
        return repo_root / bot_name

    def _bot_template_dir(self) -> Path:
        # Use chatu/bot_template as source for credentials/endpoints/config templates
        base = Path(str(self.repo_root))
        while base.name not in {"chatu", "manual_rework"} and base.parent != base:
            base = base.parent
        # Try direct path first
        direct = base / "chatu" / "bot_template"
        if (direct / "credentials.yml").exists() or (direct / "endpoints.yml").exists() or (
                direct / "config.yml").exists():
            return direct
        # Fallback: current working dir
        return Path.cwd() / "chatu" / "bot_template"

    def _copy_file(self, src: Path, dst: Path) -> None:
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)

    def _inject_rasa_port_into_credentials(self, dst: Path, bot_name: str) -> None:
        """Inject rasa port from config into credentials.yml"""
        try:
            bot_config = Config(bot_name=bot_name)
            rasa_port = bot_config.get("rasa_port")
            if rasa_port is None:
                return
            with open(dst, "r") as f:
                data = yaml.safe_load(f) or {}
            data.setdefault("rasa", {})["url"] = f"http://localhost:{int(rasa_port)}/api"
            with open(dst, "w") as f:
                yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
        except Exception:
            pass

    def _create_default_credentials(self, dst: Path) -> None:
        """Create a default credentials.yml file"""
        default_content = """# This file contains the credentials for the voice & chat platforms
# which your bot is using.
# https://rasa.com/docs/rasa/messaging-and-voice-channels

rest:
#  # you don't need to provide anything here - this channel doesn't
#  # require any credentials


# This entry is needed if you are using Rasa X. The entry represents credentials
# for the Rasa X "channel", i.e. Talk to your bot and Share with guest testers.
rasa:
  url: "http://localhost:5005/api"
"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "w") as f:
            f.write(default_content)

    def _write_endpoints_with_action_port(self, src: Path, dst: Path, bot_name: str) -> None:
        # Copy and then adapt action port from per-bot config when available
        self._copy_file(src, dst)
        try:
            # Prefer per-bot action_port
            bot_config = Config(bot_name=bot_name)
            action_port = bot_config.get("action_port")
            if action_port is None:
                return
            with open(dst, "r") as f:
                data = yaml.safe_load(f) or {}
            data.setdefault("action_endpoint", {})["url"] = f"http://localhost:{int(action_port)}/webhook"
            with open(dst, "w") as f:
                yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
        except Exception:
            # Be conservative; templates are still valid even if ports update fails
            pass



