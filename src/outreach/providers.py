"""Per-capability provider configs: how to ask each treg endpoint, and how to read its answer.

Every parser was written against a real response saved in docs/samples/<tool_id>.json.
A parser returns None for a miss; the waterfall treats anything else as a candidate hit.
List order is the waterfall order.
"""

import re
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

Entity = dict[str, Any]
Request = dict[str, Any]  # {"method": ..., "query": ..., "body": ..., "headers": ...}


@dataclass(frozen=True)
class Provider:
    capability: str
    tool_id: str
    build: Callable[[Entity], Request | None]  # None = this provider can't use the inputs we have
    parse: Callable[[Any], Any]  # None = miss
    est_cost_micro: int  # catalog price per hit, used for the pre-call budget check

    @property
    def free(self) -> bool:
        return self.tool_id.endswith(":free")


def _na(v: Any) -> Any:
    """Providers spell 'nothing' as 'N/A', '', or null."""
    return None if v in (None, "", "N/A", "n/a") else v


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

# Websites on Maps listings that are not the business's own domain.
NON_COMPANY_DOMAINS = {
    "facebook.com", "instagram.com", "yelp.com", "google.com", "business.site", "linktr.ee",
    "nextdoor.com", "angi.com", "homeadvisor.com", "bbb.org", "linkedin.com", "x.com", "twitter.com",
}


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url if "//" in url else f"//{url}").hostname or ""
    host = host.lower().removeprefix("www.")
    if not host or "." not in host:
        return None
    if any(host == d or host.endswith("." + d) for d in NON_COMPANY_DOMAINS):
        return None
    return host


# ---------------------------------------------------------------- maps_search
# entity: {"query": "HVAC contractor", "location": "Abilene, TX, USA", "limit": 20}
# hit: list of company dicts


def _anyapi_maps_parse(data: Any) -> list[dict] | None:
    out = (data or {}).get("output") or {}
    items = (out.get("data") or {}).get("items") or []
    rows = [
        {
            "name": it.get("name"),
            "website": it.get("website"),
            "domain": domain_of(it.get("website")),
            "phone": it.get("phone"),
            "address": it.get("address"),
            "category": it.get("category"),
            "rating": it.get("rating"),
            "review_count": it.get("reviewCount"),
            "place_id": it.get("placeId"),
            "maps_url": it.get("url"),
        }
        for it in items
        if it.get("name") and not it.get("permanentlyClosed")
    ]
    return rows or None


def _litescrape_maps_parse(data: Any) -> list[dict] | None:
    items = (data or {}).get("local_results") or []
    rows = [
        {
            "name": it.get("title"),
            "website": it.get("website"),
            "domain": domain_of(it.get("website")),
            "phone": it.get("phone"),
            "address": it.get("address"),
            "category": it.get("type"),
            "rating": it.get("rating"),
            "review_count": it.get("reviews"),
            "place_id": it.get("place_id"),
            "maps_url": f"https://www.google.com/maps/place/?q=place_id:{it['place_id']}" if it.get("place_id") else None,
        }
        for it in items
        if it.get("title")
    ]
    return rows or None


MAPS = [
    Provider(
        "maps_search",
        "litescrape.google.serp.maps",
        # Location rides inside q ("HVAC contractor in Austin, TX"); one page = up to 20 places,
        # later pages via start=20, 40, ... (only sent when > 0 so page 1 keeps its cache key).
        lambda e: {"method": "GET", "query": {"q": f"{e['query']} in {e['location']}", "type": "search", "timeout": 60,
                                              **({"start": e["start"]} if e.get("start") else {})}},
        _litescrape_maps_parse,
        150,
    ),
    Provider(
        "maps_search",
        "anyapi.google.serp.maps",
        # No paging on this route: it can only stand in for the first page.
        lambda e: None if e.get("start") else
        {"method": "POST", "body": {"query": e["query"], "location": e["location"], "limit": e.get("limit", 20)}},
        _anyapi_maps_parse,
        1750,
    ),
]

# ---------------------------------------------------------------- people_find
# entity: company row {"domain": ..., "name": ...}; hit: list of person dicts


