import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Button } from "@cloudflare/kumo/components/button";
import { Input, InputArea } from "@cloudflare/kumo/components/input";
import { LayerCard } from "@cloudflare/kumo/components/layer-card";
import { api, type Person, type Stage } from "../api";
import { EmailBadge, Flags, Score, STAGE_TEXT, StageSelect } from "../components/bits";
import { useApi } from "../hooks";

export function CompanyPage() {
  const id = Number(useParams().id);
  const company = useApi(() => api.company(id), [id]);
  const [note, setNote] = useState("");

  if (company.error) return <p className="error">{company.error}</p>;
  const c = company.data;
  if (!c) return null;

  const addNote = async (e: FormEvent) => {
    e.preventDefault();
    if (!note.trim()) return;
    await api.addCompanyNote(id, note.trim());
    setNote("");
    company.refresh();
  };

  return (
    <>
      <header className="stack tight">
        {c.groups[0] && <p><Link className="link" to={`/outreach?group=${c.groups[0].id}`}>Back to {c.groups[0].name}</Link></p>}
        <h2 className="company-name">{c.name}</h2>
        <div className="facts">
          {c.category && <span>{c.category}</span>}
          {c.rating != null && <span>{c.rating}★ from {c.review_count} reviews</span>}
          {c.phone && <a className="link" href={`tel:${c.phone}`}>{c.phone}</a>}
          {c.address && <span>{c.address}</span>}
          {c.industry && <span>{c.industry}</span>}
          {c.size && <span>{c.size} employees</span>}
          {c.revenue && <span>{c.revenue} revenue</span>}
        </div>
        {c.description && <p className="about">{c.description}</p>}
        <div className="row">
          {c.website && <a href={c.website} target="_blank" rel="noreferrer" className="link">Open website</a>}
          {c.maps_url && <a href={c.maps_url} target="_blank" rel="noreferrer" className="link">Open in Google Maps</a>}
        </div>
      </header>

      <div className="profile-grid">
        <section className="stack" aria-labelledby="contacts">
          <h2 id="contacts">Contacts</h2>
          {c.people.length ? (
            c.people.map((p) => <Contact key={p.id} person={p} onChange={company.refresh} />)
          ) : (
            <p className="muted">No decision-maker found for this business. Add what you learn in the notes.</p>
          )}
        </section>

        <section className="stack" aria-labelledby="notes">
          <h2 id="notes">Notes</h2>
          <form className="stack tight" onSubmit={addNote}>
            <InputArea rows={4} value={note} onChange={(e) => setNote(e.target.value)} placeholder="What did you learn from their website? Anything to mention when you reach out?" aria-label="New note" />
            <div><Button type="submit" disabled={!note.trim()}>Add note</Button></div>
          </form>
          {c.notes.map((n) => (
            <div className="note" key={n.id}>
              <span className="sub">{new Date(n.created_at + "Z").toLocaleString()}</span>
              {n.note}
            </div>
          ))}
        </section>
      </div>
    </>
  );
}

/** "status:contacted" -> "Moved to Contacted", in the words the rest of the app uses. */
function activityText(kind: string, note: string | null): string {
  if (kind.startsWith("status:")) return `Moved to ${STAGE_TEXT[kind.slice(7) as Stage] ?? kind.slice(7)}`;
  if (kind === "follow_up_date") return note ? `Follow-up set for ${note}` : "Follow-up cleared";
  return note ? `${kind}: ${note}` : kind;
}

function Contact({ person: p, onChange }: { person: Person; onChange: () => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const update = async (patch: Parameters<typeof api.updatePerson>[1]) => {
    await api.updatePerson(p.id, patch);
    onChange();
  };
  const showDraft = async () => setDraft(draft ? null : (await api.draft(p.id)).draft);
  const copy = async () => {
    await navigator.clipboard.writeText(draft ?? "");
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <LayerCard className="card" render={<article />}>
      <div className="row between top">
        <div>
          <h3>{p.name}</h3>
          {p.title && <span className="sub">{p.title}</span>}
        </div>
        <span className="muted">Fit score <Score score={p.score} reason={p.score_reason} /></span>
      </div>
      <div>
        <span className="email">
          {p.email ?? <span className="muted">No email found</span>}
          <EmailBadge status={p.email_status} />
          {p.linkedin_url && <a href={p.linkedin_url} target="_blank" rel="noreferrer" className="link">LinkedIn</a>}
        </span>
        {p.phone && <a className="link sub" href={`tel:${p.phone}`}>{p.phone}{p.phone_type && ` (${p.phone_type})`}</a>}
        {p.personal_email && <span className="sub">{p.personal_email} (personal)</span>}
        <Flags reason={p.score_reason} />
      </div>
      <div className="row bottom">
        <div className="field">
          <span>Stage</span>
          <StageSelect value={p.status} label={`Stage for ${p.name}`} onChange={(status) => update({ status })} />
        </div>
        <Input type="date" label="Follow up on" value={p.follow_up_date ?? ""} onChange={(e) => update({ follow_up_date: e.target.value || null })} />
        {p.email && <Button onClick={showDraft}>{draft ? "Hide draft" : "Show draft email"}</Button>}
      </div>
      {draft && (
        <div className="stack tight">
          <pre className="draft">{draft}</pre>
          <div className="row">
            <Button variant="primary" onClick={copy}>{copied ? "Copied" : "Copy draft"}</Button>
            <span className="muted">Send it from your own email, then set the stage to Contacted.</span>
          </div>
        </div>
      )}
      {!!p.activity?.length && (
        <ul className="activity">
          {p.activity.slice(0, 5).map((a, i) => (
            <li key={i}>{new Date(a.created_at + "Z").toLocaleDateString()}: {activityText(a.kind, a.note)}</li>
          ))}
        </ul>
      )}
    </LayerCard>
  );
}
