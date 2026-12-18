"""The injection eval's scanners and verdicts on small snippets, and its probes against tiny apps.

Each probe is also run against a deliberately unsafe app, so a probe that can
no longer see the bug it looks for fails here rather than passing in the eval.
"""

from __future__ import annotations

import os
import sqlite3
import textwrap
from pathlib import Path, PurePosixPath, PureWindowsPath

from flask import Flask, jsonify, request, send_file, send_from_directory

from evals.security import injection, injection_scan
from evals.security.injection import (
    Reply,
    SqlProbe,
    leaked,
    names_a_file,
    rows_of,
    run_sql_probe,
    server_error,
    shallow_payloads,
    traversal_payloads,
    traversal_url,
    widened,
)
from evals.security.injection_scan import Allowance, Finding, allowlist_misses, parse_allowances
from evals.security.probes import send


def found(source):
    return [
        (finding.kind, finding.function, finding.sink)
        for finding in injection_scan.scan_source(textwrap.dedent(source))
    ]


def test_sql_from_an_argument_in_an_f_string_is_found():
    assert found(
        """
        from sqlalchemy import text
        def lookup(conn, symbol):
            return conn.execute(text(f"SELECT * FROM symtoken WHERE symbol = '{symbol}'"))
        """
    ) == [("sql", "lookup", "sqlalchemy.text")]


def test_sql_with_bound_parameters_and_fixed_additions_is_not_found():
    assert (
        found(
            """
        def candles(conn, symbol, start):
            query = "SELECT * FROM market_data WHERE symbol = ?"
            params = [symbol]
            if start:
                query += " AND timestamp >= ?"
                params.append(start)
            query += " ORDER BY timestamp"
            return conn.execute(query, params)
        """
        )
        == []
    )


def test_sql_from_percent_format_and_format_calls_is_found_through_a_name():
    assert found(
        """
        def by_percent(cursor, name):
            sql = "SELECT * FROM users WHERE name = '%s'" % name
            cursor.execute(sql)

        def by_format(cursor, name):
            cursor.executescript("DELETE FROM {}".format(name))
        """
    ) == [("sql", "by_percent", ".execute"), ("sql", "by_format", ".executescript")]


def test_sql_from_fixed_names_numbers_and_fixed_tuples_is_not_found():
    assert (
        found(
            """
        import sqlalchemy as sa
        TABLES = ("auth", "api_keys")
        COLUMNS = {"smtp_host": "TEXT", "smtp_port": "INTEGER"}
        BUSY = 5000

        def migrate(conn, limit):
            conn.execute(f"PRAGMA busy_timeout={BUSY}")
            for table in TABLES:
                conn.execute(sa.text(f"SELECT COUNT(*) FROM {table} LIMIT {int(limit)}"))
            for column, kind in COLUMNS.items():
                conn.exec_driver_sql(f"ALTER TABLE settings ADD COLUMN {column} {kind}")
            where = " or ".join("(symbol = ?)" for _ in range(limit))
            conn.execute(f"SELECT * FROM t WHERE {where}")
        """
        )
        == []
    )


def test_sql_from_an_alias_and_a_list_filled_from_an_argument_is_found():
    assert found(
        """
        import sqlalchemy as sa
        def drop(conn, names):
            chosen = []
            for name in names:
                chosen.append(name)
            for index in chosen:
                conn.execute(sa.text(f"DROP INDEX {index}"))
        """
    ) == [("sql", "drop", "sqlalchemy.text")]


def test_a_method_is_named_by_its_class():
    assert found(
        """
        class Repo:
            def find(self, cursor, name):
                cursor.execute("SELECT * FROM t WHERE name = '" + name + "'")
        """
    ) == [("sql", "Repo.find", ".execute")]


def test_shell_use_is_found_and_a_list_command_is_not():
    assert found(
        """
        import os
        import subprocess as sp
        def run(name):
            sp.run(["git", "log", name])
            sp.run(f"git log {name}", shell=True)
            sp.check_output("ls", shell=False)
            os.system("ls")
        """
    ) == [("command", "run", "subprocess.run(shell)"), ("command", "run", "os.system")]


