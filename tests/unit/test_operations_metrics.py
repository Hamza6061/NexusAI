"""Fixed cardinality, atomic snapshots, histogram boundaries and tracing."""

from concurrent.futures import ThreadPoolExecutor
from unittest import IsolatedAsyncioTestCase, TestCase

from nexusai.api.middleware import RequestTracingMiddleware
from nexusai.core.operations_metrics import (
    HTTP_GROUPS,
    LATENCY_BOUNDS_MS,
    OperationsMetrics,
    http_group,
)


class OperationsMetricsTests(TestCase):
    def test_paths_are_grouped_without_storing_dynamic_labels(self):
        self.assertEqual(http_group("/health"), "health")
        self.assertEqual(http_group("/api/v1/chat"), "chat")
        self.assertEqual(http_group("/api/v1/chat/stream"), "chat_stream")
        self.assertEqual(http_group("/api/v1/documents/private-id"), "documents")
        self.assertEqual(http_group("/api/v1/private-id"), "other_api")
        for path in (
            "/",
            "/workspace.js",
            "/api/v1/admin/metrics",
            "/api/v1/admin/context",
            "/api/v1/workspace/context",
        ):
            with self.subTest(path=path):
                self.assertIsNone(http_group(path))

    def test_histogram_status_and_snapshot_isolation(self):
        metrics = OperationsMetrics()
        for status, complete, duration in (
            (200, True, 10),
            (302, True, 11),
            (429, True, 50),
            (500, True, 60_001),
            (200, False, 5),
            (None, False, 100),
            (199, True, 0),
        ):
            metrics.record_http("chat", status, complete, duration)
        metrics.record_http("private-identifier", 200, True, 10)
        metrics.record_http("chat", 200, True, float("nan"))
        metrics.record_http("chat", 200, True, -1)
        value = metrics.snapshot()
        self.assertEqual(set(value["http"]), set(HTTP_GROUPS))
        chat = value["http"]["chat"]
        self.assertEqual(chat["requests"], 7)
        self.assertEqual(chat["rate_limited"], 1)
        self.assertEqual(
            chat["outcomes"],
            {"2xx": 1, "3xx": 1, "4xx": 1, "5xx": 1, "other": 1, "incomplete": 2},
        )
        self.assertEqual(sum(chat["latency_buckets"]), 7)
        self.assertEqual(chat["latency_buckets"][0], 3)
        self.assertEqual(chat["latency_buckets"][1], 2)
        self.assertEqual(chat["latency_buckets"][-1], 1)
        self.assertIsNone(chat["p95_upper_ms"])
        self.assertEqual(chat["max_ms"], 60001)
        self.assertAlmostEqual(
            chat["mean_ms"], (10 + 11 + 50 + 60001 + 5 + 100) / 7, places=3
        )
        self.assertIsNone(value["http"]["health"]["mean_ms"])
        metrics.record_http("health", 200, True, 50)
        self.assertEqual(metrics.snapshot()["http"]["health"]["p95_upper_ms"], 50)
        chat["outcomes"]["2xx"] = 999
        chat["latency_buckets"][0] = 999
        self.assertEqual(metrics.snapshot()["http"]["chat"]["outcomes"]["2xx"], 1)
        self.assertEqual(
            metrics.snapshot()["latency_bounds_ms"], list(LATENCY_BOUNDS_MS)
        )

    def test_concurrent_http_and_agent_updates(self):
        metrics = OperationsMetrics()

        def record(_):
            metrics.record_http("chat", 200, True, 55)
            metrics.record_chat(
                mode="agent_native",
                answered=True,
                routing_reason="computation_intent",
                agent_model_calls=3,
                tool_steps=(
                    ("calculate", "completed"),
                    ("describe_numbers", "rejected"),
                ),
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(record, range(200)))
        metrics.record_chat(
            mode="general",
            answered=False,
            routing_reason=None,
            agent_model_calls=0,
            tool_steps=(),
        )
        metrics.record_chat(
            mode="private-identifier",
            answered=True,
            routing_reason="private-routing",
            agent_model_calls=0,
            tool_steps=(),
        )
        metrics.record_chat_stream_error()
        value = metrics.snapshot()
        self.assertEqual(value["http"]["chat"]["requests"], 200)
        self.assertEqual(value["http"]["chat"]["mean_ms"], 55)
        self.assertEqual(value["http"]["chat"]["p95_upper_ms"], 100)
        self.assertEqual(
            value["agent"]["agent_native"],
            {"results": 200, "model_calls": 600, "tool_attempts": 400},
        )
        self.assertEqual(value["tools"]["calculate"]["completed"], 200)
        self.assertEqual(value["tools"]["describe_numbers"]["rejected"], 200)
        self.assertEqual(value["routing"]["computation_intent"], 200)
        self.assertEqual(value["chat"]["general"]["not_answered"], 1)
        self.assertEqual(value["chat_stream_errors"], 1)
        self.assertNotIn("private-identifier", str(value))
        self.assertNotIn("private-routing", str(value))
        self.assertEqual(OperationsMetrics().snapshot()["http"]["chat"]["requests"], 0)


class TracingMetricsTests(IsolatedAsyncioTestCase):
    async def test_interrupted_response_counted_once(self):
        metrics = OperationsMetrics()

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send(
                {"type": "http.response.body", "body": b"private", "more_body": True}
            )
            raise RuntimeError("interrupted")

        async def receive():
            return {"type": "http.request", "body": b""}

        sent = []

        async def send(message):
            sent.append(message)

        middleware = RequestTracingMiddleware(app, metrics=metrics)
        with self.assertRaises(RuntimeError):
            await middleware(
                {"type": "http", "method": "POST", "path": "/api/v1/chat/stream"},
                receive,
                send,
            )
        value = metrics.snapshot()["http"]["chat_stream"]
        self.assertEqual(value["requests"], 1)
        self.assertEqual(value["outcomes"]["incomplete"], 1)
        self.assertEqual(value["outcomes"]["2xx"], 0)
        self.assertIn(b"x-request-id", dict(sent[0]["headers"]))
        self.assertNotIn("private", str(value))

    async def test_failed_final_send_is_not_success(self):
        metrics = OperationsMetrics()

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"response"})

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("disconnected")

        with self.assertRaises(OSError):
            await RequestTracingMiddleware(app, metrics=metrics)(
                {"type": "http", "method": "POST", "path": "/api/v1/chat"},
                receive,
                send,
            )
        self.assertEqual(
            metrics.snapshot()["http"]["chat"]["outcomes"]["incomplete"], 1
        )
