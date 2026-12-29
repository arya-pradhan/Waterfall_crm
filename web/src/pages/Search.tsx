import { useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import { Banner } from "@cloudflare/kumo/components/banner";
import { Button } from "@cloudflare/kumo/components/button";
import { Input } from "@cloudflare/kumo/components/input";
import { LayerCard } from "@cloudflare/kumo/components/layer-card";
import { Meter } from "@cloudflare/kumo/components/meter";
import { XIcon } from "@phosphor-icons/react";
import { api, type Estimate, type Job } from "../api";
import { JobBadge, ResumeSearch } from "../components/bits";
import { useApi, usd } from "../hooks";

export function Search() {
  const [query, setQuery] = useState("");
  const [name, setName] = useState("");
  const [cityDraft, setCityDraft] = useState("");
  const [cities, setCities] = useState<string[]>([]);
  const [perCity, setPerCity] = useState(20);
  const [cap, setCap] = useState("");
  const [capTouched, setCapTouched] = useState(false);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const jobs = useApi(api.jobs, [], 3000);
  // web/public/cities.txt: "City, ST" per line, biggest first (US Census 2024). Edit it to add places.
  const cityList = useApi(() => fetch("/cities.txt").then((r) => r.text()).then((t) => t.split("\n").filter(Boolean)));
  const suggestions = useMemo(() => {
    const q = cityDraft.trim().toLowerCase();
    const out: string[] = [];
    if (q.length < 2) return out;
    for (const c of cityList.data ?? []) {
      if (c.toLowerCase().startsWith(q) && !cities.includes(c) && out.push(c) === 6) break;
    }
    return out;
  }, [cityDraft, cityList.data, cities]);

  // Re-estimate shortly after the inputs settle; prefill the cap until the user edits it.
  useEffect(() => {
    if (query.trim().length < 2 || !cities.length) return setEstimate(null);
    const t = setTimeout(async () => {
      try {
        const e = await api.estimate({ query, locations: cities, per_location: perCity });
        setEstimate(e);
        if (!capTouched) setCap(e.suggested_cap_usd.toFixed(2));
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, 400);
    return () => clearTimeout(t);
  }, [query, cities, perCity, capTouched]);

  const addCity = (value = cityDraft) => {
    const c = value.trim();
    if (c && !cities.includes(c)) setCities([...cities, c]);
    setCityDraft("");
  };
  const onCityKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {  // not ",": "Austin, TX" needs the comma
      e.preventDefault();
      addCity();
    }
  };

  const start = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setStarting(true);
    try {
      await api.startSearch({ query: query.trim(), locations: cities, per_location: perCity, name: name.trim() || undefined, max_spend: Number(cap) || undefined });
      setQuery("");
      setName("");
      setCities([]);
      setCapTouched(false);
      jobs.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const ready = query.trim().length >= 2 && cities.length > 0 && Number(cap) > 0;

  // Same default the server uses (db.group_name).
  const defaultName = query.trim() && cities.length
    ? `${query.trim()} in ${cities[0].replace(/, USA$/, "")}${cities.length > 1 ? ` (+${cities.length - 1} more)` : ""}`
    : "HVAC contractor in Austin, TX";

  return (
    <>
      <div className="search-grid">
        <form className="stack" onSubmit={start}>
          <Input size="lg" label="Business type" description="What you'd type into Google Maps" value={query}
            onChange={(e) => setQuery(e.target.value)} placeholder="HVAC contractor" required />
          <div>
            <Input size="lg" label="Cities" description="Pick a suggestion, or type any town and press Enter. Add as many as you like."
              value={cityDraft}
              list="city-suggestions"
              autoComplete="off"
              // Picking a suggestion fills in an exact match: add it straight away.
              onChange={(e) => (suggestions.includes(e.target.value) ? addCity(e.target.value) : setCityDraft(e.target.value))}
              onKeyDown={onCityKey}
              onBlur={() => addCity()}
              placeholder="Austin, TX"
            />
            <datalist id="city-suggestions">
              {suggestions.map((c) => <option key={c} value={c} />)}
            </datalist>
            {cities.length > 0 && (
              <div className="chips">
                {cities.map((c) => (
                  <span className="chip" key={c}>
                    {c}
                    <Button size="sm" variant="ghost" shape="circle" icon={XIcon} aria-label={`Remove ${c}`} onClick={() => setCities(cities.filter((x) => x !== c))} />
                  </span>
                ))}
              </div>
            )}
          </div>
          <Input size="lg" label="Group name" required={false} description="Results are saved under this name. You can rename it later."
            value={name} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder={defaultName} />
          <div className="pair">
            <Input size="lg" type="number" label="Businesses per city" description="Between 1 and 500" min={1} max={500} value={perCity}
              onChange={(e) => setPerCity(Math.max(1, Math.min(500, Number(e.target.value) || 1)))} />
            <Input size="lg" type="number" label="Spending cap (USD)" description="The search pauses before going over" min={0.01} step={0.01} value={cap}
              onChange={(e) => { setCap(e.target.value); setCapTouched(true); }} />
          </div>
          {error && <Banner variant="error" title="The search didn't start" description={error} />}
          <div><Button type="submit" size="lg" variant="primary" disabled={!ready} loading={starting}>Start search</Button></div>
        </form>

        <LayerCard className="card estimate" render={<aside aria-live="polite" />}>
          {estimate ? (
            <>
              <h2>Estimated cost</h2>
              <span className="big">{usd(estimate.cost_usd)}</span>
              <dl>
                <dt>Time</dt><dd>about {estimate.minutes < 1 ? "1 minute" : `${Math.round(estimate.minutes)} minutes`}</dd>
                <dt>Businesses</dt><dd>up to {estimate.companies}</dd>
                <dt>Contacts</dt><dd>about {estimate.contacts}</dd>
              </dl>
              <p className="muted">Based on {estimate.basis}. Free treg calls are used first, so it can cost less.</p>
            </>
          ) : (
            <>
              <h2>What a search does</h2>
              <ol className="steps">
                <li>Finds businesses on Google Maps</li>
                <li>Looks up the owner or manager of each one</li>
                <li>Finds their work email and checks that it exists</li>
                <li>Scores each contact so the best fit comes first</li>
              </ol>
              <p className="muted">Add a business type and a city to see the cost. Nothing is sent to anyone.</p>
            </>
          )}
        </LayerCard>
      </div>

      <section aria-labelledby="searches">
        <div className="section-head"><h2 id="searches">Your searches</h2></div>
        {jobs.data?.length ? (
          <ul className="list jobs">
            {jobs.data.map((j) => <JobRow key={j.id} job={j} onChange={jobs.refresh} />)}
          </ul>
        ) : (
          <p className="muted">Searches run in the background, so you can close this tab while one is going. Progress shows here.</p>
        )}
      </section>
    </>
  );
}

function JobRow({ job, onChange }: { job: Job; onChange: () => void }) {
  const p = job.progress;
  const pct =
    job.status === "done" ? 100
    : !p ? 0
    : job.stage === "maps" ? (p.companies ? 10 : 0)
    : job.stage === "people" ? 10 + 40 * (p.people_searched / Math.max(p.with_domain, 1))
    : job.stage === "emails" ? 50 + 50 * (p.enriched / Math.max(p.contacts, 1))
    : 98;
  return (
    <li>
      <div className="row between">
        <span><span className="strong">{job.name}</span> <JobBadge status={job.status} /></span>
        <span className="muted">{usd(job.spent_usd)} of {usd(job.max_spend_usd)}</span>
      </div>
      <Meter label={job.status === "done" ? "Finished" : job.message ?? "Waiting to start"} value={Math.round(pct)} />
      <div className="row">
        {(job.status === "paused" || job.status === "failed") && <ResumeSearch job={job} onResumed={onChange} />}
        {job.campaign_id && <Link className="link" to={`/outreach?group=${job.campaign_id}`}>See contacts</Link>}
      </div>
    </li>
  );
}
