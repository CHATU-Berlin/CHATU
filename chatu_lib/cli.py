import argparse
import logging


def run_manager_cli(BotManagerClass) -> None:
    logging.basicConfig(
        format='%(asctime)s;%(levelname)s - %(message)s',
        level=logging.INFO,
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    parser = argparse.ArgumentParser(prog='Bot-Manager')
    parser.add_argument('bot', type=str)
    parser.add_argument('-i', '--initial_setup', action='store_true')
    parser.add_argument('-s', '--scrape', action='store_true')
    parser.add_argument('-g', '--generate', action='store_true')
    parser.add_argument('-t', '--train', action='store_true')
    parser.add_argument('-r', '--restart', action='store_true')
    parser.add_argument('-c', '--check', action='store_true')
    parser.add_argument('--check_server', type=str, default=None)
    args = parser.parse_args()

    manager = BotManagerClass(args.bot)
    manager.dispatch(
        initial_setup=args.initial_setup,
        scrape=args.scrape,
        generate=args.generate,
        train=args.train,
        restart=args.restart,
        check=args.check,
        check_server=args.check_server,
    )


