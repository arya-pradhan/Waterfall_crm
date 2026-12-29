"""The only module that talks to treg. Everything else sees `Result`."""

import os
import time
from dataclasses import dataclass
from typing import Any

import httpx


class OutOfBalance(Exception):
    """HTTP 402 from treg: the team balance (or a route cost ceiling) refused the call."""

    def __init__(self, body: Any):
        self.body = body
        super().__init__(f"treg refused the call for balance: {body}")


class BadToken(Exception):
    """treg doesn't accept our token (expired, rotated or revoked). No call can work until it's replaced."""

    def __init__(self):
        super().__init__("treg rejected your API key. Get a current one at https://treg.to, put it in .env as "
                         "TREG_TOKEN, then restart the app")


@dataclass
class Result:
    tool_id: str
    ok: bool
    status: int
    data: Any
    latency_ms: int
    cost_micro: int
    call_id: str | None = None
    served_by: str | None = None
    error: str | None = None
    retry_after_s: int | None = None


class TregClient:
    def __init__(self, token: str | None = None, base: str | None = None, http: httpx.Client | None = None):
        self.token = token or os.environ.get("TREG_TOKEN", "")
        self.base = (base or os.environ.get("TREG_BASE", "https://treg.to")).rstrip("/")
        if not self.token:
            raise RuntimeError("TREG_TOKEN is not set (copy .env.example to .env)")
        self.http = http or httpx.Client(timeout=60)

    def call(
        self,
        tool_id: str,
        *,
        method: str = "POST",
        query: dict | None = None,
        body: dict | None = None,
        headers: dict | None = None,
    ) -> Result:
        start = time.monotonic()
        try:
            r = self.http.request(
                method,
                f"{self.base}/call/{tool_id}",
                params=query,
                json=body if method != "GET" else None,
                headers={"X-Treg-Token": self.token, **(headers or {})},
            )
        except httpx.HTTPError as e:
            return Result(tool_id, False, 0, None, _ms(start), 0, error=f"network: {e}")
        latency = _ms(start)
        try:
            data = r.json()
        except ValueError:
            data = r.text
        # A refused ":free" call only means the free allowance is used up; the balance isn't involved.
        if r.status_code == 402 and not tool_id.endswith(":free"):
            raise OutOfBalance(data)
        if _token_refused(r):  # otherwise every provider logs an "error" and the waterfall walks on for nothing
            raise BadToken
        ok = 200 <= r.status_code < 300
        return Result(
            tool_id=tool_id,
            ok=ok,
            status=r.status_code,
            data=data,
            latency_ms=latency,
            cost_micro=int(r.headers.get("X-Treg-Cost-Micro") or 0),
            call_id=r.headers.get("X-Treg-Call-Id"),
            served_by=r.headers.get("X-Treg-Served-By"),
            error=None if ok else (r.headers.get("X-Treg-Error") or str(data)[:300]),
            retry_after_s=int(wait) if (wait := r.headers.get("Retry-After", "")).isdigit() else None,
        )

    def balance_usd(self) -> float:
        """The team's remaining prepaid balance (free, read-only). Agent tokens can't list /orgs, so
        fall back to /auth/me for their single org — the same lookup the treg CLI does."""
        h = {"X-Treg-Token": self.token}
        r = self.http.get(f"{self.base}/orgs", headers=h)
        if _token_refused(r):
            raise BadToken
        org_id = None
        if r.status_code == 200:
            rows = r.json() if isinstance(r.json(), list) else r.json().get("orgs", [])
            org_id = next((o.get("org_id") for o in rows if o.get("active")), None)
        if org_id is None:
            me = self.http.get(f"{self.base}/auth/me", headers=h)
            org_id = me.json().get("org_id") if me.status_code == 200 else None
        if org_id is None:
            raise RuntimeError("couldn't find the team for this treg token")
        b = self.http.get(f"{self.base}/orgs/{org_id}/balance", params={"limit": 1}, headers=h)
        b.raise_for_status()
        return b.json()["balance_micro"] / 1e6


    def free_left(self, tool_id: str) -> dict | None:
        """{"left", "limit"} for one ":free" tool today, from its catalog page (reading it is free)."""
        r = self.http.get(f"{self.base}/catalog/endpoints/{tool_id.removesuffix(':free')}",
                          headers={"X-Treg-Token": self.token})
        r.raise_for_status()
        d = r.json()["endpoint"].get("daily_free") or {}
        if d.get("left") is None:
            return None
        paused = bool(d.get("unavailable_until"))  # treg's shared free capacity ran out for now
        return {"left": 0 if paused else d["left"], "limit": d["limit"]}


def _token_refused(r: httpx.Response) -> bool:
    """treg's own 401 ({"detail": "invalid token"}), as opposed to one relayed from a provider."""
    return r.status_code == 401 and '"invalid token"' in r.text


def _ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)
