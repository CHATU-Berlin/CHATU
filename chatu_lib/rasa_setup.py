"""Shared Rasa YAML writers and the legacy generator entry point."""

import logging
import os
from pathlib import Path
import unicodedata

import regex as re
import yaml

from .config import Config
from .templates import get_templates


def generate(bot):
    from .manager_base import load_bot_manager
    return load_bot_manager(bot).dispatch(generate=True)


bots_path = Config().get("bots_dir")
nlu_path = "/data/nlu.yml"
rules_path = "/data/rules.yml"
domain_path = "/domain.yml"


def clean_text(text):
    # Replace newlines and tabs with spaces
    text = text.replace("\n", " ").replace("\t", " ")
    # Remove all non-printable characters except regular spaces
    return ''.join(
        ch
        if (
                ch == " " or
                (
                        not unicodedata.category(ch).startswith("C") and
                        unicodedata.category(ch) not in {"Zl", "Zp"} and
                        unicodedata.category(ch) != "Zs"
                )
        ) else " "
        for ch in text
    )


def write_nlu_yaml(bot, nlu, name=None):
    """
    Writes the NLU data to a YAML file.

    :param bot: The name of the bot.
    :type bot: str
    :param nlu: The NLU data to write.
    :type nlu: dict
    :param name: Optional name for the NLU file.
    :type name: str, optional
    """
    data = ""
    for key in nlu:
        data += f"{key}:"
        if not isinstance(nlu[key], dict) and not isinstance(nlu[key], list):
            # Add simple key-value pairs directly
            data += f" '{nlu[key]}'\n"
        elif isinstance(nlu[key], list):
            # Process lists of dictionaries (synonyms and intents)
            for elem in nlu[key]:
                kind = "synonym" if "intent" not in elem else "intent"
                # remove intents with too few training samples?
                if len(elem["examples"][0]) < 2 and kind == "intent": continue
                data += f"\n\n- {kind}: " + elem[kind]
                data += "\n  examples: |"
                if len(elem["examples"][0]) > 0:
                    # Add examples for intents or synonyms
                    for example in elem["examples"][0]:
                        if not isinstance(example, str): 
                            continue
                        example = re.sub(' +', ' ', example)
                        data += "\n    - " + clean_text(example).strip() #re.sub(r'[^a-zA-Z0-9.,\+\-!?()#\'"\s\n\t:|&äöüßÄÖÜéèêñçÅØŠŽ\p{L}\]\[\_]+', '', example).strip()
                else:
                    data += "[]"

    # Write the processed data to a YAML file
    file_path = bots_path + bot + nlu_path if name is None else bots_path + bot + nlu_path[:-4] + f"/{name}.yml"
    if name is not None: Path(bots_path + bot + nlu_path[:-4]).mkdir(parents=True, exist_ok=True)
    with open(file_path, 'w') as outfile:
        outfile.write(data)
        #outfile.write(clean_text(data))#re.sub(r'[^a-zA-Z0-9.\+,\-!?()#\'"\s\n\t:|&äöüßÄÖÜéèêñçÅØŠŽ\p{L}\]\[\_]+', '', data))

    logging.info("Write NLU yaml Done!")

def write_rules_yaml(bot, rules):
    """
    Writes the rules data to a YAML file.

    :param bot: The name of the bot.
    :type bot: str
    :param rules: The rules data to write.
    :type rules: dict
    """

    with open(bots_path + bot + rules_path, 'w') as outfile:
        outfile.write(yaml.dump(rules, allow_unicode=True, sort_keys=False).encode("utf-8").decode("ascii", "ignore"))
    logging.info("Write rules yaml Done!")

def write_domain_yaml(bot, domain):
    """
    Writes the domain data to a YAML file.

    :param bot: The name of the bot.
    :type bot: str
    :param domain: The domain data to write.
    :type domain: dict
    """
    with open(bots_path + bot + domain_path, 'w') as outfile:
        outfile.write(yaml.dump(domain, allow_unicode=True, sort_keys=False).encode("utf-8").decode("ascii", "ignore"))
    logging.info("Write domain yaml Done!")

def write_domain_rules_nlu(bot, intents, action=None, entities=[], synonyms=[], nlu_file_name=None):
    """
    Merges and writes the domain, rules, and NLU data for the specified bot.

    :param bot: The name of the bot.
    :type bot: str
    :param intents: The intents data to write.
    :type intents: dict
    :param action: Optional action to include in the rules.
    :type action: str, optional
    :param entities: List of entities to include in the domain.
    :type entities: list, optional
    :param synonyms: List of synonyms to include in the NLU.
    :type synonyms: list, optional
    :param nlu_file_name: Optional name for the NLU file.
    :type nlu_file_name: str, optional
    """
    # Retrieve the templates for the bot
    domain, rules, nlu = get_templates(bot)

    # Extend the domain with new intents and entities
    domain["intents"].extend(list(intents))
    domain["entities"].extend(entities)

    # Add new intents to the NLU data
    for intent in intents:
        if len(intents[intent]) < 1: continue
        nlu["nlu"].append({
            "intent": intent,
            "examples": [intents[intent]]
        })

    # Add synonyms to the NLU data
    if len(synonyms) > 0:
        nlu["nlu"].extend(synonyms)

    # Add new rules if an action is specified
    if action is not None:
        for intent in intents:
            rules["rules"].append(
                {
                    "rule": intent.replace("_", " ").title(),
                    "steps": [
                        {"intent": intent},
                        {"action": action}
                    ]
                }
            )
        write_rules_yaml(bot, rules)
    
    # Write the NLU and domain data to YAML files
    write_nlu_yaml(bot, nlu, nlu_file_name)
    write_domain_yaml(bot, domain)
