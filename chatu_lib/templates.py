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
    if not file.endswith("/"): 
        file = file + "/"
    return merge_json_files(bot, file)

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
    # Load shared.json
    with open(templates_path + file + "shared.json", 'r', encoding='utf-8-sig') as shared_fp:
        shared_data = json.load(shared_fp)

    # Check if additional file exists
    if not os.path.exists(templates_path + file + bot + ".json"):
        return shared_data

    # Load additional JSON file
    with open(templates_path + file + bot + ".json", 'r', encoding='utf-8-sig') as additional_fp:
        additional_data = json.load(additional_fp)

    # Merge dictionaries
    merged_data = merge_dicts(shared_data, additional_data)

    return merged_data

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

