# main.py
import argparse
import logging
import importlib
from pathlib import Path

import pandas as pd

try:
    from .chatu_lib.config import Config  # when run as module: python -m chatu.main
except Exception:
    try:
        from chatu.chatu_lib.config import Config  # fallback when cwd is repo root
    except Exception:
        from chatu_lib.config import Config  # last resort if PYTHONPATH includes chatu/

logging.basicConfig(format='%(asctime)s;%(levelname)s - %(message)s', level=logging.INFO, datefmt='%Y-%m-%d %H:%M:%S')


def load_bot_manager(bot: str):
    # Try to import sibling bot package '<bot>.manager:BotManager'
    # Special case: chatu bot is at chatu.bot.manager, not chatu.manager
    if bot == "chatu":
        module_name = "chatu.bot.manager"
    else:
        module_name = f"{bot}.manager"
    try:
        module = importlib.import_module(module_name)
        return getattr(module, "BotManager")
    except Exception as e:
        raise ImportError(f"Could not import manager for bot '{bot}': {e}")


def main():
    # Load bots list from config instead of ports.csv
    bots_list = Config().get("bots") or []
    bots = {bot: {} for bot in bots_list}

    parser = argparse.ArgumentParser(
        prog='Chatu-Manager',
        description="What do you want to do?",
        epilog="Choose a valid bot and at least one valid action!",
    )

    parser.add_argument('bot', type=str, choices=list(bots), help='Which bot are you working on?')
    parser.add_argument('-i', '--initial_setup', action='store_true', help='Initial setup (templates) for the bot')
    parser.add_argument('-s', '--scrape', action='store_true', help='Scrape data for the bot')
    parser.add_argument('-g', '--generate', action='store_true', help='Regenerate training data')
    parser.add_argument('-t', '--train', action='store_true', help='Retrain the model')
    parser.add_argument('-r', '--restart', action='store_true', help='Restart the tmux session model')
    parser.add_argument('-c', '--check', action='store_true', help='Check if the model is running correctly')
    parser.add_argument('--check_server', type=str, default=None, help='Which server to check: rasa|action')
    args = parser.parse_args()

    if not (args.initial_setup or args.scrape or args.generate or args.train or args.restart or args.check):
        parser.print_help()
        return

    BotManager = load_bot_manager(args.bot)
    manager = BotManager(args.bot)
    manager.dispatch(
        initial_setup=args.initial_setup,
        scrape=args.scrape,
        generate=args.generate,
        train=args.train,
        restart=args.restart,
        check=args.check,
        check_server=args.check_server,
    )


if __name__ == "__main__":
    main()
