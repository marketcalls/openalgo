"""The usage ledger's source column reaches an install that booked usage before it.

An existing ``ag_usage`` gains ``source`` with its rows and ids as they were;
a row whose source is certain (an engine safety Test, which counts as the
trader's) is given it, and every other earlier row reads as not recorded.
"""

import sys
from pathlib import Path

from sqlalchemy import inspect

from database.engine_factory import create_db_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_agent as migration  # noqa: E402

EARLIER_ROWS = (
    "INSERT INTO ag_usage (id, ts, kind, billing, conversation_id, input_tokens, output_tokens, "
    "cached_tokens, reasoning_tokens, cost_usd) VALUES "
    "(7, '2026-12-01 04:00:00', 'turn', 'metered', 1, 10, 5, 0, 0, 0.25), "
    "(9, '2026-12-02 04:00:00', 'safety_test', 'engine', NULL, 30, 3, 0, 0, NULL), "
    "(12, '2026-12-03 04:00:00', 'compaction', 'subscription', 1, 40, 4, 0, 0, NULL)"
)


def _usage(engine):
    with engine.connect() as connection:
        return connection.exec_driver_sql(
            "SELECT id, kind, billing, input_tokens, cost_usd, source FROM ag_usage ORDER BY id"
        ).all()


def test_an_install_from_before_sources_gains_them_and_keeps_its_rows(tmp_path):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'before.db').as_posix()}")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE ag_usage DROP COLUMN source")
            connection.exec_driver_sql(EARLIER_ROWS)
        assert "source" not in {
            column["name"] for column in inspect(engine).get_columns("ag_usage")
        }

        assert migration.apply(engine)

        assert _usage(engine) == [
            (7, "turn", "metered", 10, 0.25, None),
            (9, "safety_test", "engine", 30, None, "you"),
            (12, "compaction", "subscription", 40, None, None),
        ]
        assert migration.schema_drift(engine) == ([], [], [])
    finally:
        engine.dispose()


def test_running_it_twice_changes_nothing_more(tmp_path, capsys):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'twice.db').as_posix()}")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE ag_usage DROP COLUMN source")
            connection.exec_driver_sql(EARLIER_ROWS)
        assert migration.apply(engine)
        once = _usage(engine)
        capsys.readouterr()

        assert migration.apply(engine)

        assert _usage(engine) == once
        said = capsys.readouterr().out
        assert "earlier ag_usage rows their source" not in said
        assert "Nothing to do" in said
    finally:
        engine.dispose()


def test_a_source_already_recorded_is_never_rewritten(tmp_path):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'kept.db').as_posix()}")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ag_usage (id, ts, kind, billing, input_tokens, output_tokens, "
                "cached_tokens, reasoning_tokens, source) VALUES "
                "(3, '2026-12-01 04:00:00', 'safety_test', 'engine', 1, 1, 0, 0, 'routine')"
            )

        assert migration.apply(engine)

        assert _usage(engine) == [(3, "safety_test", "engine", 1, None, "routine")]
    finally:
        engine.dispose()
