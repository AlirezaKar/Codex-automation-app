from hmac import compare_digest
from secrets import token_urlsafe
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

COOKIE = "cwm_session"
SESSION_SECONDS = 12 * 60 * 60


def check_csrf(request, token):
    return bool(token and request.state.csrf and compare_digest(token, request.state.csrf))


def auth_middleware(app, config):
    signer = URLSafeTimedSerializer(config.session_secret, salt="workflow-manager")
    app.state.signer = signer
    local = {f"127.0.0.1:{config.port}", f"localhost:{config.port}"}
    remote = urlsplit(config.remote).netloc if config.remote else None

    @app.middleware("http")
    async def enforce(request: Request, call_next):
        host = request.headers.get("host", "").lower()
        if host not in local and host != remote:
            return JSONResponse({"detail": "Unrecognized Host. Check DASHBOARD_URL and restart."}, 400)
        request.state.secure = host == remote
        request.state.origin = ("https://" if request.state.secure else "http://") + host
        request.state.csrf = None
        try:
            token = request.cookies.get(COOKIE, "")
            session = signer.loads(token, max_age=SESSION_SECONDS)
            if session.get("origin") == request.state.origin:
                request.state.csrf = session["csrf"]
        except (BadSignature, KeyError, TypeError):
            pass
        path = request.url.path
        mutation = request.method not in {"GET", "HEAD", "OPTIONS"}
        if mutation:
            origin = request.headers.get("origin")
            if origin is not None and origin != request.state.origin:
                return JSONResponse({"detail": "Invalid request origin"}, 403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Cross-site request denied"}, 403)
        if path not in {"/login"} and not path.startswith("/static/") and not request.state.csrf:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Sign in to the dashboard first"}, 401)
            return RedirectResponse("/login", status_code=303)
        if mutation and path.startswith("/api/") and not check_csrf(request, request.headers.get("x-csrf-token")):
            return JSONResponse({"detail": "Send the X-CSRF-Token from /api/v1/session"}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if not path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        if request.state.secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


def signin(request, response):
    envelope = {"origin": request.state.origin, "csrf": token_urlsafe(32)}
    token = request.app.state.signer.dumps(envelope)
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=request.state.secure, samesite="strict", path="/")
    return response
