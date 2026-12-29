import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Button } from "@cloudflare/kumo/components/button";
import { Empty } from "@cloudflare/kumo/components/empty";
import { LayerCard } from "@cloudflare/kumo/components/layer-card";
import { Table } from "@cloudflare/kumo/components/table";
import { api } from "../api";
import { Funnel } from "../components/Funnel";
import { GroupPicker, JobBadge, RenameGroup, ResumeSearch, STAGE_TEXT, When } from "../components/bits";
import { useApi, usd } from "../hooks";

export function Home() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const jobs = useApi(api.jobs, [], 3000);
  const groups = useApi(api.groups, [], 3000);
  const upcoming = useApi(api.upcoming, [], 30_000);

  if (groups.error) return <p className="error">{groups.error}</p>;
  if (!groups.data) return <p className="muted">Loading your groups…</p>;

  // Show the group you picked; otherwise the one being searched now, otherwise the newest.
  const live = jobs.data?.find((j) => j.status === "running") ?? jobs.data?.find((j) => j.status === "paused");
  const find = (id?: number | null) => groups.data!.find((g) => g.id === id);
  const group = find(Number(params.get("group"))) ?? find(live?.campaign_id) ?? groups.data[0];
  const job = jobs.data?.find((j) => j.id === group?.job_id);
  const queued = jobs.data?.filter((j) => j.status === "queued").length ?? 0;
  const refresh = () => { groups.refresh(); jobs.refresh(); };

  if (!group) {
    return (
      <Empty title="No searches yet" description="Pick a business type and a city. You'll see the cost before anything runs."
        contents={<Button variant="primary" onClick={() => navigate("/search")}>Start a search</Button>} />
    );
  }

  return (
    <>
      <LayerCard className="card" render={<section aria-labelledby="results" />}>
        <div className="card-head">
          <div>
            <h2 id="results">Group results</h2>
            <p className="muted">
              {job && job.status !== "done"
                ? `${usd(job.spent_usd)} spent of a ${usd(job.max_spend_usd)} cap`
                : `${group.progress.biz_verified} of ${group.companies} businesses have a verified email`}
            </p>
          </div>
          <div className="row">
            <GroupPicker groups={groups.data} value={group.id} onChange={(id) => setParams({ group: String(id) }, { replace: true })} />
            <RenameGroup key={group.id} group={group} onRenamed={refresh} />
            <Button variant="primary" onClick={() => navigate(`/outreach?group=${group.id}`)}>See contacts</Button>
          </div>
        </div>
        {job && job.status !== "done" && (
          <div className="job-note">
            <JobBadge status={job.status} />
            <span>{job.message}</span>
            {(job.status === "paused" || job.status === "failed") && <ResumeSearch key={job.id} job={job} onResumed={refresh} />}
          </div>
        )}
        <Funnel group={group} job={job} />
        {queued > 0 && <p className="muted">{queued} more {queued === 1 ? "search is" : "searches are"} waiting to start.</p>}
      </LayerCard>

      <div className="split">
        <section aria-labelledby="up-next">
          <div className="section-head">
            <h2 id="up-next">Up next</h2>
            <Link to="/crm" className="link">Open CRM</Link>
          </div>
          {upcoming.data?.length ? (
            <ul className="list">
              {upcoming.data.map((p) => (
                <li key={p.id}>
                  <span>
                    <Link className="link strong" to={`/companies/${p.company_id}`}>{p.name}</Link>
                    <span className="sub">{p.company}, {STAGE_TEXT[p.status].toLowerCase()}</span>
                  </span>
                  <When date={p.follow_up_date!} days={p.days_until} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No follow-ups scheduled. Open a contact in Outreach and set a follow-up date to see it here.</p>
          )}
        </section>

        <section aria-labelledby="groups">
          <div className="section-head">
            <h2 id="groups">Your groups</h2>
            <Link to="/search" className="link">New search</Link>
          </div>
          <LayerCard className="table-card">
            <Table>
              <Table.Header>
                <Table.Row>
                  <Table.Head>Name</Table.Head>
                  <Table.Head className="num">Businesses</Table.Head>
                  <Table.Head className="num">Contacts</Table.Head>
                  <Table.Head className="num">Emails</Table.Head>
                  <Table.Head><span className="sr-only">Rename</span></Table.Head>
                </Table.Row>
              </Table.Header>
              <Table.Body>
                {groups.data.map((g) => (
                  <Table.Row key={g.id}>
                    <Table.Cell>
                      <Link className="link strong" to={`/outreach?group=${g.id}`}>{g.name}</Link>
                      <span className="sub">{[g.query, g.locations.join("; ")].filter(Boolean).join(", ")}</span>
                    </Table.Cell>
                    <Table.Cell className="num">{g.companies}</Table.Cell>
                    <Table.Cell className="num">{g.contacts}</Table.Cell>
                    <Table.Cell className="num">{g.emails}</Table.Cell>
                    <Table.Cell className="num"><RenameGroup compact group={g} onRenamed={refresh} /></Table.Cell>
                  </Table.Row>
                ))}
              </Table.Body>
            </Table>
          </LayerCard>
        </section>
      </div>
    </>
  );
}
