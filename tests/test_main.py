from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from starlette.requests import Request
from starlette.responses import PlainTextResponse

from api.lib import db
from api.main import app, redirect_apex_to_www


class DatabaseStartupTests(IsolatedAsyncioTestCase):
    async def test_lifespan_upgrades_database_before_serving(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "outages.sqlite"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute(
                    "CREATE TABLE main_records (id INTEGER PRIMARY KEY, "
                    "timestamp DATETIME NOT NULL, data TEXT NOT NULL, "
                    "reading_timestamp INTEGER NOT NULL)"
                )
            with patch.dict(os.environ, {"SQLITE_DATABASE_PATH": str(path)}):
                with self.assertLogs("uvicorn.error", level="INFO") as logs:
                    async with app.router.lifespan_context(app):
                        with closing(sqlite3.connect(path)) as connection:
                            self.assertEqual(
                                connection.execute("PRAGMA user_version").fetchone(), (1,)
                            )
                        with patch.object(db, "_initialize_database") as initialize:
                            db.get_table("main")
                            initialize.assert_not_called()
                self.assertEqual(
                    logs.output,
                    [
                        "INFO:uvicorn.error:Checking SQLite schema: user_version=0, expected=1",
                        "INFO:uvicorn.error:Upgraded SQLite schema from version 0 to 1",
                    ],
                )


class ApexRedirectTests(IsolatedAsyncioTestCase):
    async def test_apex_redirects_to_www_preserving_path_and_query(self) -> None:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "scheme": "https",
                "path": "/about/",
                "query_string": b"source=test",
                "headers": [(b"host", b"ispecookay.com")],
            }
        )
        response = await redirect_apex_to_www(request, self.call_next)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["location"],
            "https://www.ispecookay.com/about/?source=test",
        )

    async def test_www_hostname_is_not_redirected(self) -> None:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "scheme": "https",
                "path": "/version",
                "query_string": b"",
                "headers": [(b"host", b"www.ispecookay.com")],
            }
        )
        response = await redirect_apex_to_www(request, self.call_next)

        self.assertEqual(response.status_code, 200)

    async def call_next(self, request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")
