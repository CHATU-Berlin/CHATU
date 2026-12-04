"""
This script provides automation tasks for training, managing, and interacting with Rasa chatbots.
It includes functions to train, restart, check, remove outdated models, and set up bots within a multi-environment setup.
Each function is designed to be executed with specific environment configurations and relies on external
files like configuration JSONs and CSVs for ports and settings.

Dependencies:
    - pandas: For handling CSV operations.
    - requests: For HTTP requests to check bot responses.
    - json: For parsing JSON files.
    - subprocess, os, shutil: For system-level operations like file manipulation and process management.

Typical usage example:
    train('chatbot_name')
    restart('chatbot_name')
    check('chatbot_name')
    remove_latest_model('chatbot_name')
    setup('chatbot_name')
"""

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging
import os
import shutil
import smtplib
import subprocess
import pandas as pd
import requests

from .config import Config

def _nvidia_device_present() -> bool:
    # Heuristic: if we have an NVIDIA device node, we can try GPU.
    if os.path.exists("/dev/nvidia0") or os.path.exists("/dev/nvidiactl"):
        return True
    # Fallback: nvidia-smi exists and runs.
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True)
        return r.returncode == 0 and ("GPU" in (r.stdout or ""))
    except Exception:
        return False


def _cuda_visible_devices_for_bot(bots: dict, bot: str, *, preferred_gpu_index: int) -> str:
    """
    Decide whether to expose an NVIDIA GPU to a bot process.

    Policy:
    - Only enable GPU when ports.csv requests it (gpu > 0)
    - AND the current host appears to have an NVIDIA device available.
    """
    gpu_requested = False
    try:
        gpu_val = bots.get(bot, {}).get("gpu")
        if gpu_val is not None and not pd.isna(gpu_val):
            gpu_requested = int(gpu_val) > 0
    except Exception:
        gpu_requested = False

    if not gpu_requested:
        return ""
    if not _nvidia_device_present():
        return ""
    return str(preferred_gpu_index)



def train(bot):
    from .manager_base import load_bot_manager
    return load_bot_manager(bot).train()

def restart(bot):
    from .manager_base import load_bot_manager
    return load_bot_manager(bot).restart()

def server_health_check(bot, delete_and_restart=False, manager=None):
    """
    Health check on rasa and action server.
    Update ports file with health status.
    Options:
    - Status 0 (everything is healthy)
    - Status 1 (rasa server offline)
    - Status 2 (action server offline)
    - Status 3 (both servers offline)

    :param bot: Name of the bot to train.
    :type bot: str
    """
    import time
    logging.info(f"Checking on {bot.title()} Rasa and Action Servers.")
    status = 0
    check_server = manager.check if manager else lambda server='rasa': check(bot, server)
    check_successful = check_server()
    if not check_successful:
        logging.info("Check failed, rasa server is not online.")
        logging.info("Waiting for 60 seconds to check on the rasa server again.")
        time.sleep(60)
        logging.info("Second try.")
        if not check_server():
            logging.info("Check failed, rasa server is not online.")
            if delete_and_restart:
                logging.info("Remove newest model and restart the old model.")
                remove_latest_model(bot)
                manager.restart() if manager else restart(bot)
                logging.info("Wait for 60 seconds to check on the old model.")
                time.sleep(60)
                logging.info(f"Model status: {check_server()}")
            else:
                logging.info("Waiting for 60 seconds to check on the rasa server.")
                time.sleep(60)
                logging.info("Third try.")
                if not check_server():
                    logging.info("Check failed, model is offline. Changing status to offline.")
                    status = 1
                else:
                    logging.info("Check successful, rasa server is online.")
        else:
            logging.info("Check successful, rasa server is online.")

    logging.info(f"Checking on {bot} action server.")
    if check_server("action"):
        logging.info("Check successful, action server is online.")
    else:
        logging.info("Check failed, action server is not online.")
        logging.info("Waiting for 60 seconds to check on the action server again.")
        time.sleep(60)
        logging.info("Second try.")
        if check_server("action"):
            logging.info("Check successful, action server is online.")
        else:
            logging.info("Check unsuccessful, action server is offline. Changing status to offline.")
            status += 2
            # Update local ports.csv with server status

    ports = pd.read_csv(Config().get("ports_file"))
    ports.loc[ports["bot"] == bot, "status"] = int(status)
    ports['status'] = pd.to_numeric(ports['status'])
    ports.to_csv(Config().get("ports_file"), index=False)
    send_health_warning(bot, status)

