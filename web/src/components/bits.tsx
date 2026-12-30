import { useState, type FormEvent, type ReactElement } from "react";
import { Badge } from "@cloudflare/kumo/components/badge";
import { Button } from "@cloudflare/kumo/components/button";
import { Dialog } from "@cloudflare/kumo/components/dialog";
import { Input } from "@cloudflare/kumo/components/input";
import { Select } from "@cloudflare/kumo/components/select";
import { Tooltip } from "@cloudflare/kumo/components/tooltip";
import { PencilSimpleIcon } from "@phosphor-icons/react";
import { api, STAGES, type Group, type Job, type Stage } from "../api";
import { relativeDays } from "../hooks";

export const STAGE_TEXT: Record<Stage, string> = {
  new: "New",
  contacted: "Contacted",
  replied: "Replied",
  meeting: "Meeting",
  closed: "Closed",
};

export const JOB_TEXT: Record<Job["status"], string> = {
  queued: "Waiting to start",
  running: "Running",
  paused: "Paused",
  done: "Finished",
  failed: "Stopped with an error",
};

const JOB_BADGE = { queued: "neutral", running: "info", paused: "warning", done: "success", failed: "error" } as const;
export const JobBadge = ({ status }: { status: Job["status"] }) => <Badge variant={JOB_BADGE[status]}>{JOB_TEXT[status]}</Badge>;

/** Verifier verdict next to an email. "valid" only means the mailbox exists. */
export function EmailBadge({ status }: { status: string | null }) {
  if (!status) return null;
  const [variant, label, help] =
    status === "valid" ? (["success", "Verified", "The mailbox exists. It doesn't prove the address belongs to this person."] as const)
    : status === "invalid" ? (["error", "Invalid", "This mailbox doesn't exist. Don't send to it."] as const)
    : /risky|catch_all|accept_all/.test(status) ? (["warning", "Can't confirm", "This company's server accepts any address, so this one can't be checked."] as const)
    : (["neutral", "Unknown", "The verifier couldn't tell."] as const);
  return (
    <Tooltip content={help} render={<span className="tip" tabIndex={0} />}>
      <Badge variant={variant}>{label}</Badge>
    </Tooltip>
  );
}

/** Fit score; the reasons behind it show on hover or keyboard focus. */
export function Score({ score, reason }: { score: number | null; reason: string | null }) {
  if (score == null) return <span className="muted">—</span>;
  return (
    <Tooltip content={<ul className="reasons">{(reason ?? "No reasons recorded").split("; ").map((r) => <li key={r}>{r}</li>)}</ul>}
      render={<span className="tip score" tabIndex={0} />}>
      {score}
    </Tooltip>
  );
}

export function StageSelect({ value, onChange, label }: { value: Stage; onChange: (s: Stage) => void; label: string }) {
  return (
    <Select aria-label={label} className="stage-select" value={value} onValueChange={(v) => v && onChange(v as Stage)} renderValue={(v) => STAGE_TEXT[v as Stage]}>
      {STAGES.map((s) => <Select.Option key={s} value={s}>{STAGE_TEXT[s]}</Select.Option>)}
    </Select>
  );
}

export function When({ date }: { date: string }) {
  const d = Math.round((new Date(`${date}T00:00`).getTime() - new Date(new Date().toDateString()).getTime()) / 86400000);
  return <span className={`when${d < 0 ? " overdue" : d <= 2 ? " soon" : ""}`}>{relativeDays(d)}</span>;
}

/** Results of the optional phone and personal email lookups. */
export function PersonalContact({ phone, phoneType, email }: { phone: string | null; phoneType: string | null; email: string | null }) {
  return (
    <>
      {phone && <a className="link sub" href={`tel:${phone}`}>{phone}{phoneType && ` (${phoneType})`}</a>}
      {email && <span className="sub">{email} (personal)</span>}
    </>
  );
}

/** Flags the scorer raised, pulled out of the score reason so they're visible in tables. */
export function Flags({ reason }: { reason: string | null }) {
  if (!reason) return null;
  const flags = reason.split("; ").filter((r) => r.startsWith("WRONG-COMPANY") || r.includes("≠"));
  if (!flags.length) return null;
  return (
    <div className="flag">
      {flags.map((f) => <div key={f}>{f.startsWith("WRONG-COMPANY") ? "Possible wrong company: " + f.split(": ")[1] : f.replace(/^email domain (\S+) ≠ company domain (\S+).*/, "Email is at $1, but the website is $2")}</div>)}
    </div>
  );
}

/** A button that asks for one value in a dialog. Stays open and shows the error if saving fails. */
function AskButton({ trigger, title, description, label, initial, type = "text", action, onSubmit }: {
  trigger: ReactElement<Record<string, unknown>>;
  title: string;
  description: string;
  label: string;
  initial: string;
  type?: "text" | "number";
  action: string;
  onSubmit: (value: string) => Promise<unknown>;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await onSubmit(value.trim());
      setOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <Dialog.Root open={open} onOpenChange={(o: boolean) => { setOpen(o); setValue(initial); setError(null); }}>
      <Dialog.Trigger render={trigger} />
      <Dialog size="lg" className="ask">
        <Dialog.Title className="ask-title">{title}</Dialog.Title>
        <Dialog.Description className="muted">{description}</Dialog.Description>
        <form className="stack" onSubmit={submit}>
          <Input label={label} type={type} value={value} onChange={(e) => setValue(e.target.value)} autoFocus onFocus={(e) => e.target.select()} required maxLength={80}
            {...(type === "number" && { min: 0.01, step: 0.01 })} error={error ?? undefined} />
          <div className="row end">
            <Dialog.Close render={<Button type="button">Cancel</Button>} />
            <Button type="submit" variant="primary" disabled={!value.trim()}>{action}</Button>
          </div>
        </form>
      </Dialog>
    </Dialog.Root>
  );
}

export function RenameGroup({ group, onRenamed, compact }: { group: Pick<Group, "id" | "name">; onRenamed: () => void; compact?: boolean }) {
  return (
    <AskButton
      trigger={compact
        ? <Button variant="ghost" shape="square" icon={PencilSimpleIcon} aria-label={`Rename ${group.name}`} />
        : <Button icon={PencilSimpleIcon}>Rename</Button>}
      title="Rename group"
      description="Only the name changes. Its businesses, contacts and notes stay as they are."
      label="Group name"
      initial={group.name}
      action="Save name"
      onSubmit={async (name) => { await api.renameGroup(group.id, name); onRenamed(); }}
    />
  );
}

export function ResumeSearch({ job, onResumed }: { job: Job; onResumed: () => void }) {
  return (
    <AskButton
      trigger={<Button variant="primary">Resume search</Button>}
      title="Resume search"
      description="It continues where it stopped. Results you already paid for aren't charged again."
      label="Total spending cap (USD)"
      type="number"
      initial={Math.max(job.max_spend_usd * 1.5, job.spent_usd + 0.25).toFixed(2)}
      action="Resume search"
      onSubmit={async (cap) => { await api.resumeJob(job.id, Number(cap)); onResumed(); }}
    />
  );
}

export function GroupPicker({ groups, value, onChange }: { groups: Group[]; value: number; onChange: (id: number) => void }) {
  return (
    <Select aria-label="Group" className="group-select" value={value} onValueChange={(v) => v && onChange(Number(v))}
      renderValue={(v) => groups.find((g) => g.id === v)?.name ?? "Choose a group"}>
      {groups.map((g) => <Select.Option key={g.id} value={g.id}>{g.name}</Select.Option>)}
    </Select>
  );
}
