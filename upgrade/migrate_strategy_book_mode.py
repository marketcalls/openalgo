"""Idempotent migration for strategy book mode columns and strategy_deployments table."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv()

from database.strategy_book_db import init_strategy_book_db
from utils.logging import get_logger

logger = get_logger(__name__)


def migrate() -> None:
    """Ensure mode columns and strategy_deployments table exist."""
    init_strategy_book_db()
    logger.info("Strategy book mode and deployments migration complete")


if __name__ == "__main__":
    migrate()
