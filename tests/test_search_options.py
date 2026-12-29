"""Optional lookups, searching without a city, and estimates that count today's free calls."""

import httpx

from outreach import db, jobs, providers as P, scoring
from outreach.treg_client import TregClient

from .test_api import SEARCH, env  # noqa: F401  (env is a fixture)
from .test_pipeline import real

PHONE, PERSONAL, COMPANY = P.PHONE[0], P.PERSONAL_EMAIL[0], P.COMPANY[0]


def test_parsers_and_inputs():
    assert PHONE.parse(real(PHONE.tool_id, 0)[1]) == {"phone": "+15125550123", "line_type": "mobile"}
    assert PERSONAL.parse(real(PERSONAL.tool_id, 0)[1]) is None  # the real answer was a miss
    details = COMPANY.parse(real("treg.companies.enrich:free", 0)[1])
    assert details["size"] == "11 to 50" and details["industry"] == "Residential Building Construction"
    # a name alone, or a LinkedIn link that isn't a profile, isn't enough to ask
    assert PHONE.build({"first_name": "Jo", "last_name": "Li", "linkedin_url": "https://linkedin.com/company/x"}) is None
    assert PERSONAL.build({"linkedin_url": None}) is None
    assert PHONE.build({"linkedin_url": "https://www.linkedin.com/in/jo"})["headers"] == {"X-Treg-Route-Max-Cost": "0.02"}


def test_only_chosen_lookups_run_and_nothing_is_paid_twice(env):  # noqa: F811
    http, fake = env
    fake.answers.update({PHONE.tool_id: real(PHONE.tool_id, 4834), COMPANY.tool_id: real("treg.companies.enrich:free", 740)})
    job = http.post("/api/searches", json={**SEARCH, "max_spend": 5}).json()
    assert job["status"] == "done" and PHONE.tool_id not in fake.calls and COMPANY.tool_id not in fake.calls

    job = http.post("/api/searches", json={**SEARCH, "max_spend": 5, "options": ["phone", "company"]}).json()
    assert job["status"] == "done" and job["options"] == ["phone", "company"], job["message"]
    row = next(r for r in http.get(f"/api/groups/{job['campaign_id']}/contacts").json() if r["person_id"])
    assert row["person_phone"] == "+15125550123" and row["place"].endswith(", TX")
    assert http.get(f"/api/companies/{row['company_id']}").json()["size"] == "11 to 50"

    before = len(fake.calls)
    http.post("/api/searches", json={**SEARCH, "max_spend": 5, "options": ["phone", "company"]})
    assert len(fake.calls) == before


def test_failed_lookup_pauses_and_resumes(env):  # noqa: F811
    http, fake = env
    fake.answers[PHONE.tool_id] = (500, None, 0)
    job = http.post("/api/searches", json={**SEARCH, "max_spend": 5, "options": ["phone"]}).json()
    assert job["status"] == "paused" and "provider errors" in job["message"]
    fake.answers[PHONE.tool_id] = real(PHONE.tool_id, 4834)
    assert http.post(f"/api/jobs/{job['id']}/resume", json={}).json()["status"] == "done"


def test_no_city_spreads_over_big_cities(env, monkeypatch):  # noqa: F811
    http, fake = env
    asked = []
    page = real("litescrape.google.serp.maps", 150)[1]

    def parse(_):  # a different 20 businesses per call
        return [{"name": f"B{len(asked)}-{i}", "place_id": f"{len(asked)}-{i}"} for i in range(20)]

    def build(e):
        asked.append(e["location"])
        return {"method": "POST", "body": {"q": e["location"]}}

    monkeypatch.setattr(P, "MAPS", [P.Provider("maps_search", "litescrape.google.serp.maps", build, parse, 150)])
    fake.answers["litescrape.google.serp.maps"] = (200, page, 150)
    job = http.post("/api/searches", json={"query": "HVAC", "per_location": 50, "max_spend": 1}).json()
    assert job["name"] == "HVAC across the US" and job["progress"]["companies"] == 50
    assert asked == ["New York, NY", "Los Angeles, CA", "Chicago, IL"]
    rows = http.get(f"/api/groups/{job['campaign_id']}/contacts").json()
    assert {r["place"] for r in rows} == set(asked)


def test_estimate_uses_free_calls_but_the_cap_does_not(conn):
    free = [{"tool_id": t, "left": 30, "limit": 30} for t in jobs.FREE_TOOLS.values()]
    base = jobs.estimate(conn, ["Austin, TX"], 20)
    with_free = jobs.estimate(conn, ["Austin, TX"], 20, free=free)
    assert 0 < with_free["cost_usd"] < base["cost_usd"] == with_free["without_free_usd"]
    assert with_free["suggested_cap_usd"] == base["suggested_cap_usd"] > base["cost_usd"]
    lines = {r["key"]: r for r in with_free["lines"]}
    assert lines["email"]["free"] == 14 and lines["phone"]["free"] == 0 and not lines["phone"]["chosen"]
    phone = jobs.estimate(conn, ["Austin, TX"], 20, ["phone"], free)
    assert round(phone["cost_usd"] - with_free["cost_usd"], 3) == round(lines["phone"]["cost_usd"], 3) > 0
    big = jobs.estimate(conn, ["Austin, TX"], 500, free=free)  # 30 free calls barely dent a big search
    assert big["cost_usd"] > 0.8 * big["without_free_usd"]
    assert next(r for r in big["lines"] if r["key"] == "maps")["free"] == 0  # free maps can't page


def test_balance_lists_free_calls(env, monkeypatch):  # noqa: F811
    http, _ = env
    from outreach import api
    monkeypatch.setitem(api._balance_cache, "value", None)
    assert {"label": "Work email lookups", "tool_id": P.FREE_EMAIL.tool_id, "left": 30, "limit": 30} in http.get("/api/balance").json()["free"]


def test_free_left_reads_the_catalog():
    def answer(request):
        assert request.url.path == "/catalog/endpoints/treg.people.search"
        return httpx.Response(200, json={"endpoint": {"daily_free": {"left": 12, "limit": 30, "unavailable_until": until}}})

    client = TregClient("t", http=httpx.Client(transport=httpx.MockTransport(answer)))
    until = None
    assert client.free_left("treg.people.search:free") == {"left": 12, "limit": 30}
    until = "2026-12-30T00:00:00Z"
    assert client.free_left("treg.people.search:free")["left"] == 0


def test_place_of():
    assert scoring.place_of("Acme, 4413 Sayles Blvd, Abilene, TX 79605", "Austin, TX, USA") == "Abilene, TX"
    assert scoring.place_of("1 Main St, Reno, NV 89501, United States", None) == "Reno, NV"
    assert scoring.place_of(None, "Abilene, TX, USA") == "Abilene, TX"
    assert scoring.place_of(None, None) is None


def test_old_database_gains_new_columns(tmp_path):
    path = str(tmp_path / "o.db")
    c = db.connect(path)
    c.execute("ALTER TABLE people DROP COLUMN phone")
    c.close()
    assert "phone" in {r["name"] for r in db.connect(path).execute("PRAGMA table_info(people)")}
