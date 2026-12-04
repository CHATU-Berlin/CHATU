"""Build the gateway's routing training data."""

import os

import pandas as pd
import regex as re
import yaml

from modules.rasa_setup import bots_path, nlu_path, write_domain_rules_nlu
from modules.manager_base import ManagerBase


class BotManager(ManagerBase):
    def generate(self):
        """
        Generates master data for the 'chatu' bot by merging data from multiple sub-bots.
        """
        master_subbots = [bot for bot, row in self.services.items()
                          if row['direct'] == '1' and bot != self.bot_name]

        intents = {}

        # Process each sub-bot
        for bot in master_subbots:
            file_names = []
            potential_files = [bots_path + bot + nlu_path]
            nlu_dir = bots_path + bot + nlu_path[:-4]
            if os.path.isdir(nlu_dir):
                yaml_files = [file for file in os.listdir(nlu_dir) if file.endswith(('.yaml', '.yml'))]
                for file_path in yaml_files:
                    potential_files.append(os.path.join(nlu_dir, file_path))
            for file_name in potential_files:
                if os.path.isfile(file_name):
                    file_names.append(file_name)
            examples_list = []
            for file_name in file_names:
                # Skip generated rasa files
                if "generated" in file_name: continue
                with open(file_name, "r") as file:
                    try:
                        # Extract examples from the NLU YAML files
                        examples = pd.DataFrame.from_dict(yaml.safe_load(file)["nlu"])["examples"]
                        examples = examples[examples != ""]
                        examples = "\n".join(examples).replace("\n\n", "\n")
                        examples = examples[2:-1].split("\n- ")
                        examples_list.append(examples)
                    except yaml.YAMLError as exc:
                        print(exc)
            if len(examples_list) < 1:
                examples_list = [["<remove>"]]
            clean_examples = []
            for examples in examples_list:
                for example in examples:
                    if "](" in example:
                        example = "".join(example.replace("](", ")").split(")")[::2]).replace("[", "")
                    # Remove ' or " at the beginning and end of the string
                    example = re.sub(r"^[\'\"]|[\'\"]$", "", example)
                    # Reduce all multiple ' to one ' inside the string
                    example = re.sub(r"\'{2,}", "'", example)

                    clean_examples.append(example)

            intents[bot] = clean_examples

        # Write the merged data to the domain, rules, and NLU YAML files
        write_domain_rules_nlu(self.bot_name, intents, "action_react", nlu_file_name="modules")
