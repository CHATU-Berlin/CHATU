"""Assemble and supervise the modular Chatu services."""

import argparse
from contextlib import nullcontext
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".runtime"
CHATU = ROOT / "CHATU"
PORTS = CHATU / "ports.csv"
TEMPLATES = CHATU / "templates"
RASA_BASE = TEMPLATES / "rasa/base"

sys.path.insert(0, str(CHATU))
from chatu_lib.bot_sources import rasa_source, repository_config
from chatu_lib.config import Config
from chatu_lib.manager_base import TRAINING_REPORT_ENV, training_report
from chatu_lib.rasa_sources import copy_local_nlu, render_training_inputs
from chatu_lib.service_ports import read_service_ports


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, content):
    with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        json.dump(content, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def port_table():
    path = STATE / config_from(STATE).get("ports_file", "ports.csv")
    if path.resolve() != PORTS.resolve():
        raise ValueError(f"{path} must link to the shared port table at {PORTS}")
    return path


def configured_bots(path):
    configured = []
    repository_configs = {}
    rows = read_service_ports(path)
    for bot_id, row in rows.items():
        name = row.get("repository")
        if not name or Path(name).name != name or name in (".", ".."):
            raise ValueError(f"{path}: missing or invalid repository for {bot_id}")
        repository = ROOT / name
        owner_id = row.get("managed_by") or bot_id
        owner = rows.get(owner_id, {})
        if owner.get("repository") != name or owner.get("managed_by"):
            raise ValueError(f"{path}: invalid lifecycle owner for {bot_id}")
        if name not in repository_configs:
            repository_configs[name] = repository_config(repository)
        config = repository_configs[name]
        source = rasa_source(repository, bot_id, owner_id, config)
        if not (source / "config.yml").is_file():
            raise ValueError(f"{source}: missing Rasa config.yml")
        if row["action_port"] is not None and not (source / "actions/actions.py").is_file():
            raise ValueError(f"{source}: missing the Rasa SDK actions module")
        model = row.get("model")
        if not model or Path(model).name != model or not model.endswith(".tar.gz"):
            raise ValueError(f"{path}: missing or invalid model archive for {bot_id}")
        bot = {**(config if bot_id == owner_id else {}), **row}
        bot.update(id=bot_id, owner_id=owner_id, rasa_dir=source)
        configured.append(bot)
    return sorted(configured, key=lambda bot: (bot["id"] == "chatu", bot["id"]))


def write_action_endpoints(workspace, bots):
    template = (RASA_BASE / "endpoints.yml").read_text(encoding="utf-8")
    for bot in bots:
        if bot["action_port"] is not None:
            endpoints = workspace / "bots" / bot["id"] / "endpoints.yml"
            endpoints.write_text(template.replace("{action_port}", str(bot["action_port"])), encoding="utf-8")


def link_tree(source, destination):
    if not source.is_dir():
        return
    for path in sorted(source.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            raise ValueError(f"Two repositories own {target.relative_to(destination)}")
        target.symlink_to(path.resolve())


def link_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.symlink_to(source)


def link_templates(repository, destination, bot_id, response_name):
    templates = repository / "templates"
    overrides = {
        Path("rasa") / f"{kind}.json": Path("rasa") / kind / f"{bot_id}.json"
        for kind in ("domain", "rules", "nlu")
    }
    overrides.update({
        Path("responses.csv"): Path("responses") / f"{response_name}.csv",
        Path("sidebar.json"): Path("sidebar") / f"{bot_id}.json",
    })
    for source in sorted(templates.rglob("*")):
        if source.is_file():
            relative = source.relative_to(templates)
            link_file(source, destination / overrides.get(relative, relative))


def link_bot_code(bot, target):
    repository = ROOT / bot["repository"]
    source = bot["rasa_dir"]
    target.mkdir(parents=True, exist_ok=True)
    (target / "__init__.py").touch()
    link_tree(source / "actions", target / "actions")
    for path in (repository / "manager.py", source / "action_logic.py"):
        if path.is_file():
            link_file(path, target / path.name)


def config_from(source):
    config = read_json(source / "config.json")
    local = source / "config_local.json"
    if local.is_file():
        config.update(read_json(local))
    return config


def copy_runtime_data(source, destination, config, bots):
    settings = {}
    for bot in bots:
        settings.update(bot.get("runtime_config", {}))
        for resource in bot.get("runtime_resources", ()):
            path = source / config.get(resource.get("source_setting"), resource["source"])
            method = resource["method"]
            if not path.exists() or any(not (path / name).is_file() for name in resource.get("requires", ())):
                if resource.get("required"):
                    raise FileNotFoundError(path)
                continue
            if method == "reference":
                settings[resource["source_setting"]] = str(path.resolve())
                continue
            output = destination / resource["destination"]
            output.parent.mkdir(parents=True, exist_ok=True)
            if method == "copy":
                shutil.copytree(path, output, dirs_exist_ok=True)
            elif method == "link":
                output.symlink_to(path.resolve())
            elif method == "sync":
                output.mkdir(exist_ok=True)
                excludes = [option for pattern in resource.get("exclude", ()) for option in ("--exclude", pattern)]
                subprocess.run(["rsync", "-a", *excludes, str(path) + "/", str(output) + "/"], check=True)
            else:
                raise ValueError(f"{bot['id']}: unknown runtime resource method {method}")
    return settings


def prepare(source, python):
    source, python = source.resolve(), python.resolve()
    if STATE.exists():
        raise RuntimeError(f"{STATE} already exists. Use the existing configuration and models.")
    if not python.is_file():
        raise FileNotFoundError(python)
    config = config_from(source)
    bots = configured_bots(PORTS)
    staging = ROOT / f".runtime-prepare-{os.getpid()}"
    staging.mkdir(mode=0o700)
    try:
        data_repo = ROOT / "Data"
        data_settings = read_json(data_repo / "config.json")
        local_nlu = set(data_settings.get("local_nlu", ()))
        for source_path, runtime_path in data_settings["inputs"].items():
            shutil.copytree(data_repo / source_path, staging / runtime_path, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        link_tree(CHATU / "chatu_lib", staging / "modules")
        for name in ("scripts", "tests"):
            link_tree(CHATU / name, staging / name)
        for pattern in ("main.py", "requirements*.txt", "index.html", "check_environment_requirement.py"):
            for path in CHATU.glob(pattern):
                link_file(path, staging / path.name)

        for bot in bots:
            key = bot["id"]
            repository = ROOT / bot["repository"]
            if key == bot["owner_id"]:
                for library in ("bot_lib", "prompts", "scripts"):
                    destination = "modules" if library == "bot_lib" else library
                    if repository != CHATU or library != "scripts":
                        link_tree(repository / library, staging / destination)
                link_templates(repository, staging / "templates", key, bot.get("response_name", key))

            target = staging / "bots" / key
            link_bot_code(bot, target)
            uses_local_nlu = key in local_nlu
            render_training_inputs(CHATU, bot["rasa_dir"], target, key, read_versioned_nlu=not uses_local_nlu)
            if uses_local_nlu:
                copy_local_nlu(source, key, target)
            shutil.copy2(RASA_BASE / "credentials.yml", target / "credentials.yml")
            old = bot["rasa_dir"] / "old"
            if old.is_dir():
                shutil.copytree(old, target / "old", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            models = target / "models"
            models.mkdir()
            artifact = source / "bots" / key / "models" / bot["model"]
            if not artifact.is_file():
                raise FileNotFoundError(artifact)
            link_file(artifact.resolve(), models / artifact.name)
        (staging / "bots/__init__.py").write_text("")
        bot_settings = copy_runtime_data(source, staging, config, bots)
        config.update(
            bots_dir="bots/", data_dir="data/", ports_file="ports.csv",
            templates_dir="templates/", responses_dir="templates/responses/", logging_dir="logging/",
            experiment_logging_dir="experiment/logging/", production=False, debug=False,
        )
        config.update(bot_settings)
        for key in tuple(config):
            if key.startswith("orchestrator_"):
                del config[key]
        (staging / "ports.csv").symlink_to(PORTS)
        write_action_endpoints(staging, bots)
        write_json(staging / "config.json", {})
        write_json(staging / "config_local.json", config)
        write_json(staging / "local-settings.json", {"python": str(python), "source": str(source)})
        staging.rename(STATE)
    except BaseException:
        shutil.rmtree(staging)
        raise
    print(f"Prepared {len(bots)} services at {STATE}")


def environment():
    settings = read_json(STATE / "local-settings.json")
    source = Path(settings["source"])
    env = os.environ.copy()
    env.update(PYTHONPATH=str(STATE), CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
               OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1",
               TF_NUM_INTRAOP_THREADS="2", TF_NUM_INTEROP_THREADS="2",
               RASA_TELEMETRY_ENABLED="false",
               NLTK_DATA=os.pathsep.join((str(Path.home() / "nltk_data"), str(source / "nltk_data"))))
    return settings["python"], env


def bot_model(bot):
    models = STATE / "bots" / bot["id"] / "models"
    trained = sorted(path for path in models.glob("*.tar.gz") if not path.is_symlink())
    return trained[-1] if trained else models / bot["model"]


def require_free_port(bot_id, port):
    with socket.socket() as test:
        test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            test.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"{bot_id} needs port {port}, which is already in use") from error


def require_free_ports(bots):
    for bot in bots:
        for port in (bot["rasa_port"], bot["action_port"]):
            if port is not None:
                require_free_port(bot["id"], port)


def tmux_command(*args):
    return ["tmux", "-L", "default", *args]


def managed_sessions():
    result = subprocess.run(tmux_command("list-sessions", "-F", "#{session_name}\t#{@chatu-modular}"),
                            capture_output=True, text=True)
    if result.returncode:
        return {}
    return {name: role for name, _, role in (line.partition("\t") for line in result.stdout.splitlines())
            if role in ("bot", "combined", "logs")}


def stop_sessions(sessions):
    for name in sorted(sessions, key=lambda value: value != "chatu"):
        subprocess.run(tmux_command("kill-session", "-t", f"={name}"), check=True)


def selected_bots(ids, *, by_owner=False):
    bots = configured_bots(port_table())
    unknown = set(ids) - {bot["id"] for bot in bots}
    if unknown:
        raise ValueError(f"Unknown bots: {', '.join(sorted(unknown))}")
    if by_owner and ids:
        owners = {bot["owner_id"] for bot in bots if bot["id"] in ids}
        return [bot for bot in bots if bot["owner_id"] in owners]
    return [bot for bot in bots if not ids or bot["id"] in ids]


def service_command(python, bot_id, component):
    return shlex.join([python, str(Path(__file__).resolve()), "serve", bot_id, component])


def start(ids):
    python, _ = environment()
    with (STATE / "start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = managed_sessions()
        if existing and not ids:
            raise RuntimeError("Stop the existing modular sessions before starting the stack")
        bots = selected_bots(ids, by_owner=True)
        if ids and ("combined" in existing.values() or all(existing.get(bot["id"]) == "bot" for bot in bots)):
            print("The requested bots are already in the modular stack.")
            return
        bots = [bot for bot in bots if existing.get(bot["id"]) != "bot"]
        require_free_ports(bots)
        write_action_endpoints(STATE, bots)
        try:
            for bot in bots:
                name = bot["id"]
                args = ["new-session", "-d", "-s", name, "-n", "rasa", "-c", str(ROOT),
                        service_command(python, name, "rasa"), ";",
                        "set-option", "-t", name, "@chatu-modular", "bot"]
                if bot["action_port"] is not None:
                    args.extend((";", "new-window", "-d", "-t", f"{name}:", "-n", "actions", "-c", str(ROOT),
                                 service_command(python, name, "actions")))
                subprocess.run(tmux_command(*args), check=True)
        except (OSError, subprocess.CalledProcessError):
            stop_sessions(managed_sessions().keys() - existing.keys())
            raise
    print("Started the bot sessions. Use tmux ls to see them.")


def stop():
    with (STATE / "start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stop_sessions(managed_sessions())


def restart(bot_id):
    python, env = environment()
    with (STATE / "start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        services = selected_bots([bot_id], by_owner=True)
        running = managed_sessions()
        missing = [bot["id"] for bot in services if running.get(bot["id"]) != "bot"]
        if missing:
            raise RuntimeError(f"Start the modular sessions before restarting: {', '.join(missing)}")
        for bot in services:
            name = bot["id"]
            subprocess.run(tmux_command("respawn-window", "-k", "-t", f"{name}:rasa",
                                        service_command(python, name, "rasa")), env=env, check=True)


def supervise(bot_id, component):
    python, env = environment()
    bot, = selected_bots([bot_id])
    port = bot["action_port"] if component == "actions" else bot["rasa_port"]
    if port is None:
        raise ValueError(f"{bot_id} has no {component} server")
    for attempt in range(10):
        try:
            require_free_port(bot_id, port)
            break
        except RuntimeError:
            if attempt == 9:
                raise
            time.sleep(1)

    folder = STATE / "bots" / bot_id
    if component == "actions":
        command = [python, str(Path(__file__).with_name("action_server.py")),
                   f"bots.{bot_id}.actions", str(port)]
    else:
        command = [python, "-m", "rasa", "run", "--enable-api", "--cors", "*", "--interface", "127.0.0.1",
                   "--port", str(port), "--model", str(bot_model(bot)),
                   "--credentials", str(folder / "credentials.yml")]
        if bot["action_port"] is not None:
            command.extend(("--endpoints", str(folder / "endpoints.yml")))

    logs = STATE / "process-logs"
    logs.mkdir(exist_ok=True)

    def interrupt(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    env["PYTHONUNBUFFERED"] = "1"
    with (logs / f"{bot_id}-{component}.log").open("ab", buffering=0) as log:
        child = subprocess.Popen(command, cwd=STATE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for line in child.stdout:
                log.write(line)
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
        except KeyboardInterrupt:
            pass
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            child.stdout.close()
        return child.returncode


def endpoint_status(port, path):
    with urlopen(f"http://127.0.0.1:{port}/{path}", timeout=3) as reply:
        return reply.status == 200


def status(session_only=False):
    sessions = managed_sessions()
    running = {name for name, role in sessions.items() if role in ("bot", "combined")}
    if not running:
        print("The modular stack is stopped.")
        return 1
    if session_only:
        return 0
    healthy = True
    for bot in configured_bots(port_table()):
        row = []
        owns_bot = "combined" in sessions.values() or bot["id"] in running
        for label, port, path in (("rasa", bot["rasa_port"], "status"),
                                  ("actions", bot["action_port"], "health")):
            if port is None:
                continue
            try:
                ok = owns_bot and endpoint_status(port, path)
            except (URLError, OSError):
                ok = False
            healthy &= ok
            row.append(f"{label}={'up' if ok else 'down'}:{port}")
        print(f"{bot['id']:12} {'  '.join(row)}")
    return 0 if healthy else 1


def train(ids, generate, dry_run):
    python, env = environment()
    bots = selected_bots(ids, by_owner=True)
    config = Config(STATE / "config.json", STATE / "config_local.json")
    with nullcontext(None) if dry_run else training_report(STATE, "Model training", config) as report:
        if report is not None:
            env[TRAINING_REPORT_ENV] = str(report.path)
        for bot in bots:
            if bot["id"] != bot["owner_id"]:
                continue
            command = [python, str(CHATU / "main.py"), bot["id"], "--train"]
            if generate:
                command.append("--generate")
            print(shlex.join(command), flush=True)
            if not dry_run:
                subprocess.run(command, cwd=STATE, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("prepare")
    setup.add_argument("--source", type=Path, required=True, help="Workspace with local settings and runtime assets")
    setup.add_argument("--python", type=Path, default=Path(sys.executable), help="Python in the installed Rasa environment")
    preview = sub.add_parser("ports")
    preview.add_argument("--check", action="store_true", help="Check if the ports are available for launch")
    status_check = sub.add_parser("status")
    status_check.add_argument("--session-only", action="store_true", help="Check only the modular supervisor")
    worker = sub.add_parser("serve")
    worker.add_argument("bot")
    worker.add_argument("component", choices=("rasa", "actions"))
    sub.add_parser("start").add_argument("bots", nargs="*")
    sub.add_parser("restart").add_argument("bot")
    sub.add_parser("stop")
    training = sub.add_parser("train")
    training.add_argument("bots", nargs="*")
    training.add_argument("--generate", action="store_true")
    training.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.source, args.python)
        elif args.command == "serve":
            return supervise(args.bot, args.component)
        elif args.command == "start":
            start(args.bots)
        elif args.command == "restart":
            restart(args.bot)
        elif args.command == "stop":
            stop()
        elif args.command == "status":
            return status(args.session_only)
        elif args.command == "ports":
            bots = configured_bots(PORTS)
            for bot in bots:
                print(f"{bot['id']:12} rasa={bot['rasa_port']} actions={bot['action_port'] or '-'}")
            if args.check:
                require_free_ports(bots)
        elif args.command == "train":
            train(args.bots, args.generate, args.dry_run)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