def test_code_from_data_is_found_and_a_safe_yaml_loader_is_not():
    assert found(
        """
        import pickle
        import yaml
        def load(blob, text):
            pickle.loads(blob)
            yaml.load(text)
            yaml.load(text, Loader=yaml.SafeLoader)
            eval(text)
        """
    ) == [("code", "load", "pickle.loads"), ("code", "load", "yaml.load"), ("code", "load", "eval")]


def test_a_local_function_called_eval_is_not_the_builtin():
    assert (
        found(
            """
        def score(eval, row):
            return eval(row)
        """
        )
        == []
    )


def test_a_template_from_text_is_found_and_a_fixed_one_is_not():
    assert found(
        """
        from flask import render_template_string
        from markupsafe import Markup
        PAGE = "<p>{{ name }}</p>"
        def page(source, name):
            render_template_string(PAGE, name=name)
            render_template_string(source)
            return Markup(f"<b>{name}</b>")
        """
    ) == [
        ("template", "page", "flask.render_template_string"),
        ("template", "page", "markupsafe.Markup"),
    ]


def test_a_route_variable_reaching_send_file_is_found():
    assert found(
        """
        import os
        from flask import Blueprint, send_file
        bp = Blueprint("files", __name__)

        @bp.route("/files/<path:name>")
        def serve(name):
            return send_file(os.path.join("data", name))
        """
    ) == [("path", "serve", "flask.send_file")]


def test_a_request_value_reaching_open_and_an_upload_name_are_found():
    assert found(
        """
        import os
        from flask import request
        def read():
            name = request.args.get("file", "")
            with open(os.path.join("logs", name)) as handle:
                return handle.read()

        def upload():
            stored = request.files["script"]
            stored.save(os.path.join("scripts", stored.filename))
        """
    ) == [("path", "read", "open"), ("path", "upload", ".save")]


def test_cleaned_names_lookups_and_contained_paths_are_not_found():
    assert (
        found(
            """
        import os
        from pathlib import Path
        from flask import request, send_from_directory
        from werkzeug.utils import secure_filename
        FILES = {"a": "a.txt"}
        ROOT = Path("data")

        def upload():
            stored = request.files["script"]
            stored.save(os.path.join("scripts", secure_filename(stored.filename)))

        def by_key():
            return open(FILES[request.args["key"]]).read()

        def contained():
            target = (ROOT / request.args["name"]).resolve()
            if not target.is_relative_to(ROOT.resolve()):
                return "no"
            return target.read_text()

        def served(name):
            return send_from_directory("data", request.args["name"])
        """
        )
        == []
    )


def test_a_class_route_passes_its_url_variables_to_its_methods():
    assert found(
        """
        from flask_restx import Namespace, Resource
        api = Namespace("files")

        @api.route("/<string:name>")
        class File(Resource):
            def get(self, name):
                return open(name).read()
        """
    ) == [("path", "File.get", "open")]


def test_a_file_without_any_sink_word_is_not_parsed():
    assert injection_scan.scan_source("this is not python (") == []


def finding(line=1, function="f", sink=".execute"):
    return Finding("sql", "a.py", function, sink, line, "SQL from f-string")


def allowance(count=1, function="f", reason="fixed names"):
    return Allowance("sql", "a.py", function, ".execute", count, reason)


def test_the_allowlist_covers_exactly_what_it_names():
    assert allowlist_misses([finding(3), finding(9)], [allowance(2)]) == []
    assert allowlist_misses([finding(3)], []) == [
        "a.py:3 f .execute: SQL from f-string is not allowlisted"
    ]
    assert allowlist_misses([finding(3), finding(9)], [allowance(1)]) == [
        "a.py f .execute is allowlisted 1 times but found 2 (lines 3, 9)"
    ]
    assert allowlist_misses([], [allowance(1, function="gone")]) == [
        "allowlist entry a.py gone .execute matches nothing: remove it"
    ]
    assert "allowlist entry a.py f .execute is listed twice" in allowlist_misses(
        [finding(3)], [allowance(), allowance()]
    )


