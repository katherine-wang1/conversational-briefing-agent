import { useEffect, useState } from "react";
import type { HistoryItem } from "../contracts/api";
import { Sources } from "../components/Sources";
import { api } from "../lib/api";
import { ErrorLine, Page } from "../components/Page";
import { longDate } from "./words";

export function History() {
  const [items, setItems] = useState<HistoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    api.history(14).then(setItems, (e) => setError(String(e)));
  }, []);

  // The backend lists briefs and sessions; a session's turns come from its transcript, on demand.
  const toggle = (id: string) => {
    const next = open === id ? null : id;
    setOpen(next);
    const it = items?.find((x) => x.brief_id === next);
    if (!it || it.turns || !it.session_id) return;
    api.transcript(it.session_id).then(
      (turns) => setItems((xs) => xs?.map((x) => (x.brief_id === id ? { ...x, turns } : x)) ?? null),
      (e) => setError(String(e)),
    );
  };

  return (
    <Page title="Past briefs">
      {error && <ErrorLine>{error}</ErrorLine>}
      {items?.length === 0 && <p className="soft">No past briefs yet.</p>}
      {items?.map((it) => (
        <section key={it.brief_id} className="day">
          <button className="day-head" onClick={() => toggle(it.brief_id)} aria-expanded={open === it.brief_id}>
            <span className="day-date">{longDate(it.local_date)}</span>
            <span className="soft small">
              {it.headlines.length} stories{it.session_id ? (open === it.brief_id ? " · hide conversation" : " · show conversation") : ""}
            </span>
          </button>
          <ul className="day-stories">
            {it.headlines.map((h) => (
              <li key={h}>{h}</li>
            ))}
          </ul>
          {open === it.brief_id && it.turns?.length === 0 && <p className="small soft">No conversation that day.</p>}
          {open === it.brief_id && !!it.turns?.length && (
            <div className="transcript">
              {it.turns.map((t, i) => (
                <div key={i} className={`line ${t.role}`}>
                  <span className="who">{t.role === "user" ? "You" : "The Daily"}</span>
                  <p>{t.text}</p>
                  {t.role === "agent" && <Sources sources={t.sources} citations={t.citations} />}
                </div>
              ))}
            </div>
          )}
        </section>
      ))}
    </Page>
  );
}
