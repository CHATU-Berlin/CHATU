"""Rasa actions owned by CHATU."""

from typing import Any, Text, Dict, List
from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from ..action_logic import Arguments
#from rasa.core.events import Restarted


class ActionReact(Action):

    def name(self) -> Text:
        return "action_react"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: Dict[Text, Any]) -> List[Dict[Text, Any]]:
        args = Arguments(tracker, dispatcher, domain)
        if args.bot != "chatu":
            # Je nachdem was der Intent war kann dann entsprechend auf den Bot reagiert werden.
            # Der Intent sollte immer so heißen wie der Bot und der Ordner, dann können wir den Port leicht aus ports.csv auslesen.
            if args.confidence == 1 or args.directly_addressed or not args.multiple_possible_bots(): args.let_module_answer()
            return args.end()
        # get highest of non-bot intents
        if args.intent in args.master_functions and (args.explicit_command or args.confidence == 1):
            args.master_functions[args.intent]()
        else:
            controls = args.ranking[args.ranking.index.isin(args.master_functions)]
            if controls.empty:
                args.utter_template("empty")
            else:
                args.master_functions[controls.index[0]]()
        return args.end()


class ActionRestart(Action):

    def name(self) -> Text:
      return "action_restart"

    async def run(self, dispatcher, tracker: Tracker, domain: Dict[Text, Any]) -> List[Dict[Text, Any]]:

        # send restart event to all other bots
        args = Arguments(tracker, dispatcher, domain)
        args.reset()

        #return [Restarted()]
        return []


__all__ = ('ActionReact', 'ActionRestart')
