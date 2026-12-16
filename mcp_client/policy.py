"""Restrict user supplied MCP endpoints to public HTTPS services."""

import asyncio
import base64
import hashlib
import ipaddress
import os
import socket
import ssl
from urllib.parse import urlsplit

import httpx


def seal_token(token):
    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest())
    return Fernet(key).encrypt(token.encode()).decode()


def open_token(token):
    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest())
    return Fernet(key).decrypt(token.encode()).decode()


def endpoint(url):
    if not url:
        raise ValueError("Enter an MCP server URL")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or "$" in url
        or parts.port not in (None, 443)
    ):
        raise ValueError("Use a public HTTPS MCP endpoint without embedded credentials")
    host = parts.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or not "." in host:
        raise ValueError("MCP servers must use a public internet hostname")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Private and local MCP addresses are blocked")
    return url


def client_factory(url):
    async def restrict(request):
        if request.url.copy_with(query=None) != httpx.URL(url):
            raise ValueError("Unexpected MCP endpoint")
        host = request.url.host
        loop = asyncio.get_running_loop()
        records = await loop.getaddrinfo(host, request.url.port or 443, type=socket.SOCK_STREAM)
        if not records or any(not ipaddress.ip_address(record[4][0]).is_global for record in records):
            raise ValueError("MCP endpoint resolved to a private or local address")

    def build(headers=None, timeout=None, auth=None):
        ca_file = os.getenv("MCP_CA_FILE")
        return httpx.AsyncClient(
            verify=ssl.create_default_context(cafile=ca_file) if ca_file else True,
            headers=headers,
            timeout=timeout or 10,
            auth=auth,
            event_hooks={"request": [restrict]},
            trust_env=False,
            follow_redirects=False,
        )

    return build
