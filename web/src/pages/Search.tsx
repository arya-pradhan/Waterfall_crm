import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Banner } from "@cloudflare/kumo/components/banner";
import { Button } from "@cloudflare/kumo/components/button";
import { Checkbox } from "@cloudflare/kumo/components/checkbox";
import { Input } from "@cloudflare/kumo/components/input";
import { LayerCard } from "@cloudflare/kumo/components/layer-card";
import { Meter } from "@cloudflare/kumo/components/meter";
import { Select } from "@cloudflare/kumo/components/select";
import { api, type Estimate, type Filters, type Job, type OptionKey } from "../api";
import { CityPicker } from "../components/CityPicker";
import { JobBadge, ResumeSearch } from "../components/bits";
import { useApi, usd } from "../hooks";

/** Whole cents, so the breakdown lines up: $0.14, or <$0.01. */
const cents = (n: number) => (n > 0 && n < 0.01 ? "<$0.01" : usd(n));

const SIZES = { 0: "Any size", 19: "Under 20", 99: "Under 100", 249: "Under 250" };
const RATINGS = { 0: "Any rating", 3.5: "3.5 and up", 4: "4.0 and up", 4.5: "4.5 and up" };

/** A labelled dropdown of number -> text, where 0 means "any". */
function Pick({ label, choices, value, onChange }: { label: string; choices: Record<number, string>; value?: number; onChange: (n?: number) => void }) {
  return (
    <Select size="lg" label={label} value={value ?? 0} onValueChange={(v) => onChange(Number(v) || undefined)} renderValue={(v) => choices[Number(v)]}>
      {Object.entries(choices).sort(([a], [b]) => Number(a) - Number(b)).map(([n, text]) => <Select.Option key={n} value={Number(n)}>{text}</Select.Option>)}
    </Select>
  );
}

