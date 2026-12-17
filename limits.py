"""Limits for the AI chat: per user (IP address), per chat, and in total per day. Plus the captcha.

A chat starts with POST /api/chat/start, which checks the captcha (Cloudflare Turnstile, when its keys are
set) and the limits, and returns a session id. Each message then names that session.

Counts are kept in memory, so they start over when the app restarts. Settings (environment or .env):
    CHAT_PER_HOUR=10  CHAT_PER_DAY=30     new chats per user
    CHAT_MESSAGES=20                      messages per chat
    CHAT_DAILY_TOTAL=2000                 new chats per day for everyone together (protects the bill)
    TURNSTILE_SITE_KEY, TURNSTILE_SECRET_KEY   both set: a captcha when a chat starts
    CLIENT_IP_FROM=direct                 where the user's address comes from (see client_ip)
    CLIENT_IP_DEBUG=1                     adds GET /api/debug/ip, to check that address after a deploy
"""

import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import date

import ai  # noqa: F401  (loads .env)


def _int(name, default):
    return int(os.environ.get(name, default))


PER_HOUR = _int("CHAT_PER_HOUR", 10)
PER_DAY = _int("CHAT_PER_DAY", 30)
MESSAGES = _int("CHAT_MESSAGES", 20)
DAILY_TOTAL = _int("CHAT_DAILY_TOTAL", 2000)
SESSION_HOURS = 3

CLIENT_IP_FROM = os.environ.get("CLIENT_IP_FROM", "direct").strip().lower()
if CLIENT_IP_FROM not in ("direct", "cloudflare", "forwarded"):
    raise SystemExit(f"CLIENT_IP_FROM must be direct, cloudflare or forwarded, not {CLIENT_IP_FROM!r}")
TRUSTED_PROXIES = max(1, _int("TRUSTED_PROXIES", 1))

TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "")
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "")
CAPTCHA = bool(TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY)

_lock = threading.Lock()
_starts = defaultdict(deque)  # ip -> times of chats started in the last day
_today = [date.today(), 0]    # [day, chats started that day]
_sessions = {}                # session id -> {"ip", "created", "messages", "questions"}


class LimitError(Exception):
    """A limit was hit; `reason` is for the logs."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class SessionError(Exception):
    """The session is unknown or expired (for example after a restart)."""


def client_ip(request):
    """The visitor's address, which the limits are counted by. Where it comes from is set by CLIENT_IP_FROM.

    A header is only safe to read when a proxy we know of sets it, since a visitor can send any header:
        direct (default)  the address of the connection itself; right when nothing stands in between
        cloudflare        CF-Connecting-IP; only behind the Cloudflare tunnel (run.sh sets this), which replaces it
        forwarded         X-Forwarded-For, the entry added by the proxy in front (Render). Proxies append to
                          the list, so the visitor controls the start of it but not the end. With
                          TRUSTED_PROXIES=2 or more, entries added by more proxies in a row are skipped.
    """
    direct = request.client.host if request.client else "?"
    if CLIENT_IP_FROM == "cloudflare":
        return request.headers.get("cf-connecting-ip", "").strip() or direct
    if CLIENT_IP_FROM == "forwarded":
        entries = [e.strip() for e in request.headers.get("x-forwarded-for", "").split(",") if e.strip()]
        return entries[-TRUSTED_PROXIES] if len(entries) >= TRUSTED_PROXIES else direct
    return direct


def _tidy(now):
    if _today[0] != date.today():
        _today[:] = [date.today(), 0]
    for ip in list(_starts):
        q = _starts[ip]
        while q and now - q[0] > 86400:
            q.popleft()
        if not q:
            del _starts[ip]
    for sid in [s for s, v in _sessions.items() if now - v["created"] > SESSION_HOURS * 3600]:
        del _sessions[sid]


def _start_blocked(ip, now):
    q = _starts.get(ip, ())
    if _today[1] >= DAILY_TOTAL:
        return "daily total reached"
    if len(q) >= PER_DAY:
        return "user's daily limit"
    if sum(now - t < 3600 for t in q) >= PER_HOUR:
        return "user's hourly limit"
    return None


def available(ip):
    """Can this user start a chat now?"""
    with _lock:
        now = time.time()
        _tidy(now)
        return _start_blocked(ip, now) is None


def verify_captcha(token, ip):
    if not CAPTCHA:
        return
    if not token:
        raise LimitError("no captcha token")
    data = urllib.parse.urlencode({"secret": TURNSTILE_SECRET_KEY, "response": token, "remoteip": ip}).encode()
    try:
        with urllib.request.urlopen("https://challenges.cloudflare.com/turnstile/v0/siteverify", data, timeout=10) as r:
            result = json.loads(r.read())
    except Exception as e:
        raise LimitError(f"captcha check failed ({e})") from None
    if not result.get("success"):
        raise LimitError(f"captcha rejected {result.get('error-codes')}")


def start(ip, captcha_token):
    """Check the captcha and limits, then open a chat session. Returns its id."""
    verify_captcha(captcha_token, ip)
    with _lock:
        now = time.time()
        _tidy(now)
        blocked = _start_blocked(ip, now)
        if blocked:
            raise LimitError(blocked)
        _starts[ip].append(now)
        _today[1] += 1
        sid = secrets.token_urlsafe(18)
        _sessions[sid] = {"ip": ip, "created": now, "messages": 0, "questions": 0}
        return sid


def message(sid):
    """Count one message in a session. Returns the session (its "questions" count is used by ai.answer)."""
    with _lock:
        s = _sessions.get(sid)
        if not s:
            raise SessionError()
        if s["messages"] >= MESSAGES:
            raise LimitError("message limit for this chat")
        s["messages"] += 1
        return s


def last_message(sid):
    """True when the session has no messages left."""
    with _lock:
        s = _sessions.get(sid)
        return not s or s["messages"] >= MESSAGES
