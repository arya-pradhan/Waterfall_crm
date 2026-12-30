"""Search filters: skip businesses before paying for them, and size them for free where we can."""

from outreach import db, jobs, providers as P, scoring

from .test_api import SEARCH, env  # noqa: F401  (env is a fixture)
from .test_pipeline import real

COMPANY = P.COMPANY[0].tool_id


def test_size_ranges():
    low = {"20 - 99": 20, "11 to 50": 11, "< 5": 0, "5": 5, "1000 - 4999": 1000, "10,001+": 10001, "1K-5K": 1000, None: None, "N/A": None}
    assert {k: scoring.fewest_employees(k) for k in low} == low


def test_filtered_out():
    biz = {"rating": 4.2, "review_count": 60, "size": "20 - 99"}
    assert scoring.filtered_out(biz, {}) is None
    assert scoring.filtered_out(biz, {"max_employees": 99, "min_rating": 4.0, "min_reviews": 60, "max_reviews": 60}) is None
    assert scoring.filtered_out(biz, {"max_employees": 19}) == "20 - 99 employees"
    assert scoring.filtered_out(biz, {"min_rating": 4.5}) == "rated 4.2★"
    assert scoring.filtered_out(biz, {"min_reviews": 61}) == "only 60 reviews"
    assert scoring.filtered_out(biz, {"max_reviews": 0}) == "60 reviews"
    assert scoring.filtered_out({"rating": None}, {"min_rating": 4}) == "no rating"
    assert scoring.filtered_out({"size": None}, {"max_employees": 19}) is None  # unknown is kept


def test_size_comes_with_the_people_answers():
    sizes = {t: P.size_from_people(t, real(t, 0)[1]) for t in P.PEOPLE_SIZE}
    assert sizes == {"quickenrich.people.search": "20 - 99", "dropleads.people.search": "12", "leadocean.people.search": "13"}
    assert P.size_from_people("quickenrich.people.search", None) is None


def test_reviews_filter_skips_before_any_lookup(env):  # noqa: F811
    http, fake = env
    job = http.post("/api/searches", json={**SEARCH, "max_spend": 5, "filters": {"max_reviews": 0}}).json()
    p = job["progress"]
    assert job["status"] == "done" and p["companies"] == p["skipped"] == 20 and p["contacts"] == 0
    assert set(fake.calls) <= {P.FREE_MAPS.tool_id, "litescrape.google.serp.maps"}
    rows = http.get(f"/api/groups/{job['campaign_id']}/contacts").json()
    assert all(r["skipped"].endswith("reviews") for r in rows)


def test_size_filter_skips_before_emails_and_only_in_this_group(env):  # noqa: F811
    http, fake = env  # quickenrich's sample says every business has 20 - 99 employees
    job = http.post("/api/searches", json={**SEARCH, "max_spend": 5, "filters": {"max_employees": 19}}).json()
    assert job["status"] == "done", job["message"]
    p = job["progress"]
    assert p["matching"] == 1 and p["skipped"] == 19  # the one left has no website, so its size can't be checked
    assert not any("email" in c for c in fake.calls) and COMPANY not in fake.calls  # sized for free
    assert http.get("/api/people").json() == []  # not on the CRM board

    wide = http.post("/api/searches", json={**SEARCH, "max_spend": 5}).json()
    assert wide["progress"]["skipped"] == 0 and wide["progress"]["emails"] > 0
    assert http.get("/api/people").json()


def test_unknown_size_is_looked_up(env):  # noqa: F811
    http, fake = env
    fake.answers["quickenrich.people.search"] = fake.answers["dropleads.people.search"] = (200, {}, 0)
    fake.answers["leadocean.people.search"] = (200, {}, 0)
    fake.answers[COMPANY] = real("treg.companies.enrich:free", 740)  # 11 to 50
    small = http.post("/api/searches", json={**SEARCH, "max_spend": 5, "filters": {"max_employees": 9}}).json()
    assert small["status"] == "done" and small["progress"]["skipped"] == 19 and fake.calls.count(COMPANY) == 19


def test_estimate_and_validation(env, conn):  # noqa: F811
    http, _ = env
    plain, sized = jobs.estimate(conn, [], 100), jobs.estimate(conn, [], 100, filters={"max_employees": 19})
    line = next(r for r in sized["lines"] if r["key"] == "size")
    assert line["chosen"] and round(sized["cost_usd"] - plain["cost_usd"], 3) == round(line["cost_usd"], 3) < 0.03
    both = jobs.estimate(conn, [], 100, ["company"], filters={"max_employees": 19})  # one lookup serves both
    assert "size" not in {r["key"] for r in both["lines"]}
    assert jobs.estimate(conn, [], 100, filters={"min_rating": 4})["cost_usd"] == plain["cost_usd"]
    bad = {**SEARCH, "filters": {"min_reviews": 9, "max_reviews": 3}}
    assert http.post("/api/estimate", json=bad).status_code == 422


def test_worked_contacts_stay_on_the_board(conn):
    g = db.create_campaign(conn, "maps", "x", None)
    cid, _ = db.upsert_company(conn, g, {"name": "Big Co", "domain": "big.co"})
    pid, _ = db.add_person(conn, cid, {"name": "Jo Li"})
    conn.execute("UPDATE campaign_companies SET skipped = 'too big'")
    count = lambda: conn.execute(f"SELECT COUNT(*) FROM people p WHERE {db.IN_PLAY}").fetchone()[0]  # noqa: E731
    assert count() == 0
    db.update(conn, "people", pid, status="contacted")
    assert count() == 1
