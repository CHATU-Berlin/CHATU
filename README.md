# CHATU

CHATU runs the gateway that routes requests to Sekretariat, Moses, Mentor
and Smalltalk. This baseline uses the existing gateway routing and gives the
bots a shared launcher, training command and Rasa defaults.

## Set up the workspace

Check out CHATU, Data, Sekretariat, Moses, Mentor and Smalltalk side by side
on matching branches. Commands below run from their common parent directory.

```text
chatu-workspace/
├── CHATU/
├── Data/
├── Sekretariat/
├── Moses/
├── Mentor/
└── Smalltalk/
```

Use the installed Python and Rasa environment. The dependency pins are in
[requirements.txt](requirements.txt) and
[requirements_rasa3x.txt](requirements_rasa3x.txt). Scraping dependencies are
in [requirements_scraper.txt](requirements_scraper.txt). Startup uses tmux.

Point `--source` to the asset workspace. It supplies `config.json` and optional
`config_local.json` for local settings such as the LLM endpoint and data paths.
It also supplies the existing Rasa model archives under
`bots/<service>/models/`, the configured MOSES database, and the AZ corpus.
The [Data repository](https://github.com/CHATU-Berlin/Data) supplies versioned
training inputs under `rasa-nlu/` and `generation/`. The current
Sekretariat, AZ and MOSES NLU files are read from the corresponding
`bots/<service>/data/` folders in the local asset workspace.

```bash
python3 CHATU/modular/stack.py prepare \
  --source /path/to/local-assets \
  --python /path/to/rasa-env/bin/python
```

Run `prepare` once for a workspace. It assembles `.runtime/` with the local
settings, rendered Rasa inputs, and references to the model archives. Code,
prompts, and templates link to their repository sources.

## Start and inspect the services

Run one backend at a time. Both use the ports in [ports.csv](ports.csv),
including the gateway on port `1230` behind Nginx. Stop the previous backend
before checking port availability and starting this one.

```bash
python3 CHATU/modular/stack.py ports --check
python3 CHATU/modular/stack.py start
python3 CHATU/modular/stack.py status
tmux ls
```

The default tmux socket shows `chatu`, `sekretariat`, `az`, `mts`, `mentor`,
and `smalltalk`. Each service has a `rasa` window. Services with an action
port also have an `actions` window. Inspect one with
`tmux attach -t sekretariat:actions`. The output is also saved under
`.runtime/process-logs/`.

```bash
python3 CHATU/modular/stack.py restart sekretariat
python3 CHATU/modular/stack.py stop
```

## Generate inputs and train

```bash
python3 CHATU/modular/stack.py train --generate --dry-run
python3 CHATU/modular/stack.py train sekretariat chatu --generate
```

`--generate` rebuilds the training inputs before training. Training all
services puts the gateway last. New model archives go into
`.runtime/bots/<id>/models/`. Restart the relevant Rasa sessions to load them.

The training command checks each candidate's intent predictions before
publication using a seeded sample of unambiguous examples from each bot's
current training data. A wrong top intent is a warning if the
expected intent appears lower in the ranking. A missing expected intent
is critical. The report shows the expected and predicted intent, their
confidence scores and the expected rank. If more than 25% of evaluated
cases have the wrong top intent, the previous model stays active.

The shared launcher and weekly training script collect diagnostics in one
email per run using the configured health-warning recipients. The direct
CLI sends one email per training invocation when findings are present.

Sekretariat owns the AZ fallback under `Sekretariat/backup_nlu/`. Its
manager trains and publishes the dialogue and backup models together with
the staged mapping. The automatic intent check covers the dialogue model.
Starting or restarting Sekretariat also starts or
restarts `az:rasa` on port `1233`.

The [shared CLI](main.py) also exposes lifecycle steps individually. For
example, after activating the installed environment, run
`python CHATU/main.py sekretariat --scrape` or
`python CHATU/main.py sekretariat --generate`. The existing
`.runtime/main.py` entrypoint uses the same manager.

## Regression tests

Run these commands from the CHATU repository after preparing the workspace.

```bash
./scripts/test_stack.sh
CHATU_REAL_LIFECYCLE=1 ./scripts/test_stack.sh
./scripts/test_stack.sh nlu --seed 42 --output /tmp/chatu-nlu.json
./scripts/test_stack.sh gateway --output /tmp/chatu-gateway.json
```

Gateway checks sample the current training utterances per intent. Each example
creates a conversation. Use NLU mode for session-free intent checks.

The real lifecycle test uses a temporary runtime, a private tmux socket and
a local test mailbox. Run `git config --local core.hooksPath .githooks` to
enable the standard suite before commits. Use `nlu --bot az` for manual
diagnosis of the backup parser.

## Logs and migration

Dialogue and feedback go to SQLite in `chat_logs.db`. Regular dialogue logs
live under `.runtime/logging/`. Each experiment has a separate database
under `.runtime/experiment/logging/`. CSV exports remain available for
analysis. The [migration script](scripts/migrate_logs_to_db.py) can import
historical CSV logs and legacy experiment participant databases. Run it
from the assembled workspace.

```bash
cd .runtime
python scripts/migrate_logs_to_db.py --help
```

## Bot layout

| Path | Purpose |
| --- | --- |
| `config.yml`, `domain.yml`, `data/rules.yml` | Service-specific Rasa configuration, domain, and rules |
| `actions/actions.py` | Rasa SDK classes for services with an action server |
| `action_logic.py` | Conversation logic and arguments used by those actions |
| `manager.py` | Bot-specific lifecycle overrides |
| `bot_lib/`, `prompts/` | Specialist implementation and prompt text |
| `templates/` | Bot-specific generation templates, saved replies, and sidebar content |
| `config.json` | Optional integration settings for corpus or subservices |

[ManagerBase](chatu_lib/manager_base.py) provides the common lifecycle.
CHATU, Sekretariat and Moses override the operations they need. Mentor and
Smalltalk inherit the defaults directly. Shared Rasa templates live in
[templates/rasa/](templates/rasa/). Each bot's root YAML declares its own
settings. `pipeline_overrides` adds fields to zero-based pipeline positions
or appends a component at the end. Action endpoints are rendered from
`ports.csv`.

```mermaid
flowchart TD
    ports[CHATU ports.csv] --> stack[CHATU stack.py]
    repos[Bot repositories] --> stack
    inputs[Versioned Data inputs] --> stack
    defaults[Shared Rasa templates] --> stack
    stack --> workspace[.runtime workspace]
    stack --> cli[CHATU main.py]
    cli --> base[ManagerBase]
    base --> custom[Optional bot manager]
    custom --> az[Sekretariat trains and starts AZ]
    workspace --> tmux[Per-service Rasa and action windows]
    tmux --> gateway[CHATU gateway]
```
