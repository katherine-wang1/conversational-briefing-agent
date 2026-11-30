import { useCallback, useEffect, useState } from "react";
import type { Me } from "./contracts/api";
import { FeedbackSheet } from "./components/FeedbackSheet";
import { ErrorLine } from "./components/Page";
import { api } from "./lib/api";
import { auth } from "./lib/auth";
import { navigate, useRoute } from "./lib/router";
import { applyServerSettings } from "./lib/settings";
import { useStore } from "./lib/store";
import { Brief } from "./screens/Brief";
import { History } from "./screens/History";
import { Login } from "./screens/Login";
import { Memory } from "./screens/Memory";
import { Menu } from "./screens/Menu";
import { Onboarding } from "./screens/Onboarding";
import { Questions } from "./screens/Questions";
import { SettingsScreen } from "./screens/Settings";
import { Today } from "./screens/Today";
import { closeFeedback, feedbackSheet } from "./session/feedback";
import { reloadToday } from "./session/today";

/** No tab bar: the drive screen is home, and everything else hangs off the menu. */
export function App() {
  const a = useStore(auth);
  const route = useRoute();
  const [me, setMe] = useState<Me | null>(null);
  const [meError, setMeError] = useState<string | null>(null);
  const feedback = useStore(feedbackSheet);

  const refreshMe = useCallback(async () => {
    try {
      const m = await api.me();
      setMe(m);
      setMeError(null);
      applyServerSettings({
        stt_mode: m.settings.stt_mode,
        auto_resume: m.settings.auto_resume,
        headphones_mode: m.settings.headphones_mode,
        voice: m.settings.voice,
        brief_time: m.settings.brief_time,
        playback_rate: m.settings.playback_rate,
        show_debug: m.settings.show_debug,
      });
      if (!m.onboarded) navigate("onboarding");
    } catch (err) {
      setMeError(String(err));
    }
  }, []);

  useEffect(() => {
    if (a.status === "signed_in") void refreshMe();
  }, [a.status, refreshMe]);

  if (a.status === "loading") return <div className="center soft">Loading…</div>;
  if (a.status === "signed_out") return <Login />;

  return (
    <div className="app" data-route={route}>
      {meError && !me && route !== "today" && <ErrorLine>Can't reach the server: {meError}</ErrorLine>}
      {route === "onboarding" && (
        <Onboarding
          onDone={() =>
            void refreshMe().then(() => {
              reloadToday();
              navigate("today");
            })
          }
        />
      )}
      {route === "today" && <Today />}
      {route === "menu" && <Menu me={me} />}
      {route === "brief" && <Brief />}
      {route === "history" && <History />}
      {route === "memory" && <Memory />}
      {route === "questions" && <Questions />}
      {route === "settings" && <SettingsScreen me={me} />}
      {feedback && <FeedbackSheet key={JSON.stringify(feedback)} ctx={feedback} onClose={closeFeedback} />}
    </div>
  );
}