def send_health_warning(bot, status):
    """
    Send warning after health check on rasa and action server.
    Options:
    - Status 0 (everything is healthy)
    - Status 1 (rasa server offline)
    - Status 2 (action server offline)
    - Status 3 (both servers offline)

    :param status: status
    :type status: int
    """

    if status < 1: return
    # Allow overriding recipients for safe testing (e.g. local debug mailbox).
    # Supports either config key `health_warning_emails` (list or comma-separated string)
    # or env var `CHATU_HEALTH_WARNING_EMAILS` (comma-separated).
    to_email = Config().get("health_warning_emails")
    env_override = os.getenv("CHATU_HEALTH_WARNING_EMAILS")
    if env_override:
        to_email = env_override
    if isinstance(to_email, str):
        to_email = [e.strip() for e in to_email.split(",") if e.strip()]
    if not isinstance(to_email, list) or len(to_email) == 0:
        to_email = ["p.goerzig@tu-berlin.de", "stefan.hillmann@tu-berlin.de", "adnan.ahmad@tu-berlin.de"]

    status_meaning = ["everything is healthy", "rasa server offline", "action server offline", "rasa & action servers offline"]
    status_window = [None, "rasa", "action", "<rasa/action>"]

    subject = f"Warning: {bot.upper()} {status_meaning[status]}"

    logging.info(f'Sending health warning "{subject}" to: {to_email}')

    body = (
            f"The {bot.upper()} bot is has a problem: {status_meaning[status]}\n"
            f"Instruction to fix this:\n"
            f"1. Go into the tmux session: tmux attach -t {bot}:{status_window[status]}\n"
            f"2. Check for errors\n"
            f"3. If the server is offline, try to restart it\n"
            f"4. If the error persists, fix it or notify the responsible person\n"
        )
    send_email(subject, body, to_email)

def check(bot, server="rasa", ports=None):
    """
    Checks if the specified bot is running correctly by sending a test message and expecting a response.

    Verifies the intent recognition of a simple test message. Logs and returns the result.

    :param bot: Name of the bot to check.
    :type bot: str
    :param server: Name of the model to check (rasa or action).
    :type server: str
    :return: Boolean indicating if the check passed or failed.
    """
    logging.info(f"Start Check {bot.title()} {server.title()} Server")

    if server not in ["rasa", "action"]: return None
    # Avoid cron jobs hanging forever on half-open HTTP connections.
    # Keep this conservative; health checks should fail fast.
    http_timeout_s = 10

    if ports is None:
        from .service_ports import read_service_ports
        from pathlib import Path
        ports = read_service_ports(Path(Config().get("ports_file")))[bot]

    if server == "rasa":
        url = f'http://localhost:{ports["rasa_port"]}/model/parse'
        data = {"text": "test"}
        try:
            resp = requests.post(
                url,
                json=data,
                headers={'content-type': 'application/json'},
                timeout=http_timeout_s,
            )
            resp.raise_for_status()
            r = resp.json()
            intent = r.get("intent", {})
            name = intent.get("name")
            conf = intent.get("confidence", 0)

            if name is None or name == "" or conf == 0:
                raise Exception(f"Invalid intent returned: {intent}")

            logging.info(f"Rasa response healthy: {r}")
        except Exception as e:
            logging.info(f"The communication with rasa server of {bot} bot failed: {e}")
            return False

    elif server == "action":
        # Check additional server actions if specified.
        if ports["action_port"] is not None:
            try:
                resp = requests.get(
                    f"http://localhost:{ports['action_port']}/health",
                    timeout=http_timeout_s,
                )
                resp.raise_for_status()
                r = resp.json()
                # Raise an exception if health status is not okay.
                logging.info(f"Response: {r}")
                if "status" not in r or r["status"] != "ok":
                    raise Exception("Action server status not ok.")
            except Exception as e:
                logging.info(f"The communication with action server of {bot} bot failed: {e}")
                return False
        else:
            logging.info(f"{bot.title()} has no action server.")
            return True

    logging.info(f"Check {bot.title()} {server.title()} Done!")
    return True

def remove_latest_model(bot):
    """
    Removes the latest model of the specified bot by moving it to a 'models_broken' directory.

    Useful for quickly discarding a model that is found to be performing poorly or causing issues.

    :param bot: Name of the bot whose latest model is to be removed.
    :type bot: str
    :return: Boolean indicating if the removal was successful.
    """
    logging.info(f"Start Removing Latest Model {bot.title()}!")

    # Path to the models directory and the directory for broken models.
    model_directory = os.path.join(os.getcwd(), "bots", bot, "models")
    broken_model_directory = os.path.join(os.getcwd(), "bots", bot, "models_broken/")

    # List all model files ending with '.tar.gz' and sort them.
    model_files = [f for f in os.listdir(model_directory) if f.endswith('.tar.gz')]
    model_files.sort()

    # Check and print list of models for debugging.
    print(os.listdir(model_directory))
    print(model_directory, model_files)
    if not model_files:
        logging.warning(f"No {bot} models found.")
        return False

    # Move the latest model file to the broken models directory.
    model_path = os.path.join(model_directory, model_files[-1])
    try:
        if not os.path.exists(broken_model_directory):
            os.makedirs(broken_model_directory)
        shutil.move(model_path, broken_model_directory)
        logging.info(f"Successfully moved {model_files[-1]} to {broken_model_directory}.")
    except Exception as e:
        logging.warning(f"Error moving model: {e}")

    logging.info(f"Removing Latest Model {bot.title()} Done!")
    return True

