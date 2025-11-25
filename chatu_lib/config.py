import json
import os
from pathlib import Path
from typing import Optional


class Config:
    def __init__(self, config_file="config.json", local_config_file="config_local.json",
                 bot_name: Optional[str] = None):
        self.config_file = config_file
        self.local_config_file = local_config_file
        self.bot_name = bot_name
        self.repo_root = self._find_repo_root()
        self.config = self._load_config()

    def _find_repo_root(self) -> Path:
        """Find the repository root (parent of chatu/ directory)."""
        cwd = Path.cwd()
        # Try to find repo root by locating the 'chatu' directory that contains this file
        try:
            this_file = Path(__file__).resolve()
            # chatu/chatu_lib/config.py → repo_root is parent of chatu directory
            # If we're in chatu/chatu_lib/config.py, go up 2 levels to get repo root
            if this_file.name == "config.py" and "chatu_lib" in str(this_file.parent):
                return this_file.parents[2]  # chatu_lib -> chatu -> repo_root
            # If cwd is already chatu/, repo_root is parent of cwd
            elif cwd.name == "chatu":
                return cwd.parent
        except Exception:
            pass
        # Fallback: assume current directory is repo root
        return cwd

    def _load_config(self):
        """Load configuration with precedence:
        1) chatu/config.json
        2) <bot>/config.json (if present)
        3) chatu/config_local.json (if present)
        4) <bot>/config_local.json (if present)
        """
        chatu_dir = self.repo_root / "chatu"
        bot_dir = None if self.bot_name is None else (self.repo_root / self.bot_name)

        layers: list[Path] = []
        # 1) chatu/config.json
        layers.append(chatu_dir / "config.json")
        # 2) <bot>/config.json
        if bot_dir is not None:
            layers.append(bot_dir / "config.json")
        # 3) chatu/config_local.json
        layers.append(chatu_dir / "config_local.json")
        # 4) <bot>/config_local.json
        if bot_dir is not None:
            layers.append(bot_dir / "config_local.json")

        config: dict = {}
        for path in layers:
            data = self._read_json(str(path))
            if data:
                config.update(data)

        return config

    def _read_json(self, file_path):
        """Read and parse a JSON file."""
        try:
            with open(file_path, "r") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            # Silently return empty dict - missing config files are expected
            return {}

    def get(self, key, default=None):
        """Get a specific config value."""
        return self.config.get(key, default)

    def get_path(self, key, default=None) -> Optional[Path]:
        """Get a config value and resolve it as a path relative to repo root.

        Returns a Path object resolved relative to repo_root, or None if key not found.
        If the value is already an absolute path, it's returned as-is.
        """
        value = self.get(key, default)
        if value is None:
            return None
        path = Path(value)
        # If already absolute, return as-is
        if path.is_absolute():
            return path
        # Otherwise resolve relative to repo root
        return self.repo_root / path

    def __getitem__(self, key):
        """Allow dict-like access (e.g., config['key'])."""
        return self.get(key)


if __name__ == "__main__":
    import sys

    config = Config()

    if len(sys.argv) > 1:
        key = sys.argv[1]
        value = config.get(key)
        if value is not None:
            print(value)
        else:
            print(f"Key '{key}' not found.")