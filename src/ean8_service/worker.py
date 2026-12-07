import time
import configparser
import logging
import sys

from pathlib import Path
from .storage import Store
from .server import process_message


def run_worker(store, interval, timeout, stop_event=None):
    while stop_event is None or not stop_event.is_set():
        messages = store.collect("message", completed=0)
        if not messages:
            logging.info(
                "Очередь пуста. Следующая проверка через %s с", interval,
            )
            time.sleep(interval)
            continue

        for message in messages:
            logging.info("Начинаю обработку заявки №%s", message["uid"])
            process_message(store, message, timeout=timeout)


def main(config_file="config.ini", stop_event=None):
    config_path = Path(config_file).resolve()
    config = configparser.ConfigParser()
    config.read(config_path, encoding="utf-8")
    options = config["server"]
    interval = options.getint("interval")
    timeout = options.getint("timeout")
    database = config_path.parent / options["database"]
    store = Store(database)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    try:
        run_worker(store, interval, timeout, stop_event)
    finally:
        store.close()


if __name__ == "__main__":
    main()
