"""Background searches: one job at a time, in a worker thread inside the server.

A job runs one group through the pipeline: Maps -> people -> emails + verify -> chosen extras -> score.
State lives in the `jobs` table, and progress is counted from the data itself, so closing the
browser tab changes nothing. If the server stops mid-run, the job is marked paused on the next
start; resuming re-runs the steps, which skip finished rows and replay fetched answers from the
cache for free.
"""

import json
import queue
import sqlite3
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import db, pipeline, providers
from .budget import Budget, BudgetExceeded
from .treg_client import BadToken, OutOfBalance, TregClient

client_factory = TregClient  # tests swap in a fake
db_path: str | None = None  # None -> OUTREACH_DB / data/outreach.db

_queue: "queue.Queue[int]" = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


# ---------------------------------------------------------------- lifecycle


def create(conn: sqlite3.Connection, query: str, locations: list[str], per_location: int, max_spend_usd: float,
           name: str | None = None, options: Sequence[str] = (), filters: dict | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO jobs (query, locations, per_location, max_spend_micro, name, options, filters) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (query, json.dumps(locations), per_location, int(round(max_spend_usd * 1e6)), name, json.dumps(list(options)), json.dumps(filters or {})),
    )
    conn.commit()
    return cur.lastrowid


def submit(job_id: int) -> None:
    """Queue a job for the worker thread (started on first use)."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work_forever, name="outreach-jobs", daemon=True)
            _worker.start()
    _queue.put(job_id)


def recover(conn: sqlite3.Connection) -> None:
    """On server start: a job that was 'running' was cut off; queued jobs still need running."""
    conn.execute("UPDATE jobs SET status = 'paused', message = 'server stopped mid-run — resume to continue', "
                 "updated_at = CURRENT_TIMESTAMP WHERE status = 'running'")
    conn.commit()
    for row in conn.execute("SELECT id FROM jobs WHERE status = 'queued' ORDER BY id"):
        submit(row["id"])


def resume(conn: sqlite3.Connection, job_id: int, max_spend_usd: float | None = None) -> None:
    fields: dict[str, Any] = {"status": "queued", "message": "queued to resume"}
    if max_spend_usd is not None:
        fields["max_spend_micro"] = int(round(max_spend_usd * 1e6))
    _set(conn, job_id, **fields)
    submit(job_id)


def _work_forever() -> None:
    while True:
        job_id = _queue.get()
        try:
            run(job_id)
        finally:
            _queue.task_done()


# ---------------------------------------------------------------- the run


def run(job_id: int) -> None:
    conn = db.connect(db_path)
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None or job["status"] not in ("queued", "paused"):
            return  # already done, or picked up twice
        remaining = job["max_spend_micro"] - job["spent_micro"]
        if remaining <= 0:
            _set(conn, job_id, status="paused", message="spending cap reached — raise it to continue")
            return
        budget, spent_before = Budget(remaining / 1e6), job["spent_micro"]

        def say(msg: str) -> None:
            _set(conn, job_id, message=msg, spent_micro=spent_before + budget.spent_micro)

        _set(conn, job_id, status="running", message="starting")
        try:
            client = client_factory()
            campaign_id = job["campaign_id"]
            if campaign_id is None:
                campaign_id = db.create_campaign(conn, "maps", job["query"], json.loads(job["locations"]), job["name"])
                _set(conn, job_id, campaign_id=campaign_id)
            everything = 1_000_000  # the group is the limit; budget is the brake

            _set(conn, job_id, stage="maps")
            pipeline.maps_campaign(conn, client, budget, job["query"], json.loads(job["locations"]),
                                   job["per_location"], say=say, campaign_id=campaign_id)
            filters = json.loads(job["filters"] or "{}")
            if filters:  # rating and reviews are known already: skip before anything is looked up
                pipeline.apply_filters(conn, campaign_id, filters)
            _set(conn, job_id, stage="people")
            pipeline.find_people(conn, client, budget, limit=everything, keep=1, say=say, campaign_id=campaign_id)
            if filters.get("max_employees"):  # before emails, the main cost
                pipeline.find_sizes(conn, client, budget, say=say, campaign_id=campaign_id)
                pipeline.apply_filters(conn, campaign_id, filters)
            _set(conn, job_id, stage="emails")
            pipeline.enrich_emails(conn, client, budget, limit=everything, say=say, campaign_id=campaign_id)
            options = json.loads(job["options"] or "[]")
            _set(conn, job_id, stage="extras")
            pipeline.find_extras(conn, client, budget, options, say=say, campaign_id=campaign_id)
            _set(conn, job_id, stage="scoring")
            pipeline.score_people(conn, campaign_id)
            leftover = _unsettled(conn, campaign_id) + sum(
                len(pipeline.extras_todo(conn, k, campaign_id)) for k in options)
            if leftover:
                _set(conn, job_id, status="paused", message=f"{leftover} lookups hit provider errors — resume to retry")
            else:
                _set(conn, job_id, status="done", stage="done", message="finished")
        except BudgetExceeded:
            _set(conn, job_id, status="paused", message="spending cap reached — raise it to continue")
        except BadToken as e:
            _set(conn, job_id, status="paused", message=str(e))
        except OutOfBalance as e:
            body = e.body if isinstance(e.body, dict) else {}
            _set(conn, job_id, status="paused", message=f"treg balance too low — top up ({body.get('topup_url', 'treg.to')})")
        except Exception as e:  # keep the worker alive; show the error on the job
            _set(conn, job_id, status="failed", message=f"{type(e).__name__}: {e}"[:500])
        finally:
            _set(conn, job_id, spent_micro=spent_before + budget.spent_micro)
    finally:
        conn.close()


def _unsettled(conn: sqlite3.Connection, campaign_id: int) -> int:
    """Rows a provider error left open (they'll be retried on resume)."""
    return conn.execute("""
        SELECT (SELECT COUNT(*) FROM companies c JOIN campaign_companies cc ON cc.company_id = c.id
                WHERE cc.campaign_id = ? AND cc.skipped IS NULL AND c.domain IS NOT NULL AND c.people_searched_at IS NULL)
             + (SELECT COUNT(*) FROM people p JOIN campaign_companies cc ON cc.company_id = p.company_id
                JOIN companies c ON c.id = p.company_id
                WHERE cc.campaign_id = ? AND cc.skipped IS NULL AND p.enriched_at IS NULL AND c.domain IS NOT NULL)""", (campaign_id, campaign_id)).fetchone()[0]


def _set(conn: sqlite3.Connection, job_id: int, **fields: Any) -> None:
    db.update(conn, "jobs", job_id, **fields, updated_at=conn.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0])


