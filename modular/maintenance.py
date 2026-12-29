"""Run the configured maintenance jobs against the active modular stack."""

import argparse
from contextlib import nullcontext
import logging
from pathlib import Path
import shlex
import subprocess
import time
from urllib.error import URLError

import stack
from chatu_lib.config import Config
from chatu_lib.manager_base import TRAINING_REPORT_ENV, training_report


def wait_for_rasa(bot, delay=3, timeout=360):
    deadline = time.monotonic() + timeout
    services = stack.selected_bots([bot], by_owner=True)
    while time.monotonic() < deadline:
        try:
            if all(stack.endpoint_status(service["rasa_port"], "status") for service in services):
                return
        except (URLError, OSError):
            pass
        time.sleep(delay)
    raise RuntimeError(f"Rasa did not become ready after the scheduled restart of {bot}")


def wait_for_session(bot, delay=3, timeout=360):
    if stack.managed_sessions().get(bot) == "bot":
        return
    logging.info("Waiting for the %s tmux session", bot)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(delay)
        if stack.managed_sessions().get(bot) == "bot":
            return
    raise RuntimeError(f"The {bot} tmux session was unavailable for {timeout} seconds")


def run(schedule, *, dry_run=False):
    python, env = stack.environment()
    config = stack.config_from(stack.STATE)
    scraper = Path(config["conda_path"]).parents[2] / "envs/scraper/bin/python"
    if not scraper.is_file():
        raise FileNotFoundError(scraper)

    main = str(stack.CHATU / "main.py")
    output = subprocess.check_output([python, main, "--schedule", schedule], env=env, text=True)
    jobs = [line.split("\t") for line in output.splitlines() if line]
    if dry_run:
        for operation, bot, _ in jobs:
            args = ["--scrape"] if operation == "scrape" else ["--generate", "--train", "--restart"]
            print(shlex.join([str(scraper), main, bot, *args]))
        return

    if schedule == "weekly":
        config = Config(stack.STATE / "config.json", stack.STATE / "config_local.json")
        summary = training_report(stack.STATE, "Weekly model training", config)
    else:
        summary = nullcontext(None)
    with summary as report:
        if report is not None:
            env[TRAINING_REPORT_ENV] = str(report.path)
        for operation, bot, log_name in jobs:
            wait_for_session(bot)
            log_path = stack.STATE / "process-logs" / log_name
            logging.info("Starting %s for %s. Output in %s", operation, bot, log_path)
            args = ["--scrape"] if operation == "scrape" else ["--generate", "--train", "--restart"]
            with log_path.open("a", encoding="utf-8") as log:
                subprocess.run([str(scraper), main, bot, *args], env=env, cwd=stack.STATE,
                               stdout=log, stderr=subprocess.STDOUT, check=True)
            if operation == "train":
                wait_for_rasa(bot)
            logging.info("Finished %s for %s", operation, bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schedule", choices=("daily", "weekly"))
    parser.add_argument("--dry-run", action="store_true", help="Print jobs without scraping or training")
    options = parser.parse_args()
    run(options.schedule, dry_run=options.dry_run)
