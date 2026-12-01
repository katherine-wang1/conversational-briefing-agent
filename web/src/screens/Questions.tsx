import { useEffect, useState } from "react";
import type { OpenQuestion } from "../contracts/api";
import { api } from "../lib/api";
import { ErrorLine, Page } from "../components/Page";

export function Questions() {
  const [items, setItems] = useState<OpenQuestion[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.questions().then(setItems, (e) => setError(String(e)));
  }, []);

  const dismiss = async (id: string) => {
    try {
      const q = await api.dismissQuestion(id);
      setItems((xs) => xs?.map((x) => (x.id === id ? q : x)) ?? null);
    } catch (e) {
      setError(String(e));
    }
  };

  const visible = items?.filter((q) => q.status !== "dismissed") ?? [];

  return (
    <Page title="Open questions" intro="Things you asked that I'm still looking into. Answers come in your next brief.">
      {error && <ErrorLine>{error}</ErrorLine>}
      {items && visible.length === 0 && <p className="soft">Nothing open right now.</p>}
      <div className="qs">
        {visible.map((q) => (
          <section key={q.id} className="q">
            <p className="q-text">{q.question}</p>
            <p className="small soft">
              <span className={`status ${q.status}`}>{q.status}</span> · asked {new Date(q.created_at).toLocaleDateString()}
            </p>
            {q.answer && <p className="answer">{q.answer.text}</p>}
            {q.status !== "answered" && (
              <button className="text-btn small" onClick={() => void dismiss(q.id)}>
                Dismiss
              </button>
            )}
          </section>
        ))}
      </div>
    </Page>
  );
}
