from starlette.exceptions import HTTPException


class BodyLimit:
    """Corta el cuerpo mientras llega. FastAPI lo leería entero antes de comprobar el token."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > self.limit:
                raise HTTPException(413, "body_too_large")
            return message

        await self.app(scope, limited, send)
