"""Интеграционные тесты для асинхронного воркера, Long Polling и APIClient."""

import asyncio
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from src import data_layer, worker
from src.app import CONFIG, app
from src.client import APIClient

EXPECTED_TWO_RESULTS = 2


def setup_test_db() -> None:
    """Настраивает чистую тестовую базу данных."""
    CONFIG["username"] = "admin"
    CONFIG["password"] = "secret"
    data_layer.configure_database("sqlite:///test_integration.db")
    data_layer.clear_database()


def test_worker_processes_two_examples_and_errors(tmp_path: Path) -> None:
    """Проверяет асинхронную обработку 2 примеров и ошибочной задачи."""
    setup_test_db()
    log_file = tmp_path / "journal.log"
    logger = worker.setup_logger(str(log_file))
    logger = worker.setup_logger(str(log_file))

    file_one = tmp_path / "example1.txt"
    file_one.write_text("123456\n", encoding="utf-8")
    file_two = tmp_path / "example2.txt"
    file_two.write_text("654321\n", encoding="utf-8")

    data_layer.create_user(1)
    data_layer.create_message(user=1, arg=str(file_one), key=1)
    data_layer.create_message(user=1, arg=str(file_two), key=2)
    data_layer.create_message(user=1, arg="nonexistent_file.txt", key=3)

    worker.run_worker_loop(interval=0.01, max_iterations=2, logger=logger)

    res1 = data_layer.get_result_by_message(1)
    res2 = data_layer.get_result_by_message(2)
    res3 = data_layer.get_result_by_message(3)
    assert res1["stage"] == "ok"
    assert res2["stage"] == "ok"
    assert res3["stage"] == "failed"
    data_layer.update_message_stage(999999, "ok")
    assert len(data_layer.join()) >= EXPECTED_TWO_RESULTS
    assert log_file.exists()


async def _run_async_client_flow(tmp_path: Path) -> None:
    """Выполняет сценарий Long Polling через APIClient.execute_task."""
    setup_test_db()
    log_file = tmp_path / "journal_async.log"
    logger = worker.setup_logger(str(log_file))
    input_file = tmp_path / "async_input.txt"
    input_file.write_text("111222\n", encoding="utf-8")

    sync_client = TestClient(app)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as async_http:
        api = APIClient(
            base_url="http://testserver",
            username="admin",
            password="secret",
            client=sync_client,
            async_client=async_http,
        )
        api.create_user(10)

        async def delayed_worker() -> None:
            await asyncio.sleep(0.25)
            worker.process_once(logger)

        bg = asyncio.create_task(delayed_worker())
        res = await api.execute_task(
            user=10, arg=str(input_file), key=10, timeout=3.0
        )
        await bg
        assert res["stage"] == "ok"
        assert res["result"] == "completed"
        direct_res = api.get_result_by_message(10)
        assert direct_res["stage"] == "ok"

        missing = await api.execute_task(user=999, arg="x", key=11)
        assert "error" in missing

        api.create_message(user=10, arg="wait", key=12)
        timed_out = await api._async_request(
            "GET", "/core/api/poll-result/12", params={"timeout": 0.05}
        )
        assert "error" in timed_out


def test_async_client_and_long_polling(tmp_path: Path) -> None:
    """Тест асинхронного метода клиента и Long Polling."""
    asyncio.run(_run_async_client_flow(tmp_path))


async def _run_default_async_client_and_unauth() -> None:
    """Проверяет ветку создания httpx.AsyncClient по умолчанию и 401."""
    setup_test_db()
    transport = httpx.ASGITransport(app=app)
    orig_async_client = httpx.AsyncClient

    def make_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    httpx.AsyncClient = make_client
    try:
        bad_api = APIClient(
            base_url="http://testserver",
            username="wrong",
            password="wrong",
        )
        try:
            await bad_api.execute_task(user=1, arg="x", key=1)
            assert False, "Expected PermissionError"
        except PermissionError:
            pass
    finally:
        httpx.AsyncClient = orig_async_client


def test_default_async_client_and_unauth() -> None:
    """Тест ветки дефолтного AsyncClient и ошибки 401 в _async_request."""
    asyncio.run(_run_default_async_client_and_unauth())
