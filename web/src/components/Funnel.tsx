import { Tooltip } from "@cloudflare/kumo/components/tooltip";
import type { Group, Job } from "../api";

// One row per pipeline stage, all counted in businesses and drawn from the same zero line,
// so bar lengths compare directly. `stage` is the job step that fills the row in.
const ORDER = ["maps", "people", "emails", "extras", "scoring", "done"];
const ROWS = [
  { key: "companies", label: "Businesses found", hint: "Listed on Google Maps", stage: "maps", shade: "#123a7a" },
  { key: "matching", label: "Match your filters", hint: "The rest were skipped", stage: "maps", shade: "#164691" },
  { key: "with_domain", label: "Have a website", hint: "Needed to look up people", stage: "maps", shade: "#1a51a8" },
  { key: "biz_contact", label: "Decision-maker found", hint: "Owner or senior manager", stage: "people", shade: "#2468d2" },
  { key: "biz_email", label: "Email found", hint: "For at least one contact", stage: "emails", shade: "#4583e4" },
  { key: "biz_verified", label: "Email verified", hint: "The mailbox exists", stage: "emails", shade: "#5c93e6" },
] as const; // shade: one blue, dark to light down the stages; the lightest still stands out on white

export function Funnel({ group, job }: { group: Group; job?: Job }) {
  const p = group.progress;
  const rows = ROWS.filter((r) => r.key !== "matching" || p.skipped > 0);
  const unfinished = job && job.status !== "done";
  const reached = ORDER.indexOf(unfinished ? job.stage ?? "maps" : "done");

  return (
    <table className="funnel">
      <caption className="sr-only">Businesses in {group.name} that reached each stage</caption>
      <thead>
        <tr><th scope="col">Stage</th><td /><th scope="col" className="num">Businesses</th><th scope="col" className="num">Share</th></tr>
      </thead>
      <tbody>
        {rows.map((r, i) => {
          const at = ORDER.indexOf(r.stage);
          const waiting = at > reached;
          const active = job?.status === "running" && at === reached;
          const n = p[r.key];
          const share = p.companies ? Math.round((n / p.companies) * 100) : 0;
          const lost = i ? p[rows[i - 1].key] - n : 0;
          const detail = `${r.label}: ${n} of ${p.companies} businesses (${share}%)` + (lost ? `. ${lost} fewer than the stage above.` : "");
          return (
            <tr key={r.key}>
              <th scope="row">
                {r.label}
                <span className="hint">{i === 0 && group.kind === "list" ? "Imported from your file" : r.hint}</span>
              </th>
              <td className="plot">
                {!waiting && (
                  <Tooltip content={detail} render={<div className={`hit${active ? " active" : ""}`} tabIndex={0} role="img" aria-label={detail} />}>
                    <span className="bar" style={{ width: `${share}%`, ["--shade" as string]: r.shade }} />
                  </Tooltip>
                )}
              </td>
              <td className="num count">{waiting ? <span className="hint">Waiting</span> : n}</td>
              <td className="num">{waiting ? "" : `${share}%`}</td>
            </tr>
          );
        })}
      </tbody>
      <tfoot aria-hidden="true">
        <tr>
          <td />
          <td className="axis">{[0, 25, 50, 75, 100].map((t) => <span key={t} style={{ left: `${t}%` }}>{t}%</span>)}</td>
          <td colSpan={2} />
        </tr>
      </tfoot>
    </table>
  );
}
