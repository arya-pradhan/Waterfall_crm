"""treg Free: used first, never billed, and running out never stops a search."""

import httpx
import pytest

from outreach import pipeline, providers as P, waterfall
from outreach.budget import Budget, BudgetExceeded
from outreach.treg_client import TregClient

from .test_pipeline import fake_treg, quiet, real


def test_parsers_against_real_responses():
    maps = P.FREE_MAPS.parse(real("treg.google.serp.maps:free", 0)[1])
    assert len(maps) == 5 and maps[0]["domain"] == "precisionheatac.com" and maps[0]["review_count"] == 1681
    people = P.FREE_PEOPLE.parse(real("treg.people.search:free", 0)[1])
    assert (people[1]["first_name"], people[1]["last_name"]) == ("Sam", "Q Sample")
    email = P.FREE_EMAIL.parse(real("treg.people.email.find:free", 0)[1])
    assert email["email"] == "patrick@stripe.com" and email["provider_verified"] is True
    assert P.FREE_VERIFY.parse(real("treg.people.email.verify:free", 0)[1])["status"] == "catch_all"
    assert P.FREE_MAPS.build({"query": "x", "location": "y", "one_page": False}) is None  # it can't page


def _group(conn, client, budget):
    pipeline.maps_campaign(conn, client, budget, "HVAC contractor", ["Abilene, TX, USA"], say=quiet)
    pipeline.find_people(conn, client, budget, keep=1, say=quiet)


def test_free_answers_cost_nothing(conn):
    client, budget = fake_treg(), Budget(1.0)
    _group(conn, client, budget)
    for tool in (P.FREE_EMAIL.tool_id, P.FREE_VERIFY.tool_id):
        client.answers[tool] = real(tool, 0)
    before = budget.spent_micro
    pipeline.enrich_emails(conn, client, budget, limit=1, say=quiet)
    p = conn.execute("SELECT * FROM people WHERE enriched_at IS NOT NULL").fetchone()
    assert p["source_provider"] == P.FREE_EMAIL.tool_id and p["email_status"] == "catch_all"
    assert budget.spent_micro == before


def test_used_up_allowance_falls_back_to_paid_and_is_asked_once(conn):
    client, budget = fake_treg(), Budget(1.0)
    _group(conn, client, budget)
    pipeline.enrich_emails(conn, client, budget, say=quiet)
    assert conn.execute("SELECT COUNT(*) FROM people WHERE enriched_at IS NULL").fetchone()[0] == 0  # all settled
    assert conn.execute("SELECT COUNT(*) FROM people").fetchone()[0] > 1
    assert client.calls.count(P.FREE_EMAIL.tool_id) == 1  # refused once, then skipped


def test_free_402_is_not_out_of_balance():
    transport = httpx.MockTransport(lambda _: httpx.Response(402, json={}, headers={"Retry-After": "90"}))
    res = TregClient("t", http=httpx.Client(transport=transport)).call(P.FREE_EMAIL.tool_id)
    assert not res.ok and res.retry_after_s == 90


def test_free_people_search_goes_before_the_paid_vendor_and_the_cap_holds(conn):
    client = fake_treg()
    pipeline.maps_campaign(conn, client, Budget(1.0), "HVAC contractor", ["Abilene, TX, USA"], say=quiet)
    client.answers["quickenrich.people.search"] = client.answers["dropleads.people.search"] = (200, {}, 0)  # both miss
    budget = Budget(0.01)
    with pytest.raises(BudgetExceeded):  # free is used up here, and the paid vendor costs more than the cap
        pipeline.find_people(conn, client, budget, limit=1, say=quiet)
    assert "leadsforge.people.search" not in client.calls and budget.spent_micro == 0

    waterfall._free_again_at.clear()
    client.answers[P.FREE_PEOPLE.tool_id] = real(P.FREE_PEOPLE.tool_id, 0)
    pipeline.find_people(conn, client, budget, limit=1, say=quiet)
    assert "leadsforge.people.search" not in client.calls
    assert conn.execute("SELECT COUNT(*) FROM people").fetchone()[0] == 2
