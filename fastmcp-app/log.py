import json
import logging
import logging.config
import os
import socket
from datetime import UTC, datetime

from config import environment_path
from contracts import JsonObject
from settings import DEFAULT_ENVIRONMENT, DEFAULT_LOG_LEVEL, DEFAULT_LOG_UNIT


class CustomFormatter(logging.Formatter):
    LEVELS = {
        logging.DEBUG: "[-]",
        logging.INFO: "[.]",
        logging.WARNING: "[*]",
        logging.ERROR: "[?]",
        logging.CRITICAL: "[!]",
    }

    def format(self, record: logging.LogRecord) -> str:
        original_levelname = record.levelname
        record.levelname = self.LEVELS.get(record.levelno, original_levelname)
        try:
            return super().format(record)
        finally:
            record.levelname = original_levelname


class StructuredLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        metadata = {
            key: getattr(record, key)
            for key in ("workspace", "agent", "task_id", "task_name", "run_id", "request_id")
            if hasattr(record, key)
        }
        extra = getattr(record, "extra", None)
        if isinstance(extra, dict):
            metadata.update(extra)
        result = {
            "timestamp": datetime.fromtimestamp(record.created, UTC)
            .isoformat()
            .replace("+00:00", "Z"),
            "service": getattr(record, "service", os.environ.get("LOG_UNIT") or DEFAULT_LOG_UNIT),
            "module": record.name,
            "level": record.levelname,
            "message": record.getMessage(),
            "environment": getattr(
                record, "environment", os.environ.get("ENVIRONMENT") or DEFAULT_ENVIRONMENT
            ),
            "hostname": socket.gethostname(),
            "metadata": json.dumps(metadata, default=str),
        }
        if record.exc_info:
            result["exception"] = self.formatException(record.exc_info)
        return json.dumps(result, default=str)


def configure_logging() -> str:
    level = (os.environ.get("LOG_LEVEL") or DEFAULT_LOG_LEVEL).upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
    handlers: dict[str, JsonObject] = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "console",
            "stream": "ext://sys.stderr",
        }
    }
    selected_handlers = ["console"]
    directory = environment_path("LOG_DIR")
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
        handlers["log_file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(directory / "tmuxbus.jsonl"),
            "maxBytes": 10 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "json_log",
            "encoding": "utf-8",
        }
        selected_handlers.append("log_file")
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "console": {
                    "()": CustomFormatter,
                    "format": "%(levelname)s %(asctime)s %(name)s: %(message)s",
                    "datefmt": "%d/%m/%Y %H:%M:%S%z",
                },
                "json_log": {"()": StructuredLogFormatter},
            },
            "handlers": handlers,
            "root": {"handlers": selected_handlers, "level": level},
            "loggers": {
                name: {"handlers": selected_handlers, "level": level, "propagate": False}
                for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastmcp", "mcp")
            },
        }
    )
    return level
