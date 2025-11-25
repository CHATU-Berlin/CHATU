"""
This module provides functionality to manage and merge template JSON files 
for Rasa bots based on a configuration file.

The primary functions included are:
- `get_templates`: Retrieves the specified templates for a given bot.
- `get_template`: Retrieves a single template for a given bot.
- `merge_json_files`: Merges the shared template with a bot-specific template.
- `merge_dicts`: Merges two dictionaries recursively, handling lists and nested dictionaries.

Configuration:
The `config.json` file should contain the key `templates_dir` which specifies the
directory containing the template JSON files.

Example config.json:
{
    "templates_dir": "/path/to/templates/"
}
"""

import json
import os
from pathlib import Path
from .config import Config

templates_path = Config().get("templates_dir") + "rasa/"

def get_templates(bot, files=["domain", "rules", "nlu"]):
    """
    Retrieve the specified templates for a given bot.

    :param bot: The name of the bot.
    :type bot: str
    :param files: List of template types to retrieve, defaults to ["domain", "rules", "nlu"].
    :type files: list, optional
    :return: List of merged templates.
    :rtype: list
    """
    return [get_template(bot, file) for file in files]

def get_template(bot, file):
    """
    Retrieve a single template for a given bot.

    :param bot: The name of the bot.
    :type bot: str
    :param file: The type of template to retrieve.
    :type file: str
    :return: Merged template data.
    :rtype: dict
    """
    # Support flattened filenames: domain.json, rules.json, nlu.json
    fname = file if file.endswith(".json") else f"{file}.json"
    return merge_json_files(bot, fname)

def merge_json_files(bot, file):
    """
    Merge the shared template with a bot-specific template.

    :param bot: The name of the bot.
    :type bot: str
    :param file: The type of template to merge.
    :type file: str
    :return: Merged template data.
    :rtype: dict
    """
    # Resolve paths
    repo_root = Path(__file__).resolve().parents[2]
    chatu_shared = Path(templates_path) / file  # chatu/templates/rasa/{file}
    # For chatu bot, use chatu/bot/templates/rasa/{file}, else <bot>/templates/rasa/{file}
    if bot == "chatu":
        bot_specific = repo_root / "chatu" / "bot" / "templates" / "rasa" / file
    else:
        bot_specific = repo_root / bot / "templates" / "rasa" / file

    # Backward compatibility: support old layout chatu/templates/rasa/<type>/{bot}.json and shared.json
    legacy_dir = Path(templates_path) / (file.replace('.json',''))
    legacy_shared = legacy_dir / "shared.json"
    legacy_bot = legacy_dir / f"{bot}.json"

    # Load shared first
    if chatu_shared.exists():
        with open(chatu_shared, 'r', encoding='utf-8-sig') as fp:
            shared_data = json.load(fp)
    elif legacy_shared.exists():
        with open(legacy_shared, 'r', encoding='utf-8-sig') as fp:
            shared_data = json.load(fp)
    else:
        shared_data = {}

    # Overlay with bot-specific if present
    if bot_specific.exists():
        with open(bot_specific, 'r', encoding='utf-8-sig') as fp:
            additional_data = json.load(fp)
        return merge_dicts(shared_data, additional_data)
    elif legacy_bot.exists():
        with open(legacy_bot, 'r', encoding='utf-8-sig') as fp:
            additional_data = json.load(fp)
        return merge_dicts(shared_data, additional_data)
    else:
        return shared_data

def merge_dicts(dict1, dict2):
    """
    Merge two dictionaries recursively, handling lists and nested dictionaries.

    :param dict1: The first dictionary.
    :type dict1: dict
    :param dict2: The second dictionary.
    :type dict2: dict
    :return: Merged dictionary.
    :rtype: dict
    """
    for key, value in dict2.items():
        if key in dict1:
            if isinstance(value, list) and isinstance(dict1[key], list):
                dict1[key].extend(value)
            elif isinstance(value, dict) and isinstance(dict1[key], dict):
                dict1[key] = merge_dicts(dict1[key], value)
            else:
                dict1[key] = value
        else:
            dict1[key] = value
    return dict1

def get_responses_path(bot: str) -> Path:
    """
    Resolve responses.csv path for a bot.
    For chatu bot: chatu/bot/templates/responses.csv, fallback to chatu/templates/responses.csv
    For other bots: <bot>/templates/responses.csv, fallback to chatu/templates/responses.csv
    """
    repo_root = Path(__file__).resolve().parents[2]
    if bot == "chatu":
        bot_path = repo_root / "chatu" / "bot" / "templates" / "responses.csv"
        if bot_path.exists():
            return bot_path
    else:
        bot_path = repo_root / bot / "templates" / "responses.csv"
        if bot_path.exists():
            return bot_path
    # Fallback to shared
    shared_path = repo_root / "chatu" / "templates" / "responses.csv"
    return shared_path

def get_sidebar_path(bot: str) -> Path:
    """
    Resolve sidebar.json path for a bot.
    For chatu bot: chatu/bot/templates/sidebar.json, fallback to chatu/templates/sidebar.json
    For other bots: <bot>/templates/sidebar.json, fallback to chatu/templates/sidebar.json
    """
    repo_root = Path(__file__).resolve().parents[2]
    if bot == "chatu":
        bot_path = repo_root / "chatu" / "bot" / "templates" / "sidebar.json"
        if bot_path.exists():
            return bot_path
    else:
        bot_path = repo_root / bot / "templates" / "sidebar.json"
        if bot_path.exists():
            return bot_path
    # Fallback to shared
    shared_path = repo_root / "chatu" / "templates" / "sidebar.json"
    return shared_path

