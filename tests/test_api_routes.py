import asyncio
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from api.main import app


class ApiRouteTests(IsolatedAsyncioTestCase):
    async def get(self, path: str, query: bytes = b"") -> tuple[int, bytes]:
        messages = []
        request_sent = False

        async def receive():
            nonlocal request_sent
            if request_sent:
                await asyncio.Event().wait()
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "method": "GET",
                "scheme": "http",
                "path": path,
                "root_path": "",
                "query_string": query,
                "headers": [],
            },
            receive,
            send,
        )
        status = next(m["status"] for m in messages if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
        return status, body

    async def test_current_routes_to_latest_saved_status(self):
        with patch("api.peco.db.get_table", return_value="main"), patch(
            "api.peco.db.get_latest_item", return_value={"CustomersOut": 42}
        ):
            status, body = await self.get("/api/current")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"CustomersOut": 42})

    async def test_recent_passes_window_to_history(self):
        with patch("api.peco.history.get_recent", return_value={"recent": []}) as recent:
            for query, seconds in [(b"", 3600), (b"seconds=2592000", 2592000)]:
                with self.subTest(query=query):
                    status, body = await self.get("/api/recent", query)
                    self.assertEqual(status, 200)
                    self.assertEqual(json.loads(body), {"recent": []})
                    recent.assert_called_with(seconds)

    async def test_stats_returns_empty_summary_successfully(self):
        result = {"sample_count": 0, "customers_impacted": {"mean": None}}
        with patch("api.peco.stats.get_stats", return_value=result) as summary:
            status, body = await self.get("/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), result)
        summary.assert_called_once_with()

    async def test_recent_preserves_invalid_parameter_responses(self):
        with patch("api.peco.history.get_recent") as recent:
            for query in [b"seconds=0", b"seconds=2592001", b"seconds=invalid", b"num=1"]:
                with self.subTest(query=query):
                    status, _ = await self.get("/api/recent", query)
                    self.assertEqual(status, 422)
            recent.assert_not_called()

    async def test_old_routes_are_removed(self):
        for path in ["/peco", "/peco/recent"]:
            with self.subTest(path=path):
                status, _ = await self.get(path)
                self.assertEqual(status, 404)
