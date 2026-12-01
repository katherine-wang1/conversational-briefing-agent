import { useEffect, useState } from "react";
import type { Me } from "../contracts/api";
import { FeedbackIcon } from "../components/FeedbackSheet";
import { Orb } from "../components/Orb";
import { api } from "../lib/api";
import { navigate, type Route } from "../lib/router";
import { useStore } from "../lib/store";
import { openFeedback } from "../session/feedback";
import { useConversation } from "../session/instance";
import { useToday } from "../session/today";
import { firstName, greeting, longDate } from "./words";

/** Everything that isn't the drive: today's stories (the brief, then everything else the run found,
 * best first), the conversation, and the app's other pages. Reachable at any time, mid-drive too.
 * No cards or dividers; type size and spacing do the grouping. */
export function Menu({ me }: { me: Me | null }) {
  const conv = useConversation();
  const s = useStore(conv.state);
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
  const more = brief?.more_stories ?? [];
  const name = firstName(me?.display_name);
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
          {greeting()}
          {name ? `, ${name}` : ""}. <span className="soft">{script ? "Your stories." : brief?.status === "pending" ? "Your stories are on their way." : "No stories yet today."}</span>
        </h1>
      </section>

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
        <button className="menu-feedback" onClick={() => openFeedback("anytime")} data-testid="menu-feedback">
          <FeedbackIcon />
          <span>Feedback</span>
        </button>
      </nav>

      {script && script.stories.length > 0 && (
        <section className="story-group">
          <h2 className="group">In today's brief</h2>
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
        </section>
      )}

      {more.length > 0 && (
        <section className="story-group" data-testid="more-stories">
          <h2 className="group">More for you</h2>
          <ol className="stories more">
            {more.map((story, i) => (
              <li key={story.story_ref}>
                <span className="num">{String((script?.stories.length ?? 0) + i + 1).padStart(2, "0")}</span>
                <span>
                  {story.url ? (
                    <a href={story.url} target="_blank" rel="noopener noreferrer">
                      {story.headline}
                    </a>
                  ) : (
                    story.headline
                  )}
                  {story.summary && <span className="sum">{story.summary}</span>}
                  {story.beat && <em>{beatLabel(story.beat)}</em>}
                </span>
              </li>
            ))}
          </ol>
        </section>
      )}

    </div>
  );
}

/** "physical_ai" -> "Physical AI"; "energy" -> "Energy". */
function beatLabel(beat: string): string {
  return beat
    .split("_")
    .map((w) => (w === "ai" ? "AI" : w.charAt(0).toUpperCase() + w.slice(1)))
    .join(" ");
}