def _person(first, last, title, linkedin, company_location=None) -> dict:
    first, last = _na(first), _na(last)
    return {
        "first_name": first,
        "last_name": last,
        "name": " ".join(p for p in (first, last) if p) or None,
        "title": _na(title),
        "linkedin_url": _na(linkedin),
        "company_location": company_location,
    }


def _quickenrich_people_parse(data: Any) -> list[dict] | None:
    rows = [
        _person(
            r.get("first_name"), r.get("last_name"), r.get("title"), r.get("employee_linkedin"),
            ", ".join(x for x in (_na(r.get("city")), _na(r.get("region_code"))) if x) or None,
        )
        for r in (data or {}).get("data") or []
    ]
    return [r for r in rows if r["name"]] or None


def _dropleads_people_parse(data: Any) -> list[dict] | None:
    leads = ((data or {}).get("data") or {}).get("leads") or []
    rows = [_person(r.get("firstName"), r.get("lastName"), r.get("title"), r.get("linkedinUrl")) for r in leads]
    return [r for r in rows if r["name"]] or None


def _leadocean_people_parse(data: Any) -> list[dict] | None:
    rows = []
    for r in (data or {}).get("data") or []:
        who = r.get("profile_data") or {}
        jobs = (r.get("contact_data") or {}).get("contact_current_experiences") or [{}]
        # Its address is where the person lives, not the company, so it can't feed location_conflict.
        rows.append(_person(who.get("profile_first_name"), who.get("profile_last_name"), jobs[0].get("job_title"),
                            who.get("profile_url")))
    return [r for r in rows if r["name"]] or None


def _known(v: Any) -> str | None:
    return None if _na(v) in (None, 0, "Not Available") else str(v)


# People answers also carry the company's employee count: size for free. tool_id -> how to read it.
PEOPLE_SIZE: dict[str, Callable[[Any], list]] = {
    "quickenrich.people.search": lambda d: [r.get("employee_count") for r in d.get("data") or []],
    "dropleads.people.search": lambda d: [r.get("companySize") for r in (d.get("data") or {}).get("leads") or []],
    "leadocean.people.search": lambda d: [
        (job.get("company_employees") or {}).get("number_of_employees")
        for r in d.get("data") or [] for job in ((r.get("contact_data") or {}).get("contact_current_experiences") or [])[:1]],
}


def size_from_people(tool_id: str, data: Any) -> str | None:
    read = PEOPLE_SIZE.get(tool_id)
    return next((s for v in (read(data) if read and data else []) if (s := _known(v))), None)


def _with_domain(build: Callable[[str, int], Request]) -> Callable[[Entity], Request | None]:
    return lambda e: build(e["domain"], e.get("per_company", 5)) if e.get("domain") else None


PEOPLE = [
    Provider(
        "people_find",
        "quickenrich.people.search",
        _with_domain(lambda d, n: {"method": "POST", "body": {"company_url": {"include": [d], "exclude": []}, "per_page": n}}),
        _quickenrich_people_parse,
        0,
    ),
    Provider(
        "people_find",
        "dropleads.people.search",
        _with_domain(lambda d, n: {"method": "POST", "body": {"filters": {"companyDomains": [d]}, "pagination": {"page": 1, "limit": n}}}),
        _dropleads_people_parse,
        0,
    ),
    Provider(
        "people_find",
        "leadocean.people.search",
        _with_domain(lambda d, n: {"method": "GET", "query": {"domain": d, "limit": n}}),  # treg allows 1-10
        _leadocean_people_parse,
        5000,  # $0.001 per person returned, and we ask for 5; an empty answer is free
    ),
]

# ---------------------------------------------------------------- email_find
# entity: {"first_name", "last_name", "name", "domain", "linkedin_url"}
# hit: {"email", "provider_verified": bool|None, "confidence": int|None, "linkedin_url"}


def _email_hit(email: Any, verified: bool | None = None, confidence: Any = None, linkedin: Any = None) -> dict | None:
    email = _na(email)
    if not isinstance(email, str) or not EMAIL_RE.match(email):
        return None
    return {"email": email.lower(), "provider_verified": verified, "confidence": confidence, "linkedin_url": _na(linkedin)}


