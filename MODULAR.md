# Modular Chatu server

The modular server uses the current Chatu implementation. Each bot has a
local repository organized like the CHATU-Berlin Sekretariat repository.

| Path | Purpose |
| --- | --- |
| `config.yml`, `domain.yml`, `data/` | Bot-specific Rasa inputs at the root |
| `actions/actions.py` | Rasa SDK classes for a bot with an action server |
| `action_logic.py` | Arguments and conversation logic called by those classes |
| `manager.py` | Lifecycle overrides, when the default manager needs an extension |
| `bot_lib/`, `prompts/` | Specialist implementation and prompt text |
| `templates/` | Bot-specific generation templates, saved replies, and sidebar content |
| `config.json` | Optional integration settings for the bot's own corpus or subservices |

`CHATU/chatu_lib/manager_base.py` supplies the common lifecycle. CHATU,
Sekretariat and Moses override the operations they need. Mentor and
Smalltalk inherit the defaults directly. The shared Rasa defaults live in
`CHATU/templates/rasa/`. A root YAML file declares only its own values.
`pipeline_overrides` adds fields to zero-based pipeline positions or appends
a component at the end. Rasa credentials are shared. Action endpoints are
rendered from the action port in `CHATU/ports.csv`.

```mermaid
flowchart TD
    ports[CHATU ports.csv] --> stack[CHATU stack.py]
    repos[Flat bot sources] --> stack
    defaults[CHATU shared Rasa templates] --> stack
    stack --> workspace[Private .runtime workspace]
    stack --> cli[CHATU main.py]
    cli --> base[ManagerBase]
    base --> specialized[Optional bot manager]
    specialized --> az[Sekretariat trains and starts its AZ fallback]
    workspace --> tmux[Per-service Rasa and action windows]
    tmux --> gateway[CHATU gateway]
```

Clone CHATU, Data, Sekretariat, Moses, Mentor and Smalltalk side by side.
Use matching revisions across all six repositories.

The [Data repository](https://github.com/CHATU-Berlin/Data) owns the versioned
training inputs under `rasa-nlu/` and `generation/`. The bot repositories
own the Rasa configuration, rules, domain, action logic and generation code.

For preparation, provide the existing asset workspace as `--source`. It
contains the local `config.json` and optional `config_local.json` used for
the LLM endpoint and data paths. It also provides the existing Rasa model
archives under `bots/<service>/models/`, the configured MOSES database and
the local AZ corpus. Prepare with the installed Python/Rasa environment.
The pinned requirement files are in CHATU.

Run the following from the modular workspace.

```bash
python3 CHATU/modular/stack.py prepare --source /path/to/local-assets --python /path/to/rasa-env/bin/python
python3 CHATU/modular/stack.py ports
python3 CHATU/modular/stack.py status
python3 CHATU/modular/stack.py start
python3 CHATU/modular/stack.py stop
python3 CHATU/modular/stack.py train --generate --dry-run
python3 CHATU/modular/stack.py train sekretariat chatu --generate
```

`prepare` assembles a new private `.runtime` workspace with the configured
models and local resources. Run it once per workspace. Python code, prompts,
and templates link to their repository sources. The workspace holds local
settings, generated training inputs, models and logs. Training re-renders
a service's Rasa configuration from the authored `config.yml` and CHATU
defaults. With `--generate`, the default manager renders the root training inputs.
Specialist managers build their generated parts from the current templates
and data. For a specialist, edit the appropriate generator template for
generated domain or rule changes. The prepared workspace holds the rendered
training inputs under `.runtime/bots/<id>`.

The training command calls the common `CHATU/main.py` CLI and uses the
existing installed Rasa environment. `CHATU/main.py <bot> --generate` and
the existing `.runtime/main.py` entrypoint dispatch through the same manager.
Training the full stack puts the gateway last. Successful training writes
new archives under `.runtime/bots/<id>/models/`. Restart the relevant Rasa
sessions to load those archives.

Sekretariat owns `Sekretariat/backup_nlu/`. Training Sekretariat publishes
both model archives and the staged mapping together. Starting or restarting
Sekretariat starts or restarts both Rasa services, including `az:rasa`
on port `1233`. Its action server has its own `sekretariat:actions` window.

The launcher uses the default tmux socket. `tmux ls` lists `chatu`,
`sekretariat`, `az`, `mentor`, `smalltalk`, and `mts`. Each has a
`rasa` window. Services with an action port also have an `actions` window.
Inspect one with `tmux attach -t sekretariat:actions`. The same output is
under `.runtime/process-logs/`.

Run one backend at a time. Both use the ports registered in `CHATU/ports.csv`,
including gateway port `1230` behind Nginx. Use `ports --check` before a
cutover and `status` after startup.
