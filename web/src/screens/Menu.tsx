import { useEffect, useState } from "react";
import { Orb } from "../components/Orb";
import { api } from "../lib/api";
import { briefSeconds } from "../lib/duration";
import { navigate, type Route } from "../lib/router";
import { settings } from "../lib/settings";
import { useStore } from "../lib/store";
import { useConversation } from "../session/instance";
import { useToday } from "../session/today";
import { greeting, longDate, spokenCount, spokenMinutes } from "./words";

/** Everything that isn't the drive: today's stories, the conversation, and the app's other pages.
 * No cards or dividers; type size and spacing do the grouping. */
export function Menu() {
  const conv = useConversation();
  const s = useStore(conv.state);
  const st = useStore(settings);
  const { brief } = useToday();
  const [openQs, setOpenQs] = useState(0);

  useEffect(() => {
    api
      .questions()
      .then((qs) => setOpenQs(qs.filter((q) => q.status === "open" || q.status === "researching").length))
      .catch(() => {});
  }, []);

  const script = brief?.script ?? null;
  const live = !["idle", "ready", "ended"].includes(s.phase);
  const secs = briefSeconds(brief?.manifest, script, st.playback_rate);
  const badge = openQs + s.openQuestions;
  const startLabel = live ? "Back" : s.segmentIndex > 0 ? "Resume" : "Start";

  const links: { route: Route; label: string; badge?: number; testid?: string }[] = [
    { route: "brief", label: live ? "This conversation" : "Today's brief", testid: "menu-brief" },
    { route: "questions", label: "Open questions", badge },
    { route: "history", label: "Past briefs" },
    { route: "memory", label: "What I remember" },
    { route: "settings", label: "Settings", testid: "menu-settings" },
  ];

  return (
    <div className="page menu" data-testid="menu">
      <header className="page-top">
        <span />
        <button className="menu-start" onClick={() => navigate("today")} data-testid="menu-start" aria-label={`${startLabel}: back to the drive screen`}>
          <span>{startLabel}</span>
          <Orb small />
        </button>
      </header>

      <section className="menu-hello">
        <span className="eyebrow">{longDate(script?.local_date)}</span>
        <h1>
          {greeting()}.{" "}
          <span className="soft">
            {script
              ? `${spokenCount(script.stories.length)} stories today, ${spokenMinutes(secs)}.`
              : brief?.status === "pending"
                ? "Your brief is on its way."
                : "No brief yet today."}
          </span>
        </h1>
      </section>

      {script && script.stories.length > 0 && (
        <ol className="stories">
          {script.stories.map((story, i) => (
            <li key={story.story_ref} className={story.story_ref === s.storyRef && live ? "now" : ""}>
              <span className="num">{String(i + 1).padStart(2, "0")}</span>
              <span>
                {story.headline}
                <em>{story.why_tag}</em>
              </span>
            </li>
          ))}
        </ol>
      )}

      <nav className="menu-links">
        {links.map((l) => (
          <a key={l.route} href={`#/${l.route}`} data-testid={l.testid}>
            <span>{l.label}</span>
            {!!l.badge && (
              <span className="badge" data-testid="oq-badge">
                {l.badge}
              </span>
            )}
          </a>
        ))}
      </nav>
    </div>
  );
}
