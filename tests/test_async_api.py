import asyncio
import json
import sys
import runpy
import multiprocessing
import pytest
import subprocess

from http import HTTPStatus
from threading import Thread
from wsgiref.simple_server import make_server
from urllib.error import HTTPError
from subprocess import CompletedProcess
from unittest.mock import patch
from xml.etree import ElementTree as et

from ean8_service.api import create_app
from ean8_service.client import ApiClient
from ean8_service.storage import Store
from ean8_service.worker import main as worker_main
from ean8_service.server import process_message
from ean8_service.xmlio import serialize
from ean8_service import server
from ean8_service import cli

SUCCESS = 0
INPUT_ERROR = 2
COMPLETED = 1
TEST_PORT = 8123


@pytest.fixture
def live_client(tmp_path):
    database = tmp_path / "jobs.sqlite"
    store = Store(database)
    (tmp_path / "config.ini").write_text(
        "[server]\ndatabase=jobs.sqlite\ninterval=1\ntimeout=10\n",
        encoding="utf-8",
    )
    try:
        app = create_app(store, "student", "test")
        with make_server("127.0.0.1", 0, app) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                context = multiprocessing.get_context("spawn")
                stop = context.Event()
                worker = context.Process(
                    target=worker_main, args=(tmp_path / "config.ini", stop),
                )
                worker.start()
                try:
                    url = f"http://127.0.0.1:{server.server_port}"
                    yield ApiClient(url, "student", "test")
                finally:
                    stop.set()
                    worker.join(timeout=10)
                    if worker.is_alive():
                        worker.terminate()
                        worker.join()
                    assert worker.exitcode == SUCCESS
            finally:
                server.shutdown()
                thread.join()
    finally:
        store.close()


def test_run_task_returns_pdf(live_client):
    account = live_client.post_account_submit("127.0.0.1").findtext("uid")
    argument = json.dumps({"codes": ["1234567"]})
    pdf = asyncio.run(asyncio.wait_for(
        live_client.run_task(account, argument), timeout=20,
    ))
    assert pdf.startswith(b"%PDF-")
    messages = live_client.get_message_collect(account)
    message, = messages
    assert message.findtext("completed") == "1"


def test_run_task_reports_failure():
    replies = iter([
        b"<record><uid>1</uid></record>",
        ("<records><record><status>failed</status>"
         "<failure>Ошибка вычисления</failure></record></records>").encode(),
    ])

    def transport(method, path, body, headers):
        return next(replies)

    client = ApiClient("", "student", "test", transport)
    with pytest.raises(RuntimeError, match="Ошибка вычисления"):
        asyncio.run(asyncio.wait_for(
            client.run_task(1, json.dumps({"codes": ["1234567"]})),
            timeout=10,
        ))


def test_run_task_retries_same_message_after_empty_reply():
    requests = []
    replies = iter([
        b"<record><uid>12</uid></record>",
        b"<records/>",
        b"<records><record><status>succeeded</status>"
        b"<result>JVBERi0=</result></record></records>",
    ])

    def transport(method, path, body, headers):
        requests.append((method, path))
        return next(replies)

    client = ApiClient("", "student", "test", transport)
    pdf = asyncio.run(client.run_task(1, json.dumps({"codes": ["1234567"]})))

    submit, first_poll, second_poll = requests
    method, path = submit
    assert method == "POST"
    route, _, _ = path.partition("?")
    assert route == "/core/api/message-submit"
    assert first_poll == ("GET", "/core/api/feedback-collect/12?wait=5")
    assert second_poll == first_poll
    assert pdf == b"%PDF-"


def test_run_task_rejects_non_pdf_result():
    replies = iter([
        b"<record><uid>1</uid></record>",
        b"<records><record><status>succeeded</status>"
        b"<result>dGV4dA==</result></record></records>",
    ])

    def transport(method, path, body, headers):
        return next(replies)

    client = ApiClient("", "student", "test", transport)
    with pytest.raises(ValueError, match="В ответе нет PDF"):
        asyncio.run(client.run_task(1, json.dumps({"codes": ["1234567"]})))


def test_worker_saves_failure_for_invalid_json(tmp_path):
    store = Store(tmp_path / "jobs.sqlite")
    try:
        account = store.create("account", ip="127.0.0.1")
        message = store.create(
            "message",
            account=account["uid"],
            argument="{",
            completed=0,
        )

        process_message(store, message)

        uid = message["uid"]
        saved_message = store.inspect("message", uid)
        feedback = store.collect("feedback", message=uid)

        assert saved_message["completed"] == COMPLETED
        item, = feedback
        assert item["status"] == "failed"
        assert item["failure"].strip()
        assert item["result"] == ""
    finally:
        store.close()


