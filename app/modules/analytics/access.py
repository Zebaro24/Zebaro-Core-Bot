"""Who may call the routes of the platform's own servers: zebaro.dev's (/analytics/*, /login/*) and the MCP's
(/analytics/report). Each has its own token."""

import secrets

from fastapi import HTTPException, Request


def check_site(request: Request, token: str) -> None:
    # Through the public tunnel these endpoints do not exist, as /site/contact.
    if request.headers.get("Cf-Connecting-Ip"):
        raise HTTPException(status_code=404)
    authorization = (request.headers.get("Authorization") or "").encode()
    # An empty token closes the endpoint: "Bearer " must not match an unset secret.
    if not token or not secrets.compare_digest(authorization, f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing token")