def setup(bot):
    from .manager_base import load_bot_manager
    return load_bot_manager(bot).initial_setup()

def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}


def send_email(subject, body, to_email, from_email=None, from_password=None):
    """
    Send an email via SMTP.

    SMTP settings can be overridden for testing via config/env:
    - server: config `smtp_server` or env `CHATU_SMTP_SERVER`
    - port: config `smtp_port` or env `CHATU_SMTP_PORT`
    - TLS:  config `smtp_starttls` or env `CHATU_SMTP_STARTTLS` (default true)
    - auth: config `smtp_username`/`smtp_password` or env `CHATU_SMTP_USERNAME`/`CHATU_SMTP_PASSWORD`
    - from: config `smtp_from_email` or env `CHATU_SMTP_FROM_EMAIL`
    - dry-run: env `CHATU_EMAIL_DRY_RUN` (log only, do not connect)
    """
    cfg = Config()
    if _env_bool("CHATU_EMAIL_DRY_RUN", False):
        logging.info('Email dry-run enabled; would send subject="%s" to=%s', subject, to_email)
        return True

    # Email settings (allow local SMTP for test)
    smtp_server = os.getenv("CHATU_SMTP_SERVER") or cfg.get("smtp_server") or "mail.tu-berlin.de"
    smtp_port_raw = os.getenv("CHATU_SMTP_PORT") or cfg.get("smtp_port") or 587
    try:
        smtp_port = int(smtp_port_raw)
    except Exception:
        smtp_port = 587

    starttls_cfg = cfg.get("smtp_starttls")
    starttls = _env_bool("CHATU_SMTP_STARTTLS", True if starttls_cfg is None else bool(starttls_cfg))

    smtp_username = os.getenv("CHATU_SMTP_USERNAME") or cfg.get("smtp_username")
    smtp_password = os.getenv("CHATU_SMTP_PASSWORD") or cfg.get("smtp_password")

    from_email = (
        from_email
        or os.getenv("CHATU_SMTP_FROM_EMAIL")
        or cfg.get("smtp_from_email")
        or "svc-qutumail@tu-berlin.de"
    )
    # Backwards-compatible fallback: keep existing default behavior if nothing configured.
    from_password = from_password or smtp_password or os.getenv("CHATU_SMTP_FROM_PASSWORD") or "t-!Z+mcM-p2b3Nnm.ghw,"

    # Setup the MIME
    message = MIMEMultipart()
    message['From'] = from_email
    message['To'] = ", ".join(to_email)
    message['Subject'] = "[CHATU] "+subject
    message.attach(MIMEText(body, 'plain'))

    # Start SMTP session (with timeout so we don't hang in cron)
    session = None
    try:
        session = smtplib.SMTP(smtp_server, smtp_port, timeout=15)
        # Identify server capabilities early (needed to decide auth support).
        session.ehlo()
        if starttls:
            # secure our email with tls encryption
            session.starttls()
            # re-identify ourselves as an encrypted connection
            session.ehlo()

        # Only attempt auth when username/password are available, or when using the legacy default.
        if _env_bool("CHATU_SMTP_AUTH", True):
            auth_supported = False
            try:
                auth_supported = session.has_extn("auth")
            except Exception:
                auth_supported = False

            if (smtp_username and smtp_password) and auth_supported:
                session.login(smtp_username, smtp_password)
            elif from_password and auth_supported:
                # Legacy: TU SMTP login uses the sender address as username.
                session.login(from_email, from_password)
        text = message.as_string()
        session.sendmail(from_email, to_email, text)
        logging.info('Mail Sent Successfully')
        return True
    except Exception:
        logging.exception("Failed sending email via SMTP.")
        return False
    finally:
        try:
            if session is not None:
                session.quit()
        except Exception:
            # Best-effort cleanup; don't mask the original failure.
            pass

def search_missing_links(bot):
    from .manager_base import load_bot_manager
    return load_bot_manager(bot).find()
    #else:
    #    subject = "No missing links detected " + date_today
    #    body = f"No missing links found. "
    #    send_email(subject, body, to_email)
