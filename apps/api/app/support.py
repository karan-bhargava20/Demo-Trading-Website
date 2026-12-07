import os
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from slowapi import Limiter
from slowapi.util import get_remote_address

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)


class SupportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=60)
    message: str = Field(min_length=1, max_length=2000)
    reply_email: EmailStr | None = None


@router.post("/api/support", status_code=201)
@limiter.limit("5/minute")
def submit_support(request: Request, body: SupportRequest) -> dict[str, str]:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Contact/Report is temporarily unavailable")
    request_id = uuid4()
    try:
        with psycopg.connect(url, connect_timeout=5) as connection:
            connection.execute(
                "INSERT INTO public.support_requests (id, category, message, reply_email)"
                " VALUES (%s, %s, %s, %s)",
                (request_id, body.category, body.message, body.reply_email),
            )
    except psycopg.Error:
        raise HTTPException(503, "Contact/Report is temporarily unavailable") from None
    return {"id": str(request_id)}
