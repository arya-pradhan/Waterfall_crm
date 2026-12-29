import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Button } from "@cloudflare/kumo/components/button";
import { Input } from "@cloudflare/kumo/components/input";
import { XIcon } from "@phosphor-icons/react";
import { useApi } from "../hooks";

const SHOWN = 6;

/** City field with suggestions. Tab or the arrow keys move through them, Enter adds the highlighted one,
    Escape closes the list. Kumo's own autocomplete can't move with Tab, so this is a plain listbox. */
export function CityPicker({ cities, onChange, onTyping }: {
  cities: string[];
  onChange: (cities: string[]) => void;
  /** True while there's text that hasn't become a city yet. */
  onTyping: (typing: boolean) => void;
}) {
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  // web/public/cities.txt: "City, ST" per line, biggest first (US Census 2024). Edit it to add places.
  const list = useApi(() => fetch("/cities.txt").then((r) => r.text()).then((t) => t.split("\n").filter(Boolean)));
  const options = useMemo(() => {
    const q = draft.trim().toLowerCase();
    const out: string[] = [];
    if (q.length < 2) return out;
    for (const c of list.data ?? []) {
      if (c.toLowerCase().startsWith(q) && !cities.includes(c) && out.push(c) === SHOWN) break;
    }
    return out;
  }, [draft, list.data, cities]);
  const showing = open && options.length > 0;

  useEffect(() => onTyping(draft.trim() !== ""), [draft, onTyping]);

  const type = (text: string) => { setDraft(text); setOpen(true); setAt(0); };
  const add = (city: string) => {
    const c = city.trim();
    if (c && !cities.includes(c)) onChange([...cities, c]);
    type("");
  };
  const commit = () => add(showing ? options[at] : draft);

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault(); // never starts the search from here
      commit();
    } else if (showing && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      setAt((at + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if (showing && e.key === "Tab" && (e.shiftKey ? at > 0 : at < options.length - 1)) {
      e.preventDefault(); // past either end, Tab leaves the field as usual
      setAt(at + (e.shiftKey ? -1 : 1));
    } else if (showing && e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    }
  };

  return (
    <div className="city">
      <Input size="lg" ref={input} label="Cities" required={false}
        description="Leave empty to search across the US. Or type a town: Tab moves through the suggestions, Enter adds one."
        value={draft} onChange={(e) => type(e.target.value)} onKeyDown={onKeyDown} onBlur={commit}
        placeholder="Austin, TX" autoComplete="off" role="combobox" aria-autocomplete="list" aria-expanded={showing}
        aria-controls="city-options" aria-activedescendant={showing ? `city-${at}` : undefined} />
      {showing && (
        <ul className="options" id="city-options" role="listbox" aria-label="Matching cities">
          {options.map((c, i) => (
            // mousedown would blur the field first, which adds the highlighted city instead of this one
            <li key={c} id={`city-${i}`} role="option" aria-selected={i === at} onMouseDown={(e) => e.preventDefault()}
              onMouseMove={() => setAt(i)} onClick={() => add(c)}>
              <span><b>{c.slice(0, draft.trim().length)}</b>{c.slice(draft.trim().length).replace(/, \w\w$/, "")}</span>
              <span className="muted">{c.slice(-2)}</span>
            </li>
          ))}
        </ul>
      )}
      {cities.length > 0 && (
        <div className="chips">
          {cities.map((c) => (
            <span className="chip" key={c}>
              {c}
              <Button size="sm" variant="ghost" shape="circle" icon={XIcon} aria-label={`Remove ${c}`}
                onClick={() => { onChange(cities.filter((x) => x !== c)); input.current?.focus(); }} />
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