def test_server_reports_missing_config(tmp_path, monkeypatch, capsys):
    missing_config = tmp_path / "missing.ini"
    args = ["ean8-server", "--config", str(missing_config)]
    monkeypatch.setattr(sys, "argv", args)

    with pytest.raises(SystemExit) as error:
        server.main()

    assert error.value.code == INPUT_ERROR
    assert "Файл настроек не найден" in capsys.readouterr().err


def test_server_starts_with_config(tmp_path, monkeypatch):
    config_path = tmp_path / "config.ini"
    config_path.write_text(
        "[server]\n"
        "database=jobs.sqlite\n"
        "username=student\n"
        "password=test\n"
        "host=127.0.0.1\n"
        "port=8123\n",
        encoding="utf-8",
    )

    args = ["ean8-server", "--config", str(config_path)]
    monkeypatch.setattr(sys, "argv", args)

    calls = []

    def fake_run(app, host, port):
        calls.append((host, port))

    monkeypatch.setattr(server, "run", fake_run)
    server.main()

    assert calls == [("127.0.0.1", TEST_PORT)]
    assert (tmp_path / "jobs.sqlite").is_file()


def test_feedback_rejects_wait_over_limit(live_client):
    with pytest.raises(HTTPError) as error:
        live_client.get_feedback_collect(1, wait=21)

    assert error.value.code == HTTPStatus.BAD_REQUEST
    body = error.value.read().decode("utf-8")
    assert "wait must be between 0 and 20 seconds" in body


def test_finish_rejects_missing_message(tmp_path):
    store = Store(tmp_path / "jobs.sqlite")
    try:
        with pytest.raises(ValueError, match="Record not found"):
            store.finish(uid=1, result="example", failure="")

        assert store.collect("feedback") == []
    finally:
        store.close()


def test_modify_rejects_missing_message(tmp_path):
    store = Store(tmp_path / "jobs.sqlite")
    try:
        with pytest.raises(ValueError, match="Record not found"):
            store.modify("message", 1, {"timestamp": 123})
    finally:
        store.close()


def test_convert_rejects_output_without_pdf_header():
    reply = CompletedProcess(
        args=["ean8-cli"],
        returncode=0,
        stdout=b"plain text",
        stderr=b"",
    )

    with patch.object(server.subprocess, "run", return_value=reply):
        with pytest.raises(ValueError, match="без заголовка PDF"):
            server.convert('{"codes": ["1234567"]}', timeout=10)


def test_serialize_none_returns_empty_response():
    xml = serialize(None)
    root = et.fromstring(xml)

    assert root.tag == "response"
    assert root.text is None
    assert not list(root)


def test_server_module_reports_missing_config(tmp_path):
    missing_config = tmp_path / "missing.ini"
    command = [
        sys.executable,
        "-m",
        "ean8_service.server",
        "--config",
        str(missing_config),
    ]

    result = subprocess.run(command, capture_output=True, timeout=10)

    assert result.returncode == INPUT_ERROR
    assert b"--config" in result.stderr


def test_cli_reports_missing_input(tmp_path, monkeypatch, capsys):
    missing_input = tmp_path / "input.json"
    monkeypatch.setattr(sys, "argv", ["ean8-cli", str(missing_input)])

    exit_code = cli.main()

    assert exit_code == INPUT_ERROR
    assert "input.json" in capsys.readouterr().err


def test_worker_module_waits_when_queue_is_empty(tmp_path, monkeypatch):
    config_path = tmp_path / "config.ini"
    config_path.write_text(
        "[server]\n"
        "database=jobs.sqlite\n"
        "interval=3\n"
        "timeout=10\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delitem(sys.modules, "ean8_service.worker", raising=False)

    with patch("time.sleep", side_effect=KeyboardInterrupt) as sleep:
        with pytest.raises(KeyboardInterrupt):
            runpy.run_module("ean8_service.worker", run_name="__main__")

    sleep.assert_called_once_with(3)


def test_process_message_in_test_mode_skips_cli(tmp_path):
    store = Store(tmp_path / "jobs.sqlite")
    try:
        account = store.create("account", ip="127.0.0.1")
        message = store.create(
            "message",
            account=account["uid"],
            argument='{"codes": ["1234567"]}',
            completed=0,
        )
        uid = message["uid"]

        with patch.object(server, "convert") as convert:
            process_message(store, message, test_mode=True)

        convert.assert_not_called()
        assert store.inspect("message", uid)["completed"] == COMPLETED
        item, = store.collect("feedback", message=uid)
        assert item["status"] == "succeeded"
        assert item["result"] == ""
    finally:
        store.close()
