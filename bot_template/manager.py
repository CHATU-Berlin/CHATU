from chatu.chatu_lib import ManagerBase
from chatu.chatu_lib.cli import run_manager_cli


class BotManager(ManagerBase):
    pass


if __name__ == "__main__":
    run_manager_cli(BotManager)


