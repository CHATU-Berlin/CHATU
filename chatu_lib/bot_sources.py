"""Resolve a service's source files from the shared bot registry."""

import json
from pathlib import Path


def repository_config(repository):
    config = repository / "config.json"
    return json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}


def rasa_source(repository, bot_id, owner_id, config):
    if bot_id == owner_id:
        return repository
    folder = config.get("subservices", {}).get(bot_id)
    if not folder or Path(folder).name != folder or folder in (".", ".."):
        raise ValueError(f"{repository / 'config.json'}: expected a subservice folder for {bot_id}")
    return repository / folder
