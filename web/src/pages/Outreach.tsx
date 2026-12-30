import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Checkbox } from "@cloudflare/kumo/components/checkbox";
import { LayerCard } from "@cloudflare/kumo/components/layer-card";
import { Table } from "@cloudflare/kumo/components/table";
import { api, type ContactRow, type Stage } from "../api";
import { EmailBadge, Flags, GroupPicker, RenameGroup, Score, StageSelect } from "../components/bits";
import { useApi } from "../hooks";

export function Outreach() {
  const [params, setParams] = useSearchParams();
  const groups = useApi(api.groups);
  const groupId = Number(params.get("group")) || groups.data?.[0]?.id;
  const rows = useApi(() => (groupId ? api.groupContacts(groupId) : Promise.resolve([] as ContactRow[])), [groupId]);
  const [withEmail, setWithEmail] = useState(false);

  const setStage = async (row: ContactRow, status: Stage) => {
    await api.updatePerson(row.person_id!, { status });
    rows.setData((rows.data ?? []).map((r) => (r.person_id === row.person_id ? { ...r, status } : r)));
  };

  if (groups.error) return <p className="error">{groups.error}</p>;
  if (!groups.data) return <p className="muted">Loading your groups…</p>;
  const group = groups.data.find((g) => g.id === groupId);
  if (!group) {
    return <p className="muted">{groups.data.length ? "That group doesn't exist." : "No groups yet."} <Link className="link" to="/search">Run a search</Link> and its businesses show up here.</p>;
  }
  const sized = (rows.data ?? []).some((r) => r.size); // sizes were looked at in this group
  const shown = (rows.data ?? []).filter((r) => !withEmail || r.email);

  return (
    <section className="stack" aria-label="Contacts in this group">
      <div className="row between">
        <div className="row">
          <GroupPicker groups={groups.data} value={group.id} onChange={(id) => setParams({ group: String(id) })} />
          <RenameGroup key={group.id} group={group} onRenamed={groups.refresh} />
        </div>
        <Checkbox label="Only contacts with an email" checked={withEmail} onCheckedChange={(c) => setWithEmail(c === true)} />
      </div>
      <p className="muted">{group.companies} businesses{group.progress.skipped > 0 && ` (${group.progress.skipped} skipped by your filters, listed last)`}, {group.contacts} contacts, {group.emails} emails. Open a business to draft an email or add notes. Point at a score to see the reasons.</p>
      {rows.error && <p className="error">{rows.error}</p>}
      <LayerCard className="table-card">
        <Table>
          <Table.Header>
            <Table.Row>
              <Table.Head>Business</Table.Head>
              <Table.Head>Contact</Table.Head>
              <Table.Head>Email and phone</Table.Head>
              <Table.Head className="num">Score</Table.Head>
              <Table.Head>Stage</Table.Head>
            </Table.Row>
          </Table.Header>
          <Table.Body>
            {shown.map((r) => (
              <Table.Row key={`${r.company_id}-${r.person_id ?? "none"}`}>
                <Table.Cell>
                  <Link className="link strong" to={`/companies/${r.company_id}`}>{r.company}</Link>
                  {r.skipped && <span className="sub skipped">Skipped: {r.skipped}</span>}
                  {r.place && <span className="sub place" title={r.address ?? undefined}>{r.place}</span>}
                  <span className="sub">
                    {[r.rating != null && `${r.rating}★ (${r.review_count})`, r.domain ?? "no website", r.size ? `${r.size} employees` : sized && "size unknown"].filter(Boolean).join(", ")}
                  </span>
                </Table.Cell>
                <Table.Cell>
                  {r.name ?? <span className="muted">{r.skipped ? "Not looked up" : "No contact found"}</span>}
                  {r.title && <span className="sub">{r.title}</span>}
                </Table.Cell>
                <Table.Cell>
                  <span className="email">{r.email ?? <span className="muted">—</span>}<EmailBadge status={r.email_status} /></span>
                  {r.person_phone && <a className="link sub" href={`tel:${r.person_phone}`}>{r.person_phone}{r.phone_type && ` (${r.phone_type})`}</a>}
                  {r.personal_email && <span className="sub">{r.personal_email} (personal)</span>}
                  <Flags reason={r.score_reason} />
                </Table.Cell>
                <Table.Cell className="num"><Score score={r.score} reason={r.score_reason} /></Table.Cell>
                <Table.Cell>{r.person_id && r.status && <StageSelect value={r.status} label={`Stage for ${r.name}`} onChange={(s) => setStage(r, s)} />}</Table.Cell>
              </Table.Row>
            ))}
          </Table.Body>
        </Table>
      </LayerCard>
    </section>
  );
}
