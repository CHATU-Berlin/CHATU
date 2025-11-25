# Setup Chatu

## Install Anaconda or Miniconda 
(If you already have it, skip this step!)
```
mkdir -p ~/miniconda3
wget https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh -O ~/miniconda3/miniconda.sh
bash ~/miniconda3/miniconda.sh -b -u -p ~/miniconda3
rm -rf ~/miniconda3/miniconda.sh
```
Add environment path
```
export PATH="/home/chatudev/miniconda3/bin:$PATH"
source ~/.bashrc
```
Check conda installation and get the path to your conda. Make sure conda works correctly before proceeding.
```
conda --version
which conda
```
## Run Rasa Servers / get our scripts running
Create conda environment with name _rasa3_ and python version 3.9.7
```
conda create --name rasa3.x python=3.9.7
conda create --name scraper python=3.9.7
```

Make sure the files are executable:
```
chmod a+x -R scripts
```

Copy/Create a file `config_local.json` that contains all values (from `config.json`) specific to your system, e.g., your conda path:

Example `config_local.json` for production:
```
{
  "debug": false,
  "conda_path": "<your-conda-path>/etc/profile.d/conda.sh",
  "mts_database_path": "/home/chatu/dev/chatu-core/data/MTS/APIdatabase/mydbfinal.db"
}
```
Example `config_local.json` for  development:
```
{
  "production": false,
  "debug": true,
  "conda_path": "/home/chatudev/miniconda3/etc/profile.d/conda.sh",
  "ports_file": "ports_local.csv",
  "mts_database_path": "/home/chatudev/dev/chatu-core/data/MTS/APIdatabase/mydbfinal.db"
}
```

Install all requirements for rasa, action server & scraper/main.py environment:
```
scripts/setup.sh
```
or
```
bash scripts/setup.sh
```

If you are running the system for the first time, you will need to run an initial scraping as well as training for all bots.
This can take a really long time. In ports.csv you can delete the bots you do not need. (Do not delete "chatu".)
```
scripts/initial_bot_training.sh
```
If tmux is not installed, install tmux before proceeding further.

Start Rasa Open Source and Rasa Action Server in tmux windows:
```
scripts/start.sh
```
If you need to restart the rasa servers or check on them do so with:
```
tmux ls
tmux attach -t <bot-name>
```
Switch to the other server/tmux-window with `Ctrl-B W`.

To automate the scraping process run:
```
crontab -e
```
Add these lines to the bottom with the CORRECT path to the chatu-core directory:
```
HOME=/home/chatu/dev/chatu-core/
# on reboot
@reboot scripts/start.sh > data/logs/start.log
# every full hour
0 * * * * scripts/hourly.sh > data/logs/hourly.log
# daily at midnight
0 0 * * * scripts/daily.sh > data/logs/daily.log
# weekly on Sunday, 1am 
0 1 * * 0 scripts/weekly.sh > data/logs/weekly.log
```

Check if everything is running smoothly:
```
sudo tail -f /var/log/syslog
```

# Manage Training Data of the Bots

Activate Scraper Environment
```
conda activate scraper
```
Get details on help function
```
python main.py -h
```
Scrape data for specific bot (az or moses)
```
python main.py az --scrape
```
Generate training data for specific bot (chatu, sekretariat or moses)
```
python main.py az --generate
```
Retrain a specific bot (chatu, sekretariat, moses, )
Before training, restarting and checking the running system you need to make sure to make the conda executable in a bash script.
```
chmod +x /home/chatu/miniconda3/etc/profile.d/conda.sh
```
Then you can run the training
```
python main.py az --train
```
or restart the bot
```
python main.py az --restart
```
or check if the bot is running
```
python main.py az --check
```
Run the whole pipeline for a specific bot (chatu, sekretariat, moses, )
```
python main.py az -s -g -t -r -c
```


## Copy database from server 1 to server 2 (don't do this, use git)
```
ssh-keygen -t rsa -b 4096
ssh-copy-id chatudev@130.149.95.141
ssh-copy-id adnan@130.149.133.158
scp adnan@130.149.95.141:/home/adnan/chatu-core/data/MTS/APIdatabase/data /home/chatu/dev/chatu-core/data/MTS/APIdatabase/

for folder
scp -r adnan@130.149.95.141:/home/adnan/chatu-core/data/MTS/APIdatabase/data /home/chatu/dev/chatu-core/data/MTS/APIdatabase/

```

#for directory copy
```
scp -r chatudev@130.149.95.141:/home/chatudev/dev/chatu-core/ /home/chatu/dev/
```
## Add a new bot
1. Replace <new_bot_name> in all code samples with the name of the new bot.
2. Add a folder for the bot called <new_bot_name> in the "bots" folder that has the rasa structure (e.g. from calling rasa init).
3. Add the new bot to the ports.csv file. Add a 1 into the "direct"-column if you want the master to directly address it. If it is a sub-bot of another bot, add 0. Add a new port following the pattern, incrementing the number: Rasa Server 123X & Action Server 234X
```
direct,bot,rasa,action,rasa-x,emoji
...
1,new_bot_name,1238,2348,,
```
4. Set up the tmux session for the new bot with one window for the rasa server and one for the action server:
```
python main.py new_bot_name --initial_setup
```
5. Train the new bot (and start it):
```
python main.py new_bot_name --train
```
6. Ensure that the nlu-data of your bot is good and will not confuse the master. Automatically generated nlu data can be added into an nlu file containing the keyword "generated" and will get ignored by the master.
7. If your bot is ready to become part of the full system, retrain the master-chatu bot with the data of the new bot:
```
python main.py chatu --generate --train --restart --check
```



In case there is a version mismatch during nvidia-smi command (needs a reboot)
sudo apt-get install --reinstall nvidia-driver-520

## Bot managers and overrides

Each bot exposes a `BotManager` in `<bot>/manager.py` that subclasses the shared `ManagerBase` from `chatu/chatu_lib`. Use the shared CLI runner so `manager.py` stays minimal:

```python
from chatu.chatu_lib import ManagerBase
from chatu.chatu_lib.cli import run_manager_cli


class BotManager(ManagerBase):
    pass  # override methods below if needed


if __name__ == "__main__":
    run_manager_cli(BotManager)
```

Override points:
- `scrape()` — run the bot’s scraping pipeline (default: no-op)
- `generate()` — write domain/rules/nlu (default: no-op)
- `train()` — override for custom env/flags; base runs `rasa train`
- `restart()` — override for multi-service or custom flags; base restarts rasa tmux
- Hooks: `pre_train`, `post_train`, `pre_restart`, `post_restart`
- Helpers: `get_ports_row`, `get_rasa_port`, `get_action_port`, `get_tmux_session_names`, `_bot_dir`
