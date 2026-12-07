import argparse
import base64
import configparser
import os
import subprocess
import sys
import tempfile
import logging
from pathlib import Path

from bottle import run

from .api import create_app
from .storage import Store


def process_message(store, message, test_mode=False, timeout=30):
    try:
        result = ""
        if not test_mode:
            logging.info("Запуск CLI для заявки №%s", message["uid"])
            result = convert(message["argument"], timeout)
        failure = ""
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result, failure = "", str(error)
    store.finish(message["uid"], result, failure)
    if failure:
        logging.warning(
            "Заявка №%s завершилась ошибкой: %s", message["uid"], failure,
        )
    else:
        logging.info("Результат заявки №%s сохранён", message["uid"])


def convert(argument, timeout):
    with tempfile.TemporaryDirectory(prefix="ean8-") as directory:
        source = Path(directory) / "input.json"
        source.write_text(argument, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        process = subprocess.run(
            [sys.executable, "-m", "ean8_service.cli", str(source)],
            capture_output=True, timeout=timeout, env=env,
        )
    if process.returncode:
        raise ValueError(process.stderr.decode("utf-8", errors="replace"))
    if not process.stdout.startswith(b"%PDF-"):
        raise ValueError("Утилита вернула данные без заголовка PDF")
    return base64.b64encode(process.stdout).decode("ascii")


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.ini")
    args = parser.parse_args()
    config = configparser.ConfigParser()
    if not config.read(args.config, encoding="utf-8"):
        parser.error(
            "Файл настроек не найден. Создайте его из config.example.ini"
        )
    options = config["server"]
    database = Path(args.config).resolve().parent / options["database"]
    store = Store(database)
    try:
        app = create_app(store, options["username"], options["password"])
        run(app, host=options["host"], port=options.getint("port"))
    finally:
        store.close()


if __name__ == "__main__":
    main()
