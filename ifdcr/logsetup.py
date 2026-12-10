"""Write a detailed log file per day in logs/ (send it when reporting a problem)."""
from __future__ import annotations

import logging
from datetime import date

from .paths import logs_dir


def setup_logging() -> None:
    path = logs_dir() / f"ifdcr_{date.today():%Y%m%d}.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
