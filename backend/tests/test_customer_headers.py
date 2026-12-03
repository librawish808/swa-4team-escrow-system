import unittest

from app.customer.api import CustomerHeadersMiddleware


class CustomerHeaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_customer_headers_preserve_stream_cookie_status_and_body(self):
        sent = []
        messages = [
            {
                "type": "http.response.start",
                "status": 422,
                "headers": [(b"set-cookie", b"a=one"), (b"set-cookie", b"b=two")],
            },
            {"type": "http.response.body", "body": b"one", "more_body": True},
            {"type": "http.response.body", "body": b"two"},
        ]

        async def downstream(scope, receive, send):
            for message in messages:
                await send(message)

        async def send(message):
            sent.append(message)

        await CustomerHeadersMiddleware(downstream)(
            {"type": "http", "path": "/api/customer/auth/session"}, None, send
        )
        self.assertEqual(sent[0]["status"], 422)
        headers = sent[0]["headers"]
        self.assertIn((b"cache-control", b"no-store"), headers)
        self.assertIn((b"vary", b"Cookie, Authorization"), headers)
        self.assertIn((b"x-content-type-options", b"nosniff"), headers)
        self.assertEqual(
            [v for k, v in headers if k == b"set-cookie"], [b"a=one", b"b=two"]
        )
        self.assertEqual(sent[1:], messages[1:])

    async def test_other_paths_and_non_http_pass_through_without_wrappers(self):
        for scope in [
            {"type": "http", "path": "/api/transactions/x/return-waybills"},
            {"type": "lifespan"},
            {"type": "websocket", "path": "/api/customer"},
        ]:

            async def receive():
                return {"type": "unused"}

            async def send(message):
                pass

            async def downstream(
                actual_scope, actual_receive, actual_send, expected_scope=scope
            ):
                self.assertIs(actual_scope, expected_scope)
                self.assertIs(actual_receive, receive)
                self.assertIs(actual_send, send)

            await CustomerHeadersMiddleware(downstream)(scope, receive, send)
