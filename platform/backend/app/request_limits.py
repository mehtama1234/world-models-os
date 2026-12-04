"""Streaming request-body limits for API mutation routes."""

from starlette.responses import JSONResponse

MODEL_INFERENCE_BODY_LIMIT_BYTES = 16 * 1024 * 1024
DEFAULT_API_WRITE_BODY_LIMIT_BYTES = MODEL_INFERENCE_BODY_LIMIT_BYTES
PASSPORT_REQUEST_BODY_LIMIT_BYTES = 1 * 1024 * 1024


class _RequestBodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    """Reject oversized fixed-length and streamed request bodies before parsing."""

    def __init__(
        self,
        app,
        *,
        limits: dict[str, int],
        default_api_write_limit_bytes: int | None = DEFAULT_API_WRITE_BODY_LIMIT_BYTES,
    ):
        self.app = app
        self.limits = limits
        self.default_api_write_limit_bytes = default_api_write_limit_bytes

    @staticmethod
    async def _reject(scope, receive, send, status: int, detail: str):
        await JSONResponse(status_code=status, content={"detail": detail})(scope, receive, send)

    async def __call__(self, scope, receive, send):
        method = scope.get("method")
        path = scope.get("path", "")
        limit = self.limits.get(f"{method} {path}")
        if (
            limit is None
            and self.default_api_write_limit_bytes is not None
            and path.startswith("/api/v1/")
            and method not in {"GET", "HEAD", "OPTIONS"}
        ):
            limit = self.default_api_write_limit_bytes
        if scope.get("type") != "http" or limit is None:
            await self.app(scope, receive, send)
            return

        headers = scope.get("headers", [])
        lengths = [value for name, value in headers if name.lower() == b"content-length"]
        if len(lengths) > 1:
            await self._reject(scope, receive, send, 400, "Multiple Content-Length headers are invalid.")
            return
        if lengths:
            raw_length = lengths[0]
            if not raw_length.isdigit():
                await self._reject(scope, receive, send, 400, "Invalid Content-Length.")
                return
            if int(raw_length) > limit:
                await self._reject(
                    scope, receive, send, 413,
                    f"Request body exceeds the {limit // (1024 * 1024)} MiB limit.",
                )
                return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _RequestBodyTooLarge()
            return message

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLarge:
            if not response_started:
                await self._reject(
                    scope, receive, send, 413,
                    f"Request body exceeds the {limit // (1024 * 1024)} MiB limit.",
                )
