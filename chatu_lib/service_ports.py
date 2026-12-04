"""Read the Chatu service port table for launchers and contract tests."""

import csv
import re


def parse_port(value, bot, column, optional=False):
    value = value.strip()
    if optional and not value:
        return None
    # Legacy ports_local.csv can contain numeric values such as 2340.0.
    if re.fullmatch(r"[0-9]+(?:\.0+)?", value):
        port = int(value.split(".")[0])
        if 1024 < port < 65536:
            return port
    raise ValueError(f"{bot}: invalid {column} port {value!r}")


def read_service_ports(path):
    services = {}
    used = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not {"bot", "rasa", "action"}.issubset(reader.fieldnames or []):
            raise ValueError(f"{path}: expected bot, rasa and action columns")
        for row in reader:
            bot = row["bot"]
            if not bot or not bot.isalnum() or bot in services:
                raise ValueError(f"{path}: invalid or duplicate bot {bot!r}")
            ports = dict(row)
            for column in ("rasa", "action"):
                if row[column] is None:
                    raise ValueError(f"{path}: missing {column} field for {bot}")
                port = parse_port(row[column], bot, column, optional=column == "action")
                if port is not None:
                    owner = f"{bot} {column}"
                    if port in used:
                        raise ValueError(f"{path}: port {port} is shared by {used[port]} and {owner}")
                    used[port] = owner
                ports[f"{column}_port"] = port
            services[bot] = ports
    return services
