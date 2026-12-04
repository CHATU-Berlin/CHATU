import logging
import json
from datetime import datetime
import os
from pathlib import Path
import pandas as pd
from .encryptor import MessageIDEncryptor
from .config import Config
from .log_db import LogDatabase, timestamp_to_date
import re


class Logger:

    def __init__(self, msg_args=None, bot_name="root"):
        """Creates a logger with a unique name (only once per server)."""

        self.config = Config()

        self.bot_name = bot_name
        self.msg_args = msg_args
        self.user_id = self.msg_args.tracker.sender_id if msg_args is not None else 0
        self.debug_mode, self.experiment_mode, self.participant_id = self.check_debug_experiment_mode()
        self.log_parent_dir = self.get_log_parent_dir()
        self.log_dir = self.get_log_dir()
        self.system_log_file = self.get_log_file(log_type="system")
        self.sys_logging = self.create_system_logger()
        self.update_system_log_file()

        self._db = None
        self._db_dir = None

    @property
    def db(self):
        """Open the shared experiment database or the regular dialog database."""
        db_dir = self.experiment_dir if self.experiment_mode else self.log_parent_dir
        if self._db is None or self._db_dir != db_dir:
            self._db = LogDatabase(db_dir, experiment=self.experiment_mode)
            self._db_dir = db_dir
        return self._db

    def get_log_file(self, timestamp=None, log_type=None):
        """type (str) should be 'system' or 'dialog'"""
        log_dir = self.log_dir if timestamp is None else self.get_log_dir(timestamp)
        file_type = "csv" if log_type != "system" else "log"
        return os.path.join(log_dir, f"{self.user_id}.{file_type}")

    def get_log_dir(self, timestamp=None):

        date = datetime.now() if timestamp is None else datetime.fromtimestamp(timestamp)

        year, month, day = date.strftime("%Y-%m-%d").split("-")
        log_dir = os.path.join(self.log_parent_dir, year, month, day)
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        return log_dir

    def get_log_parent_dir(self):
        """Choose the directory for text logs and participant-level exports."""
        log_parent_dir = self.config.get("logging_dir")
        if self.experiment_mode:
            self.experiment_dir = os.path.join(
                self.config.get("experiment_logging_dir"), self.config.get("experiment_password"))
            if (not self.participant_id or self.participant_id in (".", "..")
                    or any(char in self.participant_id for char in "/\\\0")):
                self.participant_id = self.config.get("unknown_participant_ID_folder")
            log_parent_dir = os.path.join(self.experiment_dir, self.participant_id)
        os.makedirs(log_parent_dir, exist_ok=True)
        return log_parent_dir

    def check_debug_experiment_mode(self):
        if self.msg_args is None: return False, False, None
        # debug passwords
        password, participant_id = self.msg_args.tracker.get_slot('debug'), None
        if type(password) != str: password = "false"
        if self.config.get("separator")+self.config.get("participant_ID_prefix") in password:
                password, participant_id = password.split(self.config.get("separator")+self.config.get("participant_ID_prefix"))
        debug_mode = True if password in [self.config.get("debug_password"), self.config.get("experiment_password")] and self.config.get("debug") else False
        experiment_mode = False if password != self.config.get("experiment_password") else True
        return debug_mode, experiment_mode, participant_id

    def create_system_logger(self):
        """Returns a separate logger for each user, but with the bot name as the printed name."""
        logger_name = f"{self.bot_name}_User_{self.user_id}"
        if self.experiment_mode:
            logger_name += f"_Experiment_{self.participant_id}"
        self.sys_logging = logging.getLogger(logger_name)
        self.sys_logging.setLevel(logging.DEBUG)
        self.sys_logging.propagate = False

        if not self.sys_logging.handlers:
            # Terminal formatter with color
            terminal_formatter = TerminalFormatter(
                f'\033[2m%(asctime)s\033[0m %(levelname)s \t \033[34m{self.bot_name}\033[0m - %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S'
            )
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(terminal_formatter)
            self.sys_logging.addHandler(stream_handler)

        return self.sys_logging

    def update_system_log_file(self):
        """Dynamically updates the log file without recreating the logger."""

        # Remove existing file handlers
        for handler in self.sys_logging.handlers[:]:
            if isinstance(handler, logging.FileHandler):
                self.sys_logging.removeHandler(handler)
                handler.close()

        # Create new file handler and attach it
        file_handler = logging.FileHandler(self.system_log_file)
        file_handler.setFormatter(FileFormatter(
            f'%(asctime)s %(levelname)s \t {self.bot_name.upper()} - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        ))
        self.sys_logging.addHandler(file_handler)

    def debug(self, message):
        self.sys_logging.debug(message)

    def info(self, message):
        self.sys_logging.info(message)

    def warning(self, message):
        self.sys_logging.warning(message)

    def error(self, message):
        self.sys_logging.error(message)

    def critical(self, message):
        self.sys_logging.critical(message)

    def update_feedback(self, message_id: str, feedback: str, feedback_type: str):
        """
        Args:
            message_id (str): The encrypted message ID.
            feedback (str): The feedback text to insert.
            feedback_type (str): How was the feedback received ("written" or "thumbs").
        """
        new_row = self.update_message_values(message_id, {"feedback": feedback, "feedback_type": feedback_type})
        if new_row is None or new_row.empty or "timestamp" not in new_row.columns:
            logging.warning("Feedback update skipped: unresolved message row.")
            return

    def update_message_values(self, message_id: str, values: dict):
        """
        Decrypts message_id, finds the message in SQLite, and updates the columns.

        Args:
            message_id (str): The encrypted message ID.
            values (dict): The values to update.
        Returns:
            row: the changed df row
        """

        try:
            sender_id, timestamp = MessageIDEncryptor().decrypt(message_id)
            timestamp = float(timestamp)
            if self.user_id != sender_id:
                raise ValueError("Sender id from message_id does not match sender.")
        except Exception as e:
            logging.warning(f"Decryption failed: {e}")
            return None

        try:
            row = self.db.update_message(sender_id, timestamp, values, participant_id=self.participant_id)
            if row is None:
                logging.warning("No matching DB entry found for the timestamp.")
            else:
                logging.info(f"Values successfully updated in {self.db.db_path} {timestamp}")
                return pd.DataFrame([row])
        except Exception as e:
            self.error(f"Error updating dialog log in {self.log_parent_dir}: {e}")
        return None

    def msg_log(self, text, bot=None, ts=None, buttons=None):
        if self.msg_args is None: return None
        if bot is None: bot = self.msg_args.bot
        if buttons is not None and len(buttons) == 0: buttons = None
        if ts is None: ts = datetime.now().timestamp()

        try:
            self.db.insert_message({
                "user_id": str(self.user_id),
                "participant_id": self.participant_id,
                "timestamp": ts,
                "date": timestamp_to_date(ts),
                "device": "",
                "bot": bot,
                "language": self.msg_args.language,
                "feedback": "",
                "feedback_type": "",
                "text": text.replace("\r", "\n").replace("\n", "\\n"),
                "buttons": buttons,
                "intent": self.msg_args.intent,
                "confidence": self.msg_args.confidence,
                "bot_intent": self.msg_args.forwarded_intent,
                "bot_confidence": self.msg_args.forwarded_confidence,
                "debug": self.debug_mode,
            })
        except Exception as e:
            self.error(f"DB dialog log write failed: {e}")
            return None

        return self.get_message_id(ts)

    def get_message_id(self, ts):
        logging.info(f"Encrypt message: {self.user_id} - {ts}")
        return MessageIDEncryptor().encrypt(self.user_id, ts)

    def get_latest_message_ids(self) -> list:
        """
        Retrieves the latest message_id.
        Returns:
            list: A list of the latest message_id
        """
        try:
            df = self.db.get_latest_day_rows(self.user_id, participant_id=self.participant_id)
            if df.empty: return []  # No log found for this sender

            df = df[:-1]  # exclude the latest row (the feedback message itself)
            # Find the index of the last occurrence of "bot" or "user"
            last_bot_user_index = df[df["bot"] == "user"].index.max()

            if last_bot_user_index is not None and not pd.isna(last_bot_user_index):
                df = df.iloc[last_bot_user_index + 1:]  # Get all rows below the last bot/user row

            if not df.empty:
                message_ids = [MessageIDEncryptor().encrypt(self.user_id, timestamp) for timestamp in df["timestamp"]]
                return message_ids
            else:
                return []
        except Exception as e:
            self.error(f"Error reading latest messages in {self.log_parent_dir}: {e}")

        return []  # Return None if no valid message_id is found

    def retrieve_feedback_logs(self, feedback_rating=None, feedback_type=None, regenerate=False):
        condition = {
            "feedback": feedback_rating,
            "feedback_type": feedback_type
        }
        file_name = "logs_rated"
        if feedback_rating is not None: file_name += "_" + feedback_rating
        if feedback_type is not None: file_name += "_" + feedback_type
        return self.retrieve_all_logs(file_name, [condition], regenerate=regenerate)

    def retrieve_all_logs(self, file_name="logs", conditions=None, regenerate=False):
        """
        conditions is list full of dicts
        the list is representative of OR conditions while each dict represents an and condition
        if value in dict is list it represents another OR
        None means all values that are not empty, an empty string means all values that are empty
        """
        predicate, params = self._conditions_to_sql(conditions)
        if self.experiment_mode:
            predicate = f"participant_id = ? AND ({predicate})" if predicate else "participant_id = ?"
            params.insert(0, self.participant_id)
        where_sql = f" WHERE {predicate}" if predicate else ""
        logs_overview = self.db.query_df(
            f"SELECT *, user_id AS id FROM dialog_logs{where_sql} ORDER BY timestamp", params)
        return logs_overview

    @staticmethod
    def _conditions_to_sql(conditions):
        """Translates the retrieve_all_logs condition format into an SQL WHERE clause."""
        if not (type(conditions) is list and len(conditions) > 0 and type(conditions[0]) is dict):
            return "", []
        or_clauses, params = [], []
        for condition in conditions:  # each condition is a dict (AND group)
            and_clauses = []
            for key, value in condition.items():
                if not re.fullmatch(r"[A-Za-z_]+", key):
                    raise ValueError(f"Invalid condition column: {key}")
                if isinstance(value, list):  # OR within a field
                    and_clauses.append(f"{key} IN ({', '.join('?' for _ in value)})")
                    params.extend(value)
                elif value is None:  # not empty
                    and_clauses.append(f"({key} IS NOT NULL AND {key} != '')")
                elif value == "":  # empty string (stored as NULL in the db)
                    and_clauses.append(f"({key} IS NULL OR {key} = '')")
                else:
                    and_clauses.append(f"{key} = ?")
                    params.append(value)
            if and_clauses:
                or_clauses.append("(" + " AND ".join(and_clauses) + ")")
        if not or_clauses:
            return "", []
        return " OR ".join(or_clauses), params


class TerminalFormatter(logging.Formatter):
    COLOR_MAP = {
        logging.INFO:     "\033[1;14m",     # Bright White
        logging.DEBUG:    "\033[1;33m",     # Yellow
        logging.WARNING:  "\033[1;38;5;203m", # Light Red / Orange (256 color)
        logging.ERROR:    "\033[1;31m",     # Bright Red
        logging.CRITICAL: "\033[1;41m",     # Red Background
    }

    RESET = "\033[0m"

    def format(self, record):
        original_levelname = record.levelname
        color = self.COLOR_MAP.get(record.levelno, "")
        record.levelname = f"{color}{original_levelname}{self.RESET}"

        msg = super().format(record)

        record.levelname = original_levelname  # Restore clean

        if record.message:
            lines = msg.splitlines()
            if len(lines) > 1:
                first, rest = lines[0], lines[1:]
                rest = [f"\t\t\t{line}" for line in rest]
                msg = "\n".join([first] + rest)

        return msg

class FileFormatter(logging.Formatter):
    def format(self, record):
        msg = super().format(record)
        if record.message:
            lines = msg.splitlines()
            if len(lines) > 1:
                # Indent every line after the first
                first, rest = lines[0], lines[1:]
                rest = [f"\t\t\t{line}" for line in rest]
                msg = "\n".join([first] + rest)
        return msg
