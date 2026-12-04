"""Render Rasa inputs from CHATU defaults and service-specific overrides."""

import json
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile

from .bot_sources import rasa_source, repository_config


def load_yaml(path):
    import yaml

    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as source:
        return yaml.safe_load(source) or {}


def write_yaml(path, values):
    import yaml

    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            yaml.safe_dump(values, output, allow_unicode=True, sort_keys=False)
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def overlay(defaults, overrides):
    """Merge mappings while allowing overrides to replace scalar and list values."""
    result = dict(defaults)
    for key, value in overrides.items():
        default = result.get(key)
        result[key] = overlay(default, value) if isinstance(default, dict) and isinstance(value, dict) else value
    return result


def training_config(base, source):
    config = overlay(load_yaml(base / "config.yml"), load_yaml(source / "config.yml"))
    overrides = config.pop("pipeline_overrides", {})
    pipeline = config["pipeline"]
    for index, fields in sorted(overrides.items()):
        if not isinstance(index, int) or not 0 <= index <= len(pipeline):
            raise ValueError(f"{source / 'config.yml'}: invalid pipeline position {index!r}")
        if index == len(pipeline):
            pipeline.append(fields)
        else:
            pipeline[index] = overlay(pipeline[index], fields)
    return config


def service_source(chatu, services, bot_id):
    row = services[bot_id]
    repo = chatu.parent / row["repository"]
    return rasa_source(repo, bot_id, row.get("managed_by") or bot_id, repository_config(repo))


def render_training_inputs(chatu, source, target, bot_id, *, read_versioned_nlu=True):
    templates = chatu / "templates/rasa"
    shared = json.loads((templates / "domain/shared.json").read_text(encoding="utf-8"))
    defaults = {
        "version": shared["version"],
        "session_config": shared["session_config"],
        "slots": {name: shared["slots"][name] for name in ("debug", "language")},
    }
    write_yaml(target / "config.yml", training_config(templates / "base", source))
    write_yaml(target / "domain.yml", overlay(defaults, load_yaml(source / "domain.yml")))
    data = source / "data"
    if data.is_dir():
        shutil.copytree(data, target / "data", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "rules.yml"))
        if (data / "rules.yml").is_file():
            shared_rules = json.loads((templates / "rules/shared.json").read_text(encoding="utf-8"))
            rules = overlay({"version": shared_rules["version"]}, load_yaml(data / "rules.yml"))
            write_yaml(target / "data/rules.yml", rules)
    nlu = chatu.parent / "Data/rasa-nlu" / bot_id
    if read_versioned_nlu and nlu.is_dir():
        shutil.copytree(nlu, target / "data", dirs_exist_ok=True)


def copy_local_nlu(asset_root, bot_id, target):
    """Project locally generated NLU inputs for services without public seeds."""
    data = asset_root / "bots" / bot_id / "data"
    inputs = [data / name for name in ("nlu.yml", "nlu.yaml") if (data / name).is_file()]
    inputs.extend(path for path in (data / "nlu").rglob("*")
                  if path.is_file() and path.suffix in (".yml", ".yaml"))
    if not inputs:
        raise FileNotFoundError(f"No NLU inputs for {bot_id} under {data}")
    for source in inputs:
        destination = target / "data" / source.relative_to(data)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
