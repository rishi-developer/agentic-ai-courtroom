"""Request middleware: correlation IDs, access logging and body size limit.

Implemented as plain ASGI middleware (not BaseHTTPMiddleware) so that
Server-Sent Event streams and FastAPI background tasks behave exactly as
before.
"""
import json
import logging
import re
import time
import uuid

from app.core.context import request_id_var
from app.core.errors import REQUEST_ID_HEADER
from app.core.metrics import metrics

logger = logging.getLogger("app.access")

_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


class _BodyTooLarge(Exception):
    pass


class RequestContextMiddleware:
    def __init__(self, app, max_body_bytes: int):
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        incoming = headers.get(REQUEST_ID_HEADER.lower(), "")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex

        request_id_var.set(request_id)
        scope.setdefault("state", {})["request_id"] = request_id

        method = scope["method"]
        path = scope["path"]
        started = time.perf_counter()
        status_holder = {"status": None}

        async def send_with_request_id(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                response_headers = list(message.get("headers", []))
                if not any(k.lower() == b"x-request-id" for k, _ in response_headers):
                    response_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": response_headers}
            await send(message)

        # Reject oversized bodies early when Content-Length is declared.
        declared = headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > self.max_body_bytes:
            await self._send_too_large(send_with_request_id, request_id)
            self._log(method, path, 413, started)
            return

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    raise _BodyTooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send_with_request_id)
        except _BodyTooLarge:
            if status_holder["status"] is None:
                await self._send_too_large(send_with_request_id, request_id)
            status_holder["status"] = 413
        except Exception:
            # The exception handler (ServerErrorMiddleware) produces the
            # response; record the failure here for correlation.
            status_holder["status"] = status_holder["status"] or 500
            raise
        finally:
            self._log(method, path, status_holder["status"] or 500, started)

    async def _send_too_large(self, send, request_id):
        metrics.inc("api_errors", status=413, code="payload_too_large")
        body = json.dumps({
            "detail": "The request body is too large.",
            "error": {
                "code": "payload_too_large",
                "message": "The request body is too large.",
                "request_id": request_id,
            },
        }).encode()
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _log(method, path, status, started):
        duration_ms = (time.perf_counter() - started) * 1000
        metrics.inc("http_requests", status_class=f"{status // 100}xx")
        level = logging.WARNING if status >= 500 else logging.INFO
        # Path only: query strings and bodies may contain user data.
        logger.log(level, "%s %s -> %s (%.1f ms)", method, path, status, duration_ms)