# ---------------------------------------------------------------- reading


def get(conn: sqlite3.Connection, job_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    job = dict(row)
    job["locations"] = json.loads(job["locations"])
    job["options"] = json.loads(job["options"] or "[]")
    job["filters"] = json.loads(job["filters"] or "{}")
    if job["campaign_id"]:  # the group may have been renamed since the search started
        job["name"] = conn.execute("SELECT name FROM campaigns WHERE id = ?", (job["campaign_id"],)).fetchone()[0]
    job["name"] = db.group_name(job["name"], job["query"], job["locations"])
    job["spent_usd"] = job.pop("spent_micro") / 1e6
    job["max_spend_usd"] = job.pop("max_spend_micro") / 1e6
    job["progress"] = progress(conn, job["campaign_id"]) if job["campaign_id"] else None
    return job


def progress(conn: sqlite3.Connection, campaign_id: int) -> dict:
    """Counted from the group's rows, so it's right even after a restart. Businesses the filters ruled out
    only count in `companies` and `skipped`."""
    r = conn.execute("""
        SELECT COUNT(*) AS companies,
               SUM(cc.skipped IS NOT NULL) AS skipped,
               SUM(cc.skipped IS NULL) AS matching,
               SUM(cc.skipped IS NULL AND c.domain IS NOT NULL) AS with_domain,
               SUM(cc.skipped IS NULL AND c.domain IS NOT NULL AND c.people_searched_at IS NOT NULL) AS people_searched
        FROM companies c JOIN campaign_companies cc ON cc.company_id = c.id WHERE cc.campaign_id = ?""",
        (campaign_id,)).fetchone()
    p = conn.execute("""
        SELECT COUNT(*) AS contacts, SUM(p.enriched_at IS NOT NULL) AS enriched,
               SUM(p.email IS NOT NULL) AS emails, SUM(p.email_verified = 1) AS verified,
               COUNT(DISTINCT p.company_id) AS biz_contact,  -- businesses, not people: the home chart's one unit
               COUNT(DISTINCT CASE WHEN p.email IS NOT NULL THEN p.company_id END) AS biz_email,
               COUNT(DISTINCT CASE WHEN p.email_verified = 1 THEN p.company_id END) AS biz_verified
        FROM people p JOIN campaign_companies cc ON cc.company_id = p.company_id
        WHERE cc.campaign_id = ? AND cc.skipped IS NULL""",
        (campaign_id,)).fetchone()
    return {k: (v or 0) for k, v in {**dict(r), **dict(p)}.items()}


# ---------------------------------------------------------------- free calls + estimate

FREE_TOOLS = {  # what the balance shows -> treg's free tool
    "Google Maps searches": providers.FREE_MAPS.tool_id,
    "People searches": providers.FREE_PEOPLE.tool_id,
    "Work email lookups": providers.FREE_EMAIL.tool_id,
    "Email checks": providers.FREE_VERIFY.tool_id,
    "Company details": providers.FREE_COMPANY.tool_id,
}
_free_cache: dict = {"at": 0.0, "value": None}


def free_usage() -> list[dict]:
    """[{label, tool_id, left, limit}] for today, cached a minute. Tools treg won't report on are left out."""
    if _free_cache["value"] is None or time.monotonic() - _free_cache["at"] > 60:
        client = client_factory()

        def ask(item: tuple[str, str]) -> dict | None:
            try:
                left = client.free_left(item[1])
            except Exception:  # only a display number: never break the balance or an estimate over it
                return None
            return {"label": item[0], "tool_id": item[1], **left} if left else None

        with ThreadPoolExecutor(len(FREE_TOOLS)) as pool:
            _free_cache["value"] = [r for r in pool.map(ask, FREE_TOOLS.items()) if r]
        _free_cache["at"] = time.monotonic()
    return _free_cache["value"]


# Used until there's history to average. Rough, from the first real runs (October and December 2026).
DEFAULTS = {"domain_rate": 0.9, "contact_rate": 0.8, "people_missed": 0.25, "email_cost": 5000, "verify_cost": 1100,
            "maps_ms": 8000, "people_ms": 600, "email_ms": 6000}
# Optional lookups: average cost and time per row asked, allowing for misses, which are free.
EXTRA_COST = {"phone": 5000, "personal_email": 2500, "company": 900}
PAID_PEOPLE_ANSWERS = 0.31  # how often the paid people vendor finds anyone (treg's catalog, 2026-12-29)
EXTRA_MS = {"phone": 2500, "personal_email": 1500, "company": 1000}
# How often a free call answers, so the paid one isn't needed. ponytail: from a handful of live calls;
# average enrichment_attempts instead once there are a few hundred.
FREE_ANSWERS = {"maps": 1.0, "people": 0.3, "email": 0.4, "verify": 1.0, "company": 0.9, "size": 0.9}


def estimate(conn: sqlite3.Connection, locations: list[str], per_location: int, options: Sequence[str] = (),
             free: list[dict] | None = None, filters: dict | None = None) -> dict:
    """Cost and time for a new search: averages of past live (non-cache, non-benchmark) paid calls, minus what
    today's remaining free calls (`free`, from free_usage) should cover. No locations = nationwide.
    Filters only lower it, by an amount nobody can know yet, so this is the most it should come to."""
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    live = "cache_hit = 0 AND mode = 'waterfall' AND tool_id NOT LIKE '%:free'"
    searched = q("SELECT COUNT(*) FROM companies WHERE people_searched_at IS NOT NULL")
    history = searched >= 10
    h = dict(DEFAULTS)
    if history:
        h["domain_rate"] = q("SELECT AVG(domain IS NOT NULL) FROM companies")
        h["contact_rate"] = q("""SELECT AVG(id IN (SELECT company_id FROM people)) FROM companies
                                 WHERE people_searched_at IS NOT NULL""")
        people_asked = q(f"SELECT COUNT(DISTINCT entity_id) FROM enrichment_attempts WHERE capability='email_find' AND {live}") or 1
        h["email_cost"] = q(f"SELECT COALESCE(SUM(cost_micro),0) FROM enrichment_attempts WHERE capability='email_find' AND {live}") / people_asked
        h["verify_cost"] = q(f"SELECT COALESCE(SUM(cost_micro),0) FROM enrichment_attempts WHERE capability='email_verify' AND {live}") / people_asked
        # Businesses every $0 vendor missed, which go on to the free search and then the paid vendor.
        last_zero = [p for p in providers.PEOPLE if not p.est_cost_micro][-1]
        h["people_missed"] = q(f"SELECT COUNT(DISTINCT entity_id) FROM enrichment_attempts WHERE hit = 0 AND tool_id = ? AND {live}",
                               last_zero.tool_id) / searched
        h["email_ms"] = q(f"""SELECT COALESCE(SUM(latency_ms),0) FROM enrichment_attempts
                              WHERE capability IN ('email_find','email_verify') AND {live}""") / people_asked
        h["people_ms"] = q(f"SELECT COALESCE(SUM(latency_ms),0) FROM enrichment_attempts WHERE capability='people_find' AND {live}") / searched
        h["maps_ms"] = q(f"SELECT AVG(latency_ms) FROM enrichment_attempts WHERE capability='maps_search' AND {live} AND hit = 1") or DEFAULTS["maps_ms"]

    pages = (len(locations) or 1) * -(-per_location // pipeline.PAGE)  # ceil
    companies = (len(locations) or 1) * per_location
    sites = companies * h["domain_rate"]
    contacts = sites * h["contact_rate"]
    left = {f["tool_id"]: f["left"] for f in free or []}

    def line(key: str, label: str, count: float, unit: float, tool: providers.Provider | None = None,
             asked: float | None = None) -> dict:
        """asked: how many rows get as far as the free tool, when that isn't all of them."""
        asked = count if asked is None else asked
        used = min(left.get(tool.tool_id, 0), asked) if tool else 0
        full = count * unit
        saved = full * used / asked * FREE_ANSWERS[key] if used else 0
        return {"key": key, "label": label, "count": round(count), "free": round(used), "full": full, "cost": full - saved}

    # The free people search only sees businesses the two $0 vendors missed, and the paid vendor comes last.
    last_resort = max(p.est_cost_micro for p in providers.PEOPLE)
    lines = [
        line("maps", "Find businesses", pages, providers.MAPS[0].est_cost_micro,
             providers.FREE_MAPS if not locations or per_location <= pipeline.PAGE else None),
        line("people", "Find who's in charge", sites, h["people_missed"] * last_resort * PAID_PEOPLE_ANSWERS, providers.FREE_PEOPLE,
             asked=sites * h["people_missed"]),
        line("email", "Find work emails", contacts, h["email_cost"], providers.FREE_EMAIL),
        line("verify", "Check the emails", contacts, h["verify_cost"], providers.FREE_VERIFY),
    ]
    # The people vendors give the size when they find anyone; the rest get a company lookup.
    if (filters or {}).get("max_employees") and "company" not in options:
        lines.append(line("size", "Check unknown sizes", sites * h["people_missed"], EXTRA_COST["company"], providers.FREE_COMPANY))
    for key, x in pipeline.EXTRAS.items():
        lines.append(line(key, x.label, sites if x.table == "companies" else contacts, EXTRA_COST[key],
                          providers.FREE_COMPANY if key == "company" else None))
    chosen = [r for r in lines if r["key"] not in pipeline.EXTRAS or r["key"] in options]
    cost, full = sum(r["cost"] for r in chosen), sum(r["full"] for r in chosen)
    counts = {r["key"]: r["count"] for r in lines}
    ms = (pages * h["maps_ms"] + sites * h["people_ms"] + contacts * h["email_ms"]
          + sum(counts[k] * EXTRA_MS[k] for k in options))
    # A call is refused when its full price would cross the cap, so leave room for the priciest one. Free
    # calls aren't taken off here: the search shouldn't stop halfway because they ran out.
    priciest = max(p.est_cost_micro for ps in (providers.PEOPLE, providers.EMAIL) for p in ps)
    return {
        "companies": companies,
        "contacts": round(contacts),
        "cost_usd": round(cost / 1e6, 4),
        "without_free_usd": round(full / 1e6, 4),
        "lines": [{"key": r["key"], "label": r["label"], "count": r["count"], "free": r["free"],
                   "cost_usd": round(r["cost"] / 1e6, 4), "chosen": r in chosen} for r in lines],
        "minutes": round(ms / 60000, 1),
        "suggested_cap_usd": round((full * 1.2 + priciest) / 1e6 + 0.005, 2),
        "basis": "your past runs" if history else "catalog defaults",
        "cities": [] if locations else pipeline.big_cities(pages),
        "note": "Upper bound on companies: Maps may return fewer for small towns or narrow categories.",
    }
