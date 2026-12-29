from fastapi import HTTPException, Request


async def read_body(request: Request, most: int, detail: str | dict = "Too large") -> bytes:
    """The request's body, refused as soon as it passes `most` bytes instead of after all of it arrived."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > most:
        raise HTTPException(413, detail)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > most:
            raise HTTPException(413, detail)
    return bytes(raw)
