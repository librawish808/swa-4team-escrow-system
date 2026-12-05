"""Verify pooler TLS checks and prevent credential disclosure in diagnostics."""

import io
import json
import stat
import sys
import tempfile
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import configure_supabase as setup


class FakeConnection:
    def __init__(self, tls=True, apply_read_only=True, **overrides):
        self.pgconn = SimpleNamespace(ssl_in_use=tls)
        self.results = {
            "SELECT 1": (1,),
            "SHOW transaction_read_only": ("off",),
            "SHOW server_version": ("17.6",),
            "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()": (False,),
        }
        self.results.update(overrides)
        self.queries = []
        self.in_transaction = False
        self.apply_read_only = apply_read_only
        self.completed = False
        self.rolled_back = False

    @contextmanager
    def transaction(self):
        self.in_transaction = True
        try:
            yield
        except BaseException:
            self.rolled_back = True
            raise
        else:
            self.completed = True
        finally:
            self.in_transaction = False

    def execute(self, query):
        if not self.in_transaction:
            raise RuntimeError("The verification query must run in a transaction")
        self.queries.append(query)
        if query == "SET TRANSACTION READ ONLY":
            if self.apply_read_only:
                self.results["SHOW transaction_read_only"] = ("on",)
            return None
        if query == "SET LOCAL statement_timeout = '10s'":
            return None
        return SimpleNamespace(fetchone=lambda: self.results[query])


class ConnectionCheckTests(unittest.TestCase):
    def test_client_tls_passes_even_when_pooler_backend_leg_has_no_tls(self):
        connection = FakeConnection()
        self.assertEqual(setup.verify_connection(connection), "17.6")
        self.assertFalse(any("pg_stat_ssl" in q for q in connection.queries))

    def test_unencrypted_client_is_rejected_before_any_query(self):
        connection = FakeConnection(tls=False)
        with self.assertRaisesRegex(setup.SetupCheckError, "TLS"):
            setup.verify_connection(connection)
        self.assertEqual(connection.queries, [])

    def test_unexpected_probe_result_has_clear_diagnostic(self):
        with self.assertRaisesRegex(setup.SetupCheckError, "조회 결과"):
            setup.verify_connection(FakeConnection(**{"SELECT 1": None}))

    def test_read_write_session_is_rejected(self):
        with self.assertRaisesRegex(setup.SetupCheckError, "읽기 전용"):
            setup.verify_connection(FakeConnection(apply_read_only=False))

    def test_explicit_transaction_overrides_ignored_startup_options(self):
        connection = FakeConnection()
        self.assertEqual(connection.results["SHOW transaction_read_only"], ("off",))
        self.assertEqual(setup.verify_connection(connection), "17.6")
        self.assertEqual(connection.queries[0], "SET TRANSACTION READ ONLY")
        self.assertLess(
            connection.queries.index("SHOW transaction_read_only"),
            connection.queries.index("SELECT 1"),
        )
        self.assertTrue(connection.completed)
        self.assertFalse(connection.in_transaction)

    def test_probe_failure_rolls_back_transaction(self):
        connection = FakeConnection(**{"SELECT 1": None})
        with self.assertRaises(setup.SetupCheckError):
            setup.verify_connection(connection)
        self.assertTrue(connection.rolled_back)
        self.assertFalse(connection.completed)
        self.assertFalse(connection.in_transaction)

    def test_missing_version_has_clear_diagnostic(self):
        with self.assertRaisesRegex(setup.SetupCheckError, "버전"):
            setup.verify_connection(FakeConnection(**{"SHOW server_version": None}))

    def test_authenticated_credentials_survive_later_probe_failure_privately(self):
        connection = FakeConnection(apply_read_only=False)
        driver = SimpleNamespace(connect=lambda **kwargs: nullcontext(connection))
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "runtime").mkdir()
            (base / "runtime/prod-ca-2021.crt").touch()
            with (
                patch.object(setup, "BASE", base),
                patch.object(setup.getpass, "getpass", return_value="SYNTHETIC-SECRET"),
                patch.dict(sys.modules, {"psycopg": driver}),
                redirect_stdout(output),
                self.assertRaises(setup.SetupCheckError),
            ):
                setup.configure_on_server()
            config = base / "supabase.json"
            self.assertEqual(
                json.loads(config.read_text())["password"], "SYNTHETIC-SECRET"
            )
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
            self.assertFalse((base / "supabase-connection-check.json").exists())
            self.assertNotIn("SYNTHETIC-SECRET", output.getvalue())

    def test_unexpected_error_never_prints_its_sensitive_message(self):
        output = io.StringIO()
        with (
            patch("sys.argv", ["configure_supabase.py", "--server"]),
            patch("sys.stdin.isatty", return_value=True),
            redirect_stdout(output),
            patch.object(output, "isatty", return_value=True),
            patch.object(
                setup,
                "configure_on_server",
                side_effect=RuntimeError("SYNTHETIC-SECRET"),
            ),
        ):
            self.assertEqual(setup.main(), 1)
        self.assertNotIn("SYNTHETIC-SECRET", output.getvalue())
        self.assertIn("RuntimeError", output.getvalue())


if __name__ == "__main__":
    unittest.main()
