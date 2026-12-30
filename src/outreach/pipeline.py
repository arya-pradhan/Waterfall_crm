"""Pipeline steps: source companies -> find people -> find + verify emails.

Each step works on rows not yet processed, so re-running continues where the last run stopped
(the Integrus queue idea, minus the spreadsheet). Budget/balance errors propagate to the CLI.
"""

import csv
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from . import db, providers, scoring, waterfall
from .budget import Budget
from .treg_client import TregClient

Progress = Callable[[str], None]


def new_run_id() -> str:
    return uuid.uuid4().hex[:8]


PAGE = 20  # Maps results per page
PER_COMPANY = 5  # people to ask for at each business
CITIES = Path(__file__).resolve().parents[2] / "web" / "public" / "cities.txt"  # "City, ST", biggest first


def big_cities(n: int) -> list[str]:
    with CITIES.open() as f:
        return [line.strip() for line in islice(f, n) if line.strip()]


def maps_campaign(conn: sqlite3.Connection, client: TregClient, budget: Budget, query: str,
                  metros: list[str], limit: int = 20, say: Progress = print,
                  campaign_id: int | None = None) -> int:
    """Up to `limit` places per metro, fetched a page at a time. Pass campaign_id to resume a group:
    pages already fetched replay from the cache for free.

    No metros = the whole US. Maps has no nationwide search (it bunches up in one town), so take a page
    from each of the biggest cities until the group has `limit` places."""
    if campaign_id is None:
        campaign_id = db.create_campaign(conn, "maps", query, metros)
    run_id = new_run_id()
    nationwide, group = not metros, set()
    # Twice the cities it should take, so a few short pages don't leave the group short.
    for metro in metros or big_cities(2 * -(-limit // PAGE)):
        want = min(PAGE, limit - len(group)) if nationwide else limit
        if want <= 0:
            break
        found = added = 0
        for start in range(0, want, PAGE):
            out = waterfall.run(conn, client, budget, [providers.FREE_MAPS, *providers.MAPS],
                                {"query": query, "location": metro, "limit": min(PAGE, want - start), "start": start,
                                 "one_page": want <= PAGE},
                                entity_type="campaign", entity_id=campaign_id, run_id=run_id)
            rows = (out.hit or [])[: want - found]
            for row in rows:
                company_id, created = db.upsert_company(conn, campaign_id, {**row, "location": metro})
                added += created
                group.add(company_id)
            found += len(rows)
            if len(out.hit or []) < PAGE:  # last page (or a miss): Maps has no more for this metro
                break
        say(f"{metro}: {found} places, {added} new companies")
    return campaign_id


def import_csv(conn: sqlite3.Connection, path: Path, say: Progress = print) -> int:
    """Columns: company, domain, [person_name, title, notes]. One row per person (or per company)."""
    campaign_id = db.create_campaign(conn, "list", path.name, None)
    companies = people = 0
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            if not row.get("company"):
                continue
            domain = providers.domain_of(row.get("domain")) if row.get("domain") else None
            company_id, created = db.upsert_company(
                conn, campaign_id, {"name": row["company"], "domain": domain, "notes": row.get("notes") or None})
            companies += created
            if row.get("person_name"):
                first, _, last = row["person_name"].partition(" ")
                _, created = db.add_person(conn, company_id, {
                    "name": row["person_name"], "first_name": first, "last_name": last or None,
                    "title": row.get("title") or None})
                people += created
    say(f"imported {companies} new companies, {people} new people (campaign {campaign_id})")
    return campaign_id


def _in_group(campaign_id: int | None, company_col: str) -> tuple[str, tuple]:
    """SQL filter limiting a step to one group's companies that pass its filters (or every company when campaign_id is None)."""
    if campaign_id is None:
        return "", ()
    return f" AND {company_col} IN (SELECT company_id FROM campaign_companies WHERE campaign_id = ? AND skipped IS NULL)", (campaign_id,)


def find_people(conn: sqlite3.Connection, client: TregClient, budget: Budget, *, limit: int = 50,
                keep: int = 2, say: Progress = print, campaign_id: int | None = None) -> None:
    run_id = new_run_id()
    group_sql, group_args = _in_group(campaign_id, "id")
    companies = conn.execute(
        f"SELECT * FROM companies WHERE domain IS NOT NULL AND people_searched_at IS NULL{group_sql} ORDER BY id LIMIT ?",
        (*group_args, limit)).fetchall()
    # Vendors that cost $0 first, then treg's free search (30 a day), then the paid vendor.
    zero = [p for p in providers.PEOPLE if not p.est_cost_micro]
    finders = [*zero, providers.FREE_PEOPLE, *(p for p in providers.PEOPLE if p.est_cost_micro)]
    for c in companies:
        out = waterfall.run(conn, client, budget, finders, {"domain": c["domain"], "per_company": PER_COMPANY},
                            entity_type="company", entity_id=c["id"], run_id=run_id)
        kept = scoring.rank_people(out.hit or [])[:keep]
        for p in kept:
            db.add_person(conn, c["id"], p)
        if out.settled:
            db.update(conn, "companies", c["id"], people_searched_at=_now(conn))
        who = ", ".join(f"{p['name']} ({p['title'] or '?'})" for p in kept) or ("nobody" if out.settled else "ERROR, will retry")
        src = out.provider.tool_id if out.provider else "-"
        say(f"{c['name']} [{c['domain']}] -> {who}  via {src}")


def enrich_emails(conn: sqlite3.Connection, client: TregClient, budget: Budget, *, limit: int = 50,
                  verify: bool = True, benchmark: bool = False, say: Progress = print,
                  campaign_id: int | None = None) -> None:
    """benchmark=True asks every provider about every person (head-to-head data for the report)."""
    run_id = new_run_id()
    # Benchmark targets people the waterfall already answered: misses were already asked of every provider.
    where = "p.enriched_at IS NULL" if not benchmark else "p.email IS NOT NULL"
    group_sql, group_args = _in_group(campaign_id, "c.id")
    people = conn.execute(f"""
        SELECT p.*, c.domain FROM people p JOIN companies c ON c.id = p.company_id
        WHERE {where} AND c.domain IS NOT NULL{group_sql} ORDER BY p.id LIMIT ?""", (*group_args, limit)).fetchall()
    # Benchmarks compare the paid vendors; a normal run spends the free allowance first.
    finders = providers.EMAIL if benchmark else [providers.FREE_EMAIL, *providers.EMAIL]
    for p in people:
        out = waterfall.run(conn, client, budget, finders, dict(p),
                            entity_type="person", entity_id=p["id"], run_id=run_id, stop_on_hit=not benchmark)
        fields = {"enriched_at": _now(conn)} if out.settled else {}
        if out.hit and not p["email"]:
            fields.update(email=out.hit["email"], source_provider=out.provider.tool_id,
                          linkedin_url=p["linkedin_url"] or out.hit.get("linkedin_url"))
        email = fields.get("email") or p["email"]
        if verify and email and p["email_status"] is None:
            v = waterfall.run(conn, client, budget, [providers.FREE_VERIFY, *providers.VERIFY], {"email": email},
                              entity_type="person", entity_id=p["id"], run_id=run_id)
            if v.hit:
                fields.update(email_verified=int(v.hit["valid"]), email_status=v.hit["status"])
        if fields:
            db.update(conn, "people", p["id"], **fields)
        status = fields.get("email_status") or ("" if out.settled else "ERROR, will retry")
        say(f"{p['name']} [{p['domain']}] -> {email or 'no email'} {status}  "
            f"via {out.provider.tool_id if out.provider else '-'}")


@dataclass(frozen=True)
class Extra:
    """An optional lookup the user can add to a search."""
    label: str
    about: str
    price: str
    table: str  # which rows it fills in: people or companies
    done: str  # timestamp column: set once every provider has answered
    finders: list[providers.Provider]
    save: Callable[[dict], dict]  # a hit -> the columns to store


EXTRAS = {
    "phone": Extra("Personal phone", "The contact's own number, usually a mobile", "up to $0.02 per number found",
                   "people", "phone_searched_at", providers.PHONE,
                   lambda h: {"phone": h["phone"], "phone_type": h["line_type"]}),
    "personal_email": Extra("Personal email", "Their non-work address. Needs a LinkedIn profile, so many are skipped",
                            "$0.005 per address found", "people", "personal_email_searched_at", providers.PERSONAL_EMAIL,
                            lambda h: {"personal_email": h["email"]}),
    "company": Extra("Company details", "What they do, industry, employees and revenue range",
                     "up to $0.002 per business", "companies", "details_searched_at",
                     [providers.FREE_COMPANY, *providers.COMPANY], lambda h: h),
}


def extras_todo(conn: sqlite3.Connection, key: str, campaign_id: int, where: str = "1 = 1") -> list[sqlite3.Row]:
    x = EXTRAS[key]
    if x.table == "people":
        sql = f"SELECT p.*, c.domain FROM people p JOIN companies c ON c.id = p.company_id WHERE p.{x.done} IS NULL"
    else:
        sql = f"SELECT c.* FROM companies c WHERE c.{x.done} IS NULL AND c.domain IS NOT NULL"
    group_sql, args = _in_group(campaign_id, "c.id")
    return conn.execute(f"{sql}{group_sql} AND {where} ORDER BY 1", args).fetchall()


def find_extras(conn: sqlite3.Connection, client: TregClient, budget: Budget, options: list[str], *,
                campaign_id: int, where: str = "1 = 1", say: Progress = print) -> None:
    run_id = new_run_id()
    for key in options:
        x = EXTRAS[key]
        for row in extras_todo(conn, key, campaign_id, where):
            out = waterfall.run(conn, client, budget, x.finders, dict(row), run_id=run_id, entity_id=row["id"],
                                entity_type="person" if x.table == "people" else "company")
            fields = {x.done: _now(conn)} if out.settled else {}
            if out.hit:
                # keep what we have: a second source's size could move a business across the filter
                fields.update({k: v for k, v in x.save(out.hit).items() if not row[k]})
            if fields:
                db.update(conn, x.table, row["id"], **fields)
            say(f"{x.label}: {row['name']} -> {'found' if out.hit else 'nothing found' if out.settled else 'ERROR, will retry'}")


def apply_filters(conn: sqlite3.Connection, campaign_id: int, filters: dict) -> int:
    """Mark the group's businesses that don't match, so later steps leave them alone. Returns how many."""
    rows = conn.execute("""SELECT c.* FROM companies c JOIN campaign_companies cc ON cc.company_id = c.id
                           WHERE cc.campaign_id = ?""", (campaign_id,)).fetchall()
    why = {r["id"]: scoring.filtered_out(dict(r), filters) for r in rows}
    conn.executemany("UPDATE campaign_companies SET skipped = ? WHERE campaign_id = ? AND company_id = ?",
                     [(reason, campaign_id, id_) for id_, reason in why.items()])
    conn.commit()
    return sum(reason is not None for reason in why.values())


def find_sizes(conn: sqlite3.Connection, client: TregClient, budget: Budget, *, campaign_id: int,
               say: Progress = print) -> None:
    """Employee counts: from the people answers we already have (free), then a company lookup for the rest."""
    group_sql, args = _in_group(campaign_id, "id")
    for c in conn.execute(f"SELECT id, domain FROM companies WHERE size IS NULL AND domain IS NOT NULL{group_sql}", args).fetchall():
        for p in providers.PEOPLE:
            request = p.build({"domain": c["domain"], "per_company": PER_COMPANY})
            size = providers.size_from_people(p.tool_id, db.cache_get(conn, db.cache_key(p.tool_id, request)))
            if size:
                db.update(conn, "companies", c["id"], size=size)
                break
    find_extras(conn, client, budget, ["company"], campaign_id=campaign_id, where="c.size IS NULL", say=say)


def score_people(conn: sqlite3.Connection, campaign_id: int | None = None) -> int:
    """Append a fresh score + reason for each contact (the latest row is the current score)."""
    group_sql, group_args = _in_group(campaign_id, "c.id")
    rows = conn.execute(f"""SELECT p.*, c.domain, c.address, c.location, c.rating, c.review_count
                            FROM people p JOIN companies c ON c.id = p.company_id WHERE 1=1{group_sql}""",
                        group_args).fetchall()
    for r in rows:
        s, why = scoring.score_person(dict(r), dict(r))
        conn.execute("INSERT INTO scores (entity_type, entity_id, score, reason) VALUES ('person', ?, ?, ?)", (r["id"], s, why))
    conn.commit()
    return len(rows)


def _now(conn: sqlite3.Connection) -> str:
    return conn.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0]
