"""Check the legacy gateway dispatch in the assembled workspace."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from bots.chatu.actions.actions import ActionReact
from training_data import training_data


class LegacyRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, corpora = training_data()
        gateway = corpora["chatu"]
        cls.specialist = next(bot for bot in corpora if bot in gateway)
        cls.commands = sorted(label for label, texts in gateway.items() if texts and label not in corpora)

    def run_action(self, args):
        with patch("bots.chatu.actions.actions.Arguments", return_value=args):
            return ActionReact().run(Mock(), Mock(), {})

    def test_explicitly_addressed_bot_receives_the_turn(self):
        args = SimpleNamespace(
            bot=self.specialist, confidence=0.4, directly_addressed=True,
            multiple_possible_bots=Mock(), let_module_answer=Mock(),
            end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        args.let_module_answer.assert_called_once_with()
        args.multiple_possible_bots.assert_not_called()

    def test_master_command_dispatches_without_a_specialist(self):
        label = self.commands[0]
        command = Mock()
        args = SimpleNamespace(
            bot="chatu", intent=label, explicit_command=True, confidence=0.4,
            master_functions={label: command}, end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        command.assert_called_once_with()

    def test_highest_ranked_master_command_is_used(self):
        first, second = self.commands[:2]
        lower, higher = Mock(), Mock()
        args = SimpleNamespace(
            bot="chatu", intent=self.specialist, explicit_command=False, confidence=0.4,
            master_functions={first: lower, second: higher},
            ranking=pd.Series([0.7, 0.6, 0.5], index=[self.specialist, second, first]),
            end=Mock(return_value=[]),
        )

        self.assertEqual(self.run_action(args), [])
        higher.assert_called_once_with()
        lower.assert_not_called()
