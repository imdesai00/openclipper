from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbDep, client_ip
from app.services import api_tokens as svc

router = APIRouter(tags=["tokens"])


class TokenIn(BaseModel):
    name: str = Field(max_length=100)
    scopes: list[str]
    days: int | None = None


class ConfirmationIn(BaseModel):
    action: str = Field(max_length=50)
    target_id: str = Field(max_length=100)


@router.get("/tokens")
async def list_tokens(user: CurrentUser, session: DbDep) -> list[dict[str, Any]]:
    return [svc.token_out(t) for t in await svc.list_for(session, user)]


@router.post("/tokens", status_code=201)
async def create_token(body: TokenIn, request: Request, user: CurrentUser, session: DbDep) -> dict[str, Any]:
    row, raw = await svc.create(session, user, body.name, body.scopes, body.days, client_ip(request))
    return {**svc.token_out(row), "token": raw}  # the only time the token is ever shown


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep) -> Response:
    await svc.revoke(session, user, token_id, client_ip(request))
    return Response(status_code=204)


@router.post("/confirmations", status_code=201)
async def create_confirmation(
    body: ConfirmationIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    return await svc.create_confirmation(session, request, user, body.action, body.target_id, client_ip(request))