export function Search() {
  const [query, setQuery] = useState("");
  const [name, setName] = useState("");
  const [cities, setCities] = useState<string[]>([]);
  const [typingCity, setTypingCity] = useState(false);
  const [perCity, setPerCity] = useState(20);
  const [total, setTotal] = useState(100); // businesses wanted when there are no cities
  const [options, setOptions] = useState<OptionKey[]>([]);
  const [filters, setFilters] = useState<Filters>({});
  const setFilter = (key: keyof Filters, n?: number) => setFilters({ ...filters, [key]: n });
  const badRange = filters.min_reviews != null && filters.max_reviews != null && filters.min_reviews > filters.max_reviews;
  const count = cities.length ? perCity : total;
  const [cap, setCap] = useState("");
  const [capTouched, setCapTouched] = useState(false);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const jobs = useApi(api.jobs, [], 3000);
  const optionList = useApi(api.options);

  // Re-estimate shortly after the inputs settle; prefill the cap until the user edits it.
  useEffect(() => {
    if (query.trim().length < 2 || typingCity || badRange) return setEstimate(null);
    let stale = false; // an older answer must not replace a newer one
    const t = setTimeout(async () => {
      try {
        const e = await api.estimate({ query, locations: cities, per_location: count, options, filters });
        if (stale) return;
        setEstimate(e);
        if (!capTouched) setCap(e.suggested_cap_usd.toFixed(2));
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, 400);
    return () => { stale = true; clearTimeout(t); };
  }, [query, cities, typingCity, count, options, filters, badRange, capTouched]);

  const start = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setStarting(true);
    try {
      await api.startSearch({ query: query.trim(), locations: cities, per_location: count, options, filters, name: name.trim() || undefined, max_spend: Number(cap) || undefined });
      setQuery("");
      setName("");
      setCities([]);
      setOptions([]);
      setFilters({});
      setCapTouched(false);
      jobs.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const filtering = Object.values(filters).some((v) => v != null);
  const ready = query.trim().length >= 2 && !typingCity && !badRange && Number(cap) > 0;

  // Same default the server uses (db.group_name).
  const defaultName = !query.trim() ? "HVAC contractor in Austin, TX"
    : cities.length ? `${query.trim()} in ${cities[0].replace(/, USA$/, "")}${cities.length > 1 ? ` (+${cities.length - 1} more)` : ""}`
    : `${query.trim()} across the US`;

  return (
    <>
      <div className="search-grid">
        <form className="stack" onSubmit={start}>
          <Input size="lg" label="Business type" description="What you'd type into Google Maps" value={query}
            onChange={(e) => setQuery(e.target.value)} placeholder="HVAC contractor" required />
          <CityPicker cities={cities} onChange={setCities} onTyping={setTypingCity} />
          <Input size="lg" label="Group name" required={false} description="Results are saved under this name. You can rename it later."
            value={name} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder={defaultName} />
          <fieldset className="options-set">
            <legend>Only keep businesses with</legend>
            <p className="sub">The rest are skipped before their emails and phones are looked up, so filters usually save money.</p>
            <div className="pair">
              <Pick label="Employees" choices={SIZES} value={filters.max_employees} onChange={(n) => setFilter("max_employees", n)} />
              <Pick label="Google rating" choices={RATINGS} value={filters.min_rating} onChange={(n) => setFilter("min_rating", n)} />
              {([["min_reviews", "Fewest reviews"], ["max_reviews", "Most reviews"]] as const).map(([key, label]) => (
                <Input key={key} size="lg" type="number" label={label} required={false} min={0} placeholder="Any" value={filters[key] ?? ""}
                  onChange={(e) => setFilter(key, e.target.value === "" ? undefined : Math.max(0, Math.floor(Number(e.target.value))))} />
              ))}
            </div>
            {badRange && <p className="error">Fewest reviews can't be more than most reviews.</p>}
            {filters.max_employees && <p className="sub">Size usually comes free with the people search. When it doesn't, it's looked up: 30 free a day, then up to $0.002 each. If it's still unknown, the business is kept.</p>}
          </fieldset>
          <fieldset className="options-set">
            <legend>Also look up</legend>
            <p className="sub">Every search finds the person in charge and their work email. These add to the cost.</p>
            {optionList.data?.map((o) => {
              const line = estimate?.lines.find((l) => l.key === o.key);
              return (
                <div className="option" key={o.key}>
                  <Checkbox label={o.label} checked={options.includes(o.key)}
                    onCheckedChange={(on) => setOptions(on === true ? [...options, o.key] : options.filter((k) => k !== o.key))} />
                  <span className="price">{line ? `+${cents(line.cost_usd)}` : ""}</span>
                  <span className="sub">{o.about}. Costs {o.price}{o.key === "company" && ", after 30 free a day"}.</span>
                </div>
              );
            })}
          </fieldset>
          <div className="pair">
            <Input size="lg" type="number" label={cities.length ? "Businesses per city" : "Businesses in total"} description="Between 1 and 500" min={1} max={500} value={count}
              onChange={(e) => (cities.length ? setPerCity : setTotal)(Math.max(1, Math.min(500, Number(e.target.value) || 1)))} />
            <Input size="lg" type="number" label="Spending cap (USD)" description="The search pauses before going over" min={0.01} step={0.01} value={cap}
              onChange={(e) => { setCap(e.target.value); setCapTouched(true); }} />
          </div>
          {error && <Banner variant="error" title="The search didn't start" description={error} />}
          <div><Button type="submit" size="lg" variant="primary" disabled={!ready} loading={starting}>Start search</Button></div>
        </form>

        <LayerCard className="card estimate" render={<aside aria-live="polite" />}>
          {estimate ? (
            <>
              <h2>{filtering ? "Estimated cost, at most" : "Estimated cost"}</h2>
              <span className="big">{usd(estimate.cost_usd)}</span>
              <dl>
                <dt>Time</dt><dd>about {estimate.minutes < 1 ? "1 minute" : `${Math.round(estimate.minutes)} minutes`}</dd>
                <dt>{filtering ? "Businesses checked" : "Businesses"}</dt><dd>up to {estimate.companies}</dd>
                <dt>Contacts</dt><dd>about {estimate.contacts}</dd>
              </dl>
              <table className="costs">
                <thead><tr><th>Step</th><th>Lookups</th><th>Free</th><th>Cost</th></tr></thead>
                <tbody>
                  {estimate.lines.filter((l) => l.chosen).map((l) => (
                    <tr key={l.key}><th>{l.label}</th><td>{l.count}</td><td>{l.free || "—"}</td><td>{cents(l.cost_usd)}</td></tr>
                  ))}
                </tbody>
              </table>
              {estimate.cities.length > 0 && (
                <p>Looks in the biggest US cities, up to 20 businesses each: {estimate.cities.slice(0, 4).join("; ")}{estimate.cities.length > 4 && ` and ${estimate.cities.length - 4} more`}.</p>
              )}
              {filtering && <p>Your filters should bring this down. How far depends on how many businesses they skip.</p>}
              <p className="muted">Counts the free calls you have left today{estimate.without_free_usd > estimate.cost_usd && `; without them it would be ${usd(estimate.without_free_usd)}`}. Based on {estimate.basis}. Most lookups that find nothing are free.</p>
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
              <p className="muted">Add a business type to see the cost. Nothing is sent to anyone.</p>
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
    : job.stage === "emails" ? 50 + 40 * (p.enriched / Math.max(p.contacts, 1))
    : job.stage === "extras" ? 92
    : 98;
  return (
    <li>
      <div className="row between">
        <span><span className="strong">{job.name}</span> <JobBadge status={job.status} /></span>
        <span className="muted">{!!p?.skipped && `${p.skipped} of ${p.companies} skipped by filters, `}{usd(job.spent_usd)} of {usd(job.max_spend_usd)}</span>
      </div>
      <Meter label={job.status === "done" ? "Finished" : job.message ?? "Waiting to start"} value={Math.round(pct)} />
      <div className="row">
        {(job.status === "paused" || job.status === "failed") && <ResumeSearch job={job} onResumed={onChange} />}
        {job.campaign_id && <Link className="link" to={`/outreach?group=${job.campaign_id}`}>See contacts</Link>}
      </div>
    </li>
  );
}