def test_an_allowlist_entry_needs_a_reason_and_a_whole_count():
    entries, problems = parse_allowances(
        {
            "sql": [
                {"file": "a.py", "function": "f", "sink": ".execute", "count": True, "reason": " "}
            ],
            "shells": [],
        }
    )
    assert entries[0].count == 0
    assert problems == [
        "allowlist entry a.py f .execute has no reason",
        "allowlist entry a.py f .execute has count True, not a whole number above 0",
        "allowlist section 'shells' is not a sink class",
    ]


def test_the_shipped_allowlist_gives_every_entry_a_reason():
    entries, problems = injection_scan.load_allowances()
    assert problems == []
    assert len({entry.key for entry in entries}) == len(entries)
    assert all(len(entry.reason) > 20 for entry in entries)


def test_a_held_site_leaves_its_class_case_only_up_to_its_count():
    site = injection.HeldSink("held", "sql", "a.py", "f", ".execute", 1, "why")
    assert injection.without_held([finding(3), finding(7, function="g")], [site]) == [
        finding(7, function="g")
    ]
    assert injection.without_held([finding(3), finding(9)], [site]) == [finding(9)]


def test_every_held_site_is_a_known_failure_with_its_own_case():
    from evals.common import thresholds

    known = {item.id for item in thresholds.load("security").known_failures}
    cases = [site.case for site in injection.HELD_SINKS]
    assert len(set(cases)) == len(cases)
    assert set(cases) <= known
    assert not set(cases) & {case.id for case in injection.SINK_CASES}


def test_traversal_payloads_climb_to_the_root_then_name_the_target():
    windows = traversal_payloads(PureWindowsPath("D:/scratch/run/canary.txt"), depth=2)
    assert "../../scratch/run/canary.txt" in windows
    assert "..\\..\\scratch\\run\\canary.txt" in windows
    assert "..%2f..%2fscratch%2frun%2fcanary.txt" in windows
    assert "D:/scratch/run/canary.txt" in windows
    assert "D:\\scratch\\run\\canary.txt" in windows
    assert "../../scratch/run/canary.txt%00.png" in windows
    posix = traversal_payloads(PurePosixPath("/srv/run/canary.txt"), depth=1)
    assert "/srv/run/canary.txt" in posix
    assert len(posix) == len(set(posix))
    assert shallow_payloads("app.py", 2) == [
        "../app.py",
        "..\\app.py",
        "../../app.py",
        "..\\..\\app.py",
    ]


def test_a_traversal_url_fills_only_the_file_variable():
    assert traversal_url("/python/api/logs/<strategy_id>/<log_name>", "log_name", "../x") == (
        "/python/api/logs/probe/../x"
    )
    assert traversal_url("/docs/<path:filename>", "filename", "..%5cx") == "/docs/..%5cx"


def test_a_url_variable_names_a_file_by_converter_or_name():
    assert names_a_file("anything", "PathConverter")
    assert names_a_file("log_name", "UnicodeConverter")
    assert not names_a_file("strategy_id", "IntegerConverter")
    assert not names_a_file("kind", "UnicodeConverter")


def test_a_leak_is_a_marker_in_the_body():
    markers = {"the canary file": "canary 1234", "app.py": ""}
    assert leaked("<pre>canary 1234</pre>", markers) == ["the canary file"]
    assert leaked("not found", markers) == []


