"""Check the legacy gateway dispatch in the assembled workspace."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from bots.chatu.actions.actions import ActionReact


class LegacyRoutingTests(unittest.TestCase):
    def run_action(self, args):
        with patch("bots.chatu.actions.actions.Arguments", return_value=args):
            return ActionReact().run(Mock(), Mock(), {})

    def test_explicitly_addressed_bot_receives_the_turn(self):
        args = SimpleNamespace(
            bot="sekretariat", confidence=0.4, directly_addressed=True,
            multiple_possible_bots=Mock(), let_module_answer=Mock(),
            end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        args.let_module_answer.assert_called_once_with()
        args.multiple_possible_bots.assert_not_called()

    def test_master_command_dispatches_without_a_specialist(self):
        help_command = Mock()
        args = SimpleNamespace(
            bot="chatu", intent="help", explicit_command=True, confidence=0.4,
            master_functions={"help": help_command}, end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        help_command.assert_called_once_with()

    def test_highest_ranked_master_command_is_used(self):
        help_command, who_command = Mock(), Mock()
        args = SimpleNamespace(
            bot="chatu", intent="unknown", explicit_command=False, confidence=0.4,
            master_functions={"help": help_command, "who": who_command},
            ranking=pd.Series([0.7, 0.6, 0.5], index=["unknown", "who", "help"]),
            end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        who_command.assert_called_once_with()
        help_command.assert_not_called()
