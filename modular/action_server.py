"""Run a Rasa SDK action server on loopback only."""
import sys
from rasa_sdk.endpoint import create_app

if __name__ == "__main__":
    package, port = sys.argv[1:]
    create_app(package).run(host="127.0.0.1", port=int(port), access_log=False)
