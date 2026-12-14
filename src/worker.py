"""Фоновый процесс-воркер для асинхронного выполнения вычислительных задач."""

import argparse
import logging
import subprocess
import sys
import time

from src import data_layer

RETURN_CODE_OK = 0
DEFAULT_POLL_INTERVAL = 2.0
ZERO_COUNT = 0
JOURNAL_FILE = "journal.log"


def setup_logger(log_path: str = JOURNAL_FILE) -> logging.Logger:
    """Настраивает логгер для записи этапов выполнения в journal.log."""
    logger = logging.getLogger("barcode_worker")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(log_path, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def run_barcode_task(arg: str) -> tuple[str, str]:
    """Выполняет генерацию штрих-кода через CLI-утилиту."""
    cmd = [sys.executable, "src/bar.py", "--input", arg]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode == RETURN_CODE_OK:
        return "completed", ""
    err = proc.stderr.strip() or proc.stdout.strip()
    return "failed", err


def process_message(msg: dict, logger: logging.Logger) -> None:
    """Обрабатывает одну вычислительную задачу согласно диаграмме."""
    msg_key = msg["key"]
    logger.info("Задача key=%s переведена в статус processing", msg_key)
    data_layer.update_message_stage(msg_key, "processing")

    res_text, err_text = run_barcode_task(msg["arg"])
    if res_text == "completed":
        data_layer.create_result(
            message=msg_key, result=res_text, stage="ok", error=""
        )
        data_layer.update_message_stage(msg_key, "ok")
        logger.info("Задача key=%s выполнена успешно (stage=ok)", msg_key)
        return

    data_layer.create_result(
        message=msg_key, result=res_text, stage="failed", error=err_text
    )
    data_layer.update_message_stage(msg_key, "failed")
    logger.error(
        "Задача key=%s завершилась с ошибкой (stage=failed): %s",
        msg_key,
        err_text,
    )


def process_once(logger: logging.Logger) -> bool:
    """Выполняет один проход поиска и обработки невыполненных задач."""
    tasks = data_layer.get_pending_messages()
    if not tasks:
        return False
    logger.info("Найдено невыполненных задач: %s", len(tasks))
    for msg in tasks:
        process_message(msg, logger)
    return True


def run_worker_loop(
    interval: float = DEFAULT_POLL_INTERVAL,
    max_iterations: int | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Основной цикл фонового процесса проверки и выполнения задач."""
    active_logger = logger or setup_logger()
    active_logger.info(
        "Запуск фонового процесса с интервалом %s сек", interval
    )
    iteration = ZERO_COUNT
    while max_iterations is None or iteration < max_iterations:
        has_work = process_once(active_logger)
        if not has_work:
            active_logger.info(
                "Невыполненных задач нет, ожидание %s сек", interval
            )
            time.sleep(interval)
        iteration += 1


def main() -> None:
    """Точка входа для запуска фонового процесса из командной строки."""
    parser = argparse.ArgumentParser(description="Barcode Async Worker")
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Интервал опроса БД в секундах (N)",
    )
    parser.add_argument(
        "--db-url",
        default="",
        help="Необязательный URL базы данных",
    )
    args = parser.parse_args()
    if args.db_url:
        data_layer.configure_database(args.db_url)
    run_worker_loop(interval=args.interval)


if __name__ == "__main__":
    main()
