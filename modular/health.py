"""Run hourly checks for the active modular services."""

import argparse
import logging
import os

import stack
from chatu_lib.commands import server_health_check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bots = stack.configured_bots(stack.port_table())
    if args.dry_run:
        print("\n".join(bot["id"] for bot in bots))
        return

    os.chdir(stack.STATE)
    sessions = stack.managed_sessions()
    for bot in bots:
        if sessions.get(bot["id"]) == "bot":
            server_health_check(bot["id"], update_status=False)


if __name__ == "__main__":
    main()
