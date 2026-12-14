"""Dispatch bot lifecycle operations using the composed ports.csv registry."""

import argparse
import logging
import os
from pathlib import Path
import sys


def main():
    workspace = Path(__file__).resolve().parents[1] / ".runtime"
    if not workspace.is_dir():
        raise SystemExit(f"Run CHATU/modular/stack.py prepare before using {Path(__file__).name}")
    os.chdir(workspace)
    sys.path.insert(0, str(workspace))

    from modules.config import Config
    from modules.manager_base import ModelValidationError, load_bot_manager
    from modules.service_ports import read_service_ports

    logging.basicConfig(format="%(asctime)s;%(levelname)s - %(message)s", level=logging.INFO,
                        datefmt="%Y-%m-%d %H:%M:%S")
    config = Config()
    services = read_service_ports(Path(config.get("ports_file", "ports.csv")))
    parser = argparse.ArgumentParser(prog="Chatu-Manager")
    parser.add_argument("bot", nargs="?", choices=list(services))
    parser.add_argument("--list-managers", action="store_true", help="List independent lifecycle owners")
    parser.add_argument("--schedule", choices=("daily", "weekly"), help="List configured maintenance jobs")
    for short, option in (
        ("i", "initial_setup"), ("s", "scrape"), ("g", "generate"), ("t", "train"),
        ("r", "restart"), ("c", "check"), ("f", "find"),
    ):
        parser.add_argument(f"-{short}", f"--{option}", action="store_true")
    parser.add_argument("-cv", "--config_value")
    parser.add_argument("--check_server", choices=("rasa", "action", "all"))
    args = vars(parser.parse_args())
    bot, config_value = args.pop("bot"), args.pop("config_value")
    schedule = args.pop("schedule")
    if args.pop("list_managers"):
        print("\n".join(bot_id for bot_id, row in services.items() if not row.get("managed_by")))
        return
    if schedule:
        for bot_id, row in services.items():
            if row.get("daily_scrape") == "1":
                print(f"scrape\t{bot_id}\tscraper_python.log")
        if schedule == "weekly":
            training = [(int(row["weekly_order"]), bot_id, row["weekly_log"])
                        for bot_id, row in services.items() if row.get("weekly_order")]
            for _, bot_id, log in sorted(training):
                print(f"train\t{bot_id}\t{log}")
        return
    requested = any(args[key] for key in args if key != "check_server")
    if requested and bot is None:
        parser.error("Choose a bot for lifecycle operations")
    if config_value:
        print(config.get(config_value))
    if requested:
        try:
            load_bot_manager(bot, services=services).dispatch(**args)
        except ModelValidationError as error:
            logging.error("%s", error)
            return 1
    elif not config_value:
        parser.print_help()


if __name__ == "__main__":
    sys.exit(main())