def _quickenrich_email_parse(data: Any) -> dict | None:
    d = (data or {}).get("data") or {}
    if not isinstance(d, dict):
        return None
    return _email_hit(d.get("email"), bool(_na(d.get("email_verification_date"))) or None, None, d.get("employee_linkedin"))


def _trykitt_email_parse(data: Any) -> dict | None:
    d = data or {}
    return _email_hit(d.get("email"), d.get("validity") == "valid" if d.get("validity") else None)


def _tomba_email_parse(data: Any) -> dict | None:
    d = (data or {}).get("data") or {}
    status = (d.get("verification") or {}).get("status")
    return _email_hit(d.get("email"), status == "valid" if status else None, d.get("score"), d.get("linkedin"))


def _hunter_email_parse(data: Any) -> dict | None:
    d = (data or {}).get("data") or {}
    status = (d.get("verification") or {}).get("status")
    return _email_hit(d.get("email"), status == "valid" if status else None, d.get("score"), d.get("linkedin_url"))


def _needs(*keys: str):
    def wrap(build: Callable[[Entity], Request]) -> Callable[[Entity], Request | None]:
        return lambda e: build(e) if all(e.get(k) for k in keys) else None
    return wrap


EMAIL = [
    Provider(
        "email_find",
        "quickenrich.people.email.find",
        _needs("domain", "first_name", "last_name")(
            lambda e: {"method": "GET", "query": {"company_url": e["domain"], "first_name": e["first_name"], "last_name": e["last_name"]}}
        ),
        _quickenrich_email_parse,
        4834,
    ),
    Provider(
        "email_find",
        "trykitt.people.email.find",
        _needs("domain", "name")(lambda e: {"method": "POST", "body": {"fullName": e["name"], "domain": e["domain"], "realtime": True}}),
        _trykitt_email_parse,
        5000,
    ),
    Provider(
        "email_find",
        "tomba.people.email.find",
        _needs("domain", "name")(lambda e: {"method": "GET", "query": {"domain": e["domain"], "full_name": e["name"]}}),
        _tomba_email_parse,
        8900,
    ),
    Provider(
        "email_find",
        "hunter.people.email.find",
        _needs("domain", "name")(lambda e: {"method": "GET", "query": {"domain": e["domain"], "full_name": e["name"]}}),
        _hunter_email_parse,
        24500,
    ),
]

# ---------------------------------------------------------------- email_verify
# Routed: treg picks the cheapest verifier. We only need the verdict, not a comparison.


def _verify_parse(data: Any) -> dict | None:
    out = (data or {}).get("output") or {}
    if "status" not in out:
        return None
    served = ((data or {}).get("_treg") or {}).get("served_by")
    return {"valid": bool(out.get("valid")), "status": out["status"], "served_by": served}


VERIFY = [
    Provider(
        "email_verify",
        "treg.people.email.verify",
        _needs("email")(lambda e: {"method": "POST", "body": {"email": e["email"]}, "headers": {"X-Treg-Route-Max-Cost": "0.01"}}),
        _verify_parse,
        2000,
    ),
]

# ---------------------------------------------------------------- treg Free (https://treg.to/free)
# Never billed: a ":free" call stops at its limit (350/day and 50/hour per team; 30/day per people or
# maps endpoint). treg picks the vendor. Kept out of the lists above so the report still compares
# paid vendors head to head; pipeline.py puts these around them.


def _free_maps_parse(data: Any) -> list[dict] | None:
    rows = [
        {
            "name": it.get("name"),
            "website": it.get("website"),
            "domain": domain_of(it.get("website")),
            "phone": it.get("phone"),
            "address": it.get("address"),
            "category": it.get("category"),
            "rating": it.get("rating"),
            "review_count": it.get("review_count"),
            "place_id": it.get("place_id"),
            "maps_url": it.get("url"),
        }
        for it in ((data or {}).get("output") or {}).get("places") or []
        if it.get("name") and "perman" not in (it.get("business_status") or "")
    ]
    return rows or None


def _free_people_parse(data: Any) -> list[dict] | None:
    rows = []
    for r in ((data or {}).get("output") or {}).get("people") or []:
        first, _, last = (_na(r.get("name")) or "").partition(" ")
        # Its "location" is where the person lives, not the company, so it can't feed location_conflict.
        rows.append(_person(first, last, r.get("title"), r.get("profile_url")))
    return [r for r in rows if r["name"]] or None


