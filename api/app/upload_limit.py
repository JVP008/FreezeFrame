"""Bound the entire upload before FastAPI parses multipart form fields."""
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from api.app.routes.schemas import ErrorResponse
from api.shared.constants import ERR_PAYLOAD_TOO_LARGE, MAX_REQUEST_BODY_BYTES


class UploadLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or scope["method"] != "POST"
                or scope["path"].rstrip("/") != scope.get("root_path", "").rstrip("/") + "/api/v1/runs"):
            await self.app(scope, receive, send)
            return

        async def reject() -> None:
            detail = ErrorResponse(code=ERR_PAYLOAD_TOO_LARGE,
                                   message=f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes.")
            await JSONResponse(detail.model_dump(mode="json"), status_code=413)(scope, receive, send)

        # Enforce the actual byte count even when Content-Length is absent.
        try:
            length = int(Headers(scope=scope).get("content-length", "0"))
        except ValueError:
            length = 0
        if length > MAX_REQUEST_BODY_BYTES:
            await reject()
            return

        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(body) + len(chunk) > MAX_REQUEST_BODY_BYTES:
                await reject()
                return
            body.extend(chunk)
            if not event.get("more_body", False):
                break

        # The bounded envelope is consumed once. Forward any subsequent disconnect.
        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            data = bytes(body)
            body.clear()
            return {"type": "http.request", "body": data, "more_body": False}

        await self.app(scope, replay, send)
