from __future__ import annotations

import json
import pandas as pd
import difflib
from rasa_sdk.events import SlotSet

from .config import Config
from .logging import Logger
from .templates import get_responses_path


def get_closest_match(input, possible_values):
    """Fuzzy string matching utility."""
    letters = ''.join(filter(str.isalpha, input)).lower() if input else ""
    close_matches = difflib.get_close_matches(letters, possible_values)
    if len(close_matches) > 0:
        return close_matches[0]
    else:
        return None


def safe_json_value(v):
    """Safely convert value to JSON string format."""
    return json.dumps(v)[1:-1] if isinstance(v, str) else str(v)


class ActionLogicBase:

    def _init_common(self, tracker, dispatcher, domain, bot_name: str):
        """Initialize common attributes shared across all bots."""
        self.tracker = tracker
        self.dispatcher = dispatcher
        self.domain = domain
        self.bot_name = bot_name
        
        # Logging and config
        self.logging = Logger(self, bot_name)
        self.config = Config(bot_name=bot_name)
        
        # Load responses
        self.responses = pd.read_csv(get_responses_path(bot_name), index_col="name").to_dict('index')
        
        # Extract from tracker
        self.intent = self.tracker.latest_message["intent"]["name"]
        self.message = self.tracker.latest_message["text"]
        self.confidence = self.tracker.latest_message["intent"]["confidence"]
        self.sender_id = self.tracker.sender_id
        self.ranking = pd.DataFrame(tracker.latest_message["intent_ranking"]).set_index('name')
        self.entities = pd.DataFrame(tracker.latest_message["entities"])
        
        # Language extraction
        self.language = self.extract_language(tracker.get_slot('language'))
        
        # Data slot handling
        data_slot = tracker.get_slot('data')
        if data_slot is None or data_slot == "null":
            self.data = {}
        else:
            self.data = data_slot
        
        # Returns list for slot events
        self.returns = []
        
        # Log initial message
        self.logging.info(f"Message: {self.message}")
        self.logging.info(f"NLU-Result: {self.intent} ({self.confidence})")
        if not self.entities.empty:
            self.logging.info(self.entities)

    def extract_language(self, mentioned_language):
        """Extract and normalize language from slot value."""
        match = get_closest_match(mentioned_language, ["deutsch", "english"])
        return "deutsch" if match is None else match

    def get_template(self, type: str, input: str = ""):
        """Get template from responses dict, replace placeholders, handle language."""
        if type not in self.responses:
            self.logging.warning(f"{type}: response not defined")
            if "empty" in self.responses:
                return self.responses["empty"][self.language]
            return ""
        response = self.responses[type][self.language]
        if input:
            response = response.replace("{}", str(input), 1)
        return response.replace("\\n", "\n")

    from typing import Optional, List
    def utter_template(self, type: str, input: str = "", buttons: Optional[list] = None):
        """Get template and utter it."""
        template = self.get_template(type, input)
        self.utter(template, buttons or [])

    def utter(self, text, buttons=None):
        """Basic dispatcher.utter_message wrapper."""
        if buttons is None:
            buttons = []
        self.dispatcher.utter_message(str(text), buttons=buttons)

    def utter_with_results_table(self, text, buttons=None, results_table=None, dialog_state=None):
        """Utter with custom results_table and dialog_state."""
        if buttons is None:
            buttons = []
        custom = {}
        if results_table is not None:
            custom["results_table"] = results_table
        if dialog_state is not None:
            custom["dialog_state"] = dialog_state
        if custom:
            self.dispatcher.utter_message(str(text), buttons=buttons, custom=custom)
        else:
            self.utter(text, buttons)

    def set_slot(self, slot, value):
        """Append SlotSet event to returns list."""
        self.returns.append(SlotSet(slot, value))

    def end(self):
        """Default end method - set data slot and return returns list."""
        self.set_slot("data", self.data)
        return self.returns