def _free_email_parse(data: Any) -> dict | None:
    out = (data or {}).get("output") or {}
    return _email_hit(out.get("email"), out.get("verified"))


FREE_MAPS = Provider(
    "maps_search",
    "treg.google.serp.maps:free",
    # Returns one page of 20 and can't page, so it only serves searches that fit on one page.
    lambda e: {"method": "POST", "body": {"q": f"{e['query']} in {e['location']}"}} if e.get("one_page") else None,
    _free_maps_parse,
    0,
)
FREE_PEOPLE = Provider(
    "people_find",
    "treg.people.search:free",
    _with_domain(lambda d, n: {"method": "POST", "body": {"company_domain": d, "limit": n}}),
    _free_people_parse,
    0,
)
FREE_EMAIL = Provider(
    "email_find",
    "treg.people.email.find:free",
    _needs("domain", "first_name", "last_name")(
        lambda e: {"method": "POST", "body": {"first_name": e["first_name"], "last_name": e["last_name"], "domain": e["domain"]}}
    ),
    _free_email_parse,
    0,
)
FREE_VERIFY = Provider(
    "email_verify",
    "treg.people.email.verify:free",
    _needs("email")(lambda e: {"method": "POST", "body": {"email": e["email"]}}),
    _verify_parse,
    0,
)

# ---------------------------------------------------------------- optional lookups (Search page checkboxes)
# Routed: treg tries its vendors cheapest first and never goes past X-Treg-Route-Max-Cost. A miss is free.


def _capped(usd: str) -> dict:
    return {"X-Treg-Route-Max-Cost": usd}


def _linkedin(e: Entity) -> str | None:
    url = _na(e.get("linkedin_url"))
    return url if url and "linkedin.com/in/" in url else None


def _phone_build(e: Entity) -> Request | None:
    body = {"linkedin_url": _linkedin(e)}
    if e.get("domain") and _na(e.get("first_name")) and _na(e.get("last_name")):
        body.update(domain=e["domain"], first_name=e["first_name"], last_name=e["last_name"])
    body = {k: v for k, v in body.items() if v}
    return {"method": "POST", "body": body, "headers": _capped("0.02")} if body else None


def _phone_parse(data: Any) -> dict | None:
    out = (data or {}).get("output") or {}
    return {"phone": out["phone"], "line_type": _na(out.get("line_type"))} if _na(out.get("phone")) else None


def _company_parse(data: Any) -> dict | None:
    out = (data or {}).get("output") or {}
    row = {"description": out.get("description"), "industry": out.get("industry"),
           "size": out.get("employees"), "revenue": out.get("revenue")}
    row = {k: str(v) for k, v in row.items() if _na(v)}
    return row or None


PHONE = [Provider("phone_find", "treg.people.phone.find", _phone_build, _phone_parse, 20000)]
PERSONAL_EMAIL = [Provider(
    "personal_email_find",
    "treg.people.email.find.personal",
    # Only the $0.005 vendor fits under this limit, and it needs a LinkedIn profile. The next one costs $0.04.
    lambda e: {"method": "POST", "body": {"linkedin_url": _linkedin(e)}, "headers": _capped("0.005")} if _linkedin(e) else None,
    _free_email_parse,
    5000,
)]
COMPANY = [Provider(
    "company_enrich",
    "treg.companies.enrich",
    _needs("domain")(lambda e: {"method": "POST", "body": {"domain": e["domain"]}, "headers": _capped("0.002")}),
    _company_parse,
    2000,
)]
FREE_COMPANY = Provider(
    "company_enrich",
    "treg.companies.enrich:free",
    _needs("domain")(lambda e: {"method": "POST", "body": {"domain": e["domain"]}}),
    _company_parse,
    0,
)

BY_CAPABILITY = {
    "maps_search": MAPS, "people_find": PEOPLE, "email_find": EMAIL, "email_verify": VERIFY,
    "phone_find": PHONE, "personal_email_find": PERSONAL_EMAIL, "company_enrich": COMPANY,
}
