import base64
import binascii
import datetime as dt
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from .. import db
from ..auth import Ctx, require
from ..cleaning.arabic import clean_text
from ..services.imports import apply as importing
from ..services.pos import folder as F
from ..services.pos import folder_import
from . import data

router = APIRouter(prefix="/integrations/folder", tags=["integrations"])
MOST_BYTES = 3 * 1024 * 1024


class NewFolderIn(BaseModel):
    folder: str = Field(max_length=120)
    branch_id: UUID
    read_from: AwareDatetime | None = None


class FileIn(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    size: int = Field(ge=0)
    modified: AwareDatetime


class FilesIn(BaseModel):
    files: list[FileIn] = Field(min_length=1, max_length=1000)


class ImportIn(FileIn):
    upload_id: UUID


class SentFileIn(FileIn):
    data: str


class SentFilesIn(BaseModel):
    files: list[SentFileIn] = Field(min_length=1, max_length=4)


async def watched(connection_id: UUID, ctx: Ctx = Depends(require("send_invoices"))) -> dict:
    conn = await F.connection(ctx.org_id, connection_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    return conn


def _working(conn: dict) -> dict:
    if conn["status"] != "connected":
        raise HTTPException(409, {"en": "This folder is disconnected.", "ar": "هالمجلد مفصول."})
    return conn


@router.post("")
async def create(body: NewFolderIn, ctx: Ctx = Depends(require("manage_integrations"))):
    name = clean_text(body.folder)
    if not name:
        raise HTTPException(422, {"en": "Choose the folder.", "ar": "اختار المجلد."})
    try:
        connection_id = await F.create(ctx.org_id, ctx.user.id, name, body.branch_id, body.read_from)
    except LookupError:
        raise HTTPException(422, {"en": "Choose the branch.", "ar": "اختار الفرع."}) from None
    await db.audit(ctx.org_id, ctx.user.id, "pos.connected", "pos_connection", connection_id, {"provider": F.PROVIDER})
    return {"connection_id": connection_id}


@router.get("/{connection_id}")
async def state(conn: dict = Depends(watched)):
    return await F.state(conn)


@router.post("/{connection_id}/check")
async def check(body: FilesIn, conn: dict = Depends(watched)):
    seen = [f.model_dump() for f in body.files]
    return {"send": await F.to_send(_working(conn), seen), "older": await F.older(conn, seen), "unfinished": await folder_import.unfinished(conn)}


@router.post("/{connection_id}/files")
async def files(body: SentFilesIn, conn: dict = Depends(watched), ctx: Ctx = Depends(require("send_invoices"))):
    _working(conn)
    sent = []
    for f in body.files:
        try:
            data = base64.b64decode(f.data, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "A file did not arrive whole") from None
        sent.append({"name": f.name, "size": f.size, "modified": f.modified.astimezone(dt.timezone.utc), "data": data})
    if sum(len(f["data"]) for f in sent) > MOST_BYTES:
        raise HTTPException(413, {"en": "These files are larger than 3 MB.", "ar": "الملفات أكبر من 3 ميغا."})
    return {"files": await F.take(ctx, conn, sent)}


@router.post("/{connection_id}/retry")
async def retry(conn: dict = Depends(watched)):
    await F.forget_problems(_working(conn))
    return {"ok": True}


@router.post("/{connection_id}/all")
async def read_everything(_: Ctx = Depends(require("manage_integrations")), conn: dict = Depends(watched)):
    await F.read_everything(_working(conn))
    return {"ok": True}


@router.post("/{connection_id}/imports")
async def begin_import(body: ImportIn, ctx: Ctx = Depends(require("clean_data")), conn: dict = Depends(watched)):
    try:
        await folder_import.begin(ctx, _working(conn), body.model_dump(), body.upload_id)
    except LookupError:
        raise HTTPException(404, "Upload not found") from None
    return {"ok": True}


@router.post("/{connection_id}/imports/{upload_id}")
async def continue_import(upload_id: UUID, ctx: Ctx = Depends(require("clean_data")), conn: dict = Depends(watched)):
    try:
        return {"status": await folder_import.step(ctx, _working(conn), upload_id, data.clean, importing.apply_run)}
    except LookupError:
        raise HTTPException(404, "Upload not found") from None
