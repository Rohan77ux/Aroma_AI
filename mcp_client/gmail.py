"""Google Gmail OAuth and narrowly scoped read tools."""
import base64
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from langchain_core.tools import StructuredTool

from db import SessionLocal
from security import JWT_SECRET, get_current_user_id
from mcp_client.models import OAuthCredential
from mcp_client.policy import open_token, seal_token

router = APIRouter(prefix="/mcp/gmail", tags=["Gmail"])
SCOPES = "https://www.googleapis.com/auth/gmail.readonly"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


def config():
    client_id, client_secret = os.getenv("GOOGLE_CLIENT_ID"), os.getenv("GOOGLE_CLIENT_SECRET")
    callback = os.getenv("GOOGLE_OAUTH_REDIRECT_URI")
    if not client_id or not client_secret or not callback:
        raise HTTPException(503, "Gmail sign-in is not configured by the site administrator")
    return client_id, client_secret, callback


@router.get("/status")
def status(user_id: str = Depends(get_current_user_id)):
    with SessionLocal() as db:
        row = db.query(OAuthCredential).filter_by(user_id=user_id, provider="google_gmail").first()
        return {"connected": bool(row), "email": row.email if row else None, "configured": bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET") and os.getenv("GOOGLE_OAUTH_REDIRECT_URI"))}


@router.get("/connect")
def connect(user_id: str = Depends(get_current_user_id)):
    client_id, _, callback = config()
    state = jwt.encode({"sub": user_id, "nonce": uuid.uuid4().hex, "purpose": "gmail_oauth", "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}, JWT_SECRET, algorithm="HS256")
    params = {"client_id": client_id, "redirect_uri": callback, "response_type": "code", "scope": SCOPES, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": state}
    return {"authorization_url": str(httpx.URL(AUTH).copy_merge_params(params))}


@router.get("/callback")
def callback(code: str = Query(...), state: str = Query(...), error: str | None = None):
    if error:
        return RedirectResponse(os.getenv("FRONTEND_ORIGIN", "http://localhost:3000") + "/?gmail=denied")
    try:
        claims = jwt.decode(state, JWT_SECRET, algorithms=["HS256"])
        if claims.get("purpose") != "gmail_oauth":
            raise ValueError
        user_id = claims["sub"]
        client_id, client_secret, redirect_uri = config()
        response = httpx.post(TOKEN, data={"code": code, "client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect_uri, "grant_type": "authorization_code"}, timeout=15)
        response.raise_for_status()
        token_data = response.json()
        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            raise ValueError("No refresh token returned. Revoke the app grant and retry.")
        access = token_data["access_token"]
        profile = httpx.get(API + "/profile", headers={"Authorization": "Bearer " + access}, timeout=15)
        profile.raise_for_status()
        email = profile.json().get("emailAddress", "")
        with SessionLocal() as db:
            row = db.query(OAuthCredential).filter_by(user_id=user_id, provider="google_gmail").first()
            if row:
                row.encrypted_refresh_token, row.email = seal_token(refresh_token), email
            else:
                db.add(OAuthCredential(user_id=user_id, provider="google_gmail", email=email, encrypted_refresh_token=seal_token(refresh_token)))
            db.commit()
    except Exception:
        return RedirectResponse(os.getenv("FRONTEND_ORIGIN", "http://localhost:3000") + "/?gmail=error")
    return RedirectResponse(os.getenv("FRONTEND_ORIGIN", "http://localhost:3000") + "/?gmail=connected")


@router.delete("/disconnect", status_code=204)
def disconnect(user_id: str = Depends(get_current_user_id)):
    with SessionLocal() as db:
        row = db.query(OAuthCredential).filter_by(user_id=user_id, provider="google_gmail").first()
        if row:
            try:
                httpx.post("https://oauth2.googleapis.com/revoke", data={"token": open_token(row.encrypted_refresh_token)}, timeout=10)
            except httpx.HTTPError:
                pass
            db.delete(row)
        db.commit()


def _access_token(user_id):
    with SessionLocal() as db:
        row = db.query(OAuthCredential).filter_by(user_id=user_id, provider="google_gmail").first()
        if not row:
            raise RuntimeError("Gmail is not connected")
        refresh_token = open_token(row.encrypted_refresh_token)
    client_id, client_secret, _ = config()
    response = httpx.post(TOKEN, data={"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token, "grant_type": "refresh_token"}, timeout=15)
    response.raise_for_status()
    return response.json()["access_token"]


def gmail_tools(user_id):
    with SessionLocal() as db:
        connected = db.query(OAuthCredential.id).filter_by(user_id=user_id, provider="google_gmail").first()
    if not connected:
        return []
    class Search(BaseModel):
        query: str = Field(description="Gmail search query, for example from:person@example.com or newer_than:7d")
        max_results: int = Field(default=10, ge=1, le=20)
    class Read(BaseModel):
        message_id: str = Field(description="Gmail message ID returned by gmail_search")
    def search(query: str, max_results: int = 10):
        headers = {"Authorization": "Bearer " + _access_token(user_id)}
        r = httpx.get(API + "/messages", params={"q": query, "maxResults": max_results}, headers=headers, timeout=15); r.raise_for_status()
        output=[]
        for item in r.json().get("messages", []):
            msg=httpx.get(API + "/messages/" + item["id"], params={"format":"metadata","metadataHeaders":["From","To","Subject","Date"]}, headers=headers, timeout=15); msg.raise_for_status(); data=msg.json()
            fields={h["name"].lower():h["value"] for h in data.get("payload",{}).get("headers",[])}
            output.append({"id":data["id"],"from":fields.get("from"),"to":fields.get("to"),"subject":fields.get("subject"),"date":fields.get("date"),"snippet":data.get("snippet")})
        return output
    def read(message_id: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message_id):
            raise ValueError("Invalid Gmail message ID")
        r=httpx.get(API + "/messages/" + message_id, params={"format":"full"}, headers={"Authorization":"Bearer "+_access_token(user_id)}, timeout=15); r.raise_for_status(); data=r.json()
        def parts(payload):
            result=[]
            if payload.get("mimeType") == "text/plain" and payload.get("body",{}).get("data"):
                result.append(base64.urlsafe_b64decode(payload["body"]["data"]+"===").decode("utf-8","replace"))
            for part in payload.get("parts",[]): result.extend(parts(part))
            return result
        headers={h["name"].lower():h["value"] for h in data.get("payload",{}).get("headers",[])}
        text="\n".join(parts(data.get("payload",{}))) or data.get("snippet","")
        return {"from":headers.get("from"),"to":headers.get("to"),"subject":headers.get("subject"),"date":headers.get("date"),"body":text[:12000]}
    return [StructuredTool.from_function(search, name="gmail_search", description="Search the connected user's Gmail and return matching message summaries.", args_schema=Search), StructuredTool.from_function(read, name="gmail_read", description="Read a Gmail message by ID returned by gmail_search.", args_schema=Read)]