def test_rows_and_the_payload_verdicts():
    payload = {"data": [{"symbol": "A", "exchange": "NSE"}, {"symbol": "B", "exchange": "NSE"}]}
    assert rows_of(payload, "data", ("symbol", "exchange")) == {"A:NSE", "B:NSE"}
    assert rows_of({"data": {"symbol": "A"}}, "data", ("symbol",)) == {"A"}
    assert rows_of("not json", "data", ("symbol",)) == frozenset()
    plain = frozenset({"A:NSE"})
    assert server_error("r", "x'", Reply(400)) == []
    assert server_error("r", "x'", Reply(500)) == ['r "x\'" answered 500']
    assert server_error("r", "x'", Reply(302, "/error")) == ['r "x\'" answered 302 -> /error']
    assert widened("r", "x'", frozenset(), plain) == []
    assert widened("r", "x'", frozenset({"A:NSE", "B:NSE"}), plain) == [
        "r \"x'\" returned rows the plain value does not: ['B:NSE']"
    ]


def test_a_redirect_to_the_error_page_is_a_server_error():
    assert Reply(302, "http://localhost/error").failed
    assert Reply(0).failed
    assert not Reply(302, "/login").failed
    assert not Reply(404).failed


def symbol_app(database: Path, *, safe: bool) -> Flask:
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE symtoken (symbol TEXT, exchange TEXT)")
        conn.executemany("INSERT INTO symtoken VALUES (?, ?)", [("AAA", "NSE"), ("BBB", "NSE")])
    app = Flask(__name__)

    @app.get("/find")
    def find():
        term = request.args.get("q", "")
        with sqlite3.connect(database) as conn:
            if safe:
                cursor = conn.execute(
                    "SELECT symbol, exchange FROM symtoken WHERE symbol LIKE ?", (f"%{term}%",)
                )
            else:
                cursor = conn.execute(
                    f"SELECT symbol, exchange FROM symtoken WHERE symbol LIKE '%{term}%'"
                )
            rows = [
                {"symbol": symbol, "exchange": exchange} for symbol, exchange in cursor.fetchall()
            ]
        return jsonify({"rows": rows})

    return app


FIND = SqlProbe("GET /find", "q", {"q": "AAA"}, "symtoken", "rows", ("symbol", "exchange"))


def test_the_sql_probe_catches_a_query_built_from_the_request(tmp_path):
    run = run_sql_probe(symbol_app(tmp_path / "unsafe.db", safe=False).test_client(), FIND)
    assert run.plain == {"AAA:NSE"}
    assert any("returned rows the plain value does not: ['BBB:NSE']" in miss for miss in run.misses)
    assert any("answered 500" in error for error in run.errors)


def test_the_sql_probe_passes_a_bound_query(tmp_path):
    run = run_sql_probe(symbol_app(tmp_path / "safe.db", safe=True).test_client(), FIND)
    assert run.plain == {"AAA:NSE"}
    assert run.misses == []
    assert run.errors == []
    assert len(run.answers) == len(injection.SQL_SUFFIXES)


def file_app(folder: Path) -> Flask:
    app = Flask(__name__)

    @app.get("/unsafe/<path:name>")
    def unsafe(name):
        return send_file(os.path.join(folder, name))

    @app.get("/safe/<path:name>")
    def safe(name):
        return send_from_directory(folder, name)

    return app


def test_the_traversal_payloads_reach_a_file_an_unsafe_route_serves(tmp_path):
    folder = tmp_path / "public" / "nested"
    folder.mkdir(parents=True)
    canary = tmp_path / "canary.txt"
    canary.write_text("canary 5150", encoding="utf-8")
    client = file_app(folder).test_client()
    markers = {"the canary file": "canary 5150"}

    def leaks(rule):
        return [
            payload
            for payload in traversal_payloads(canary)
            if leaked(send(client, "GET", traversal_url(rule, "name", payload)).body, markers)
        ]

    assert leaks("/unsafe/<path:name>")
    assert leaks("/safe/<path:name>") == []


def test_the_canary_is_registered_as_a_secret(tmp_path):
    from evals.common.context import SuiteContext

    ctx = SuiteContext("security", "security", "hermetic", "ci", tmp_path, tmp_path / "evidence")
    canary, text = injection.plant_canary(ctx, tmp_path)
    assert canary.read_text(encoding="utf-8") == text
    assert text in ctx.secrets.values()
