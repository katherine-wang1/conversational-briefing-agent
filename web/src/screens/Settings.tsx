import type { Me } from "../contracts/api";
import { browserSttSupported } from "../audio/browserStt";
import { mediaSessionSupported } from "../audio/mediaSession";
import { PLAYBACK_RATES } from "../audio/output";
import { auth, signOut } from "../lib/auth";
import { settings, type ClientSettings } from "../lib/settings";
import { useStore } from "../lib/store";
import { updateSetting } from "../lib/updateSetting";
import { Page } from "../components/Page";

const VOICES = ["default", "alloy", "verse", "sage"];

export function SettingsScreen({ me }: { me: Me | null }) {
  const s = useStore(settings);
  const a = useStore(auth);

  const set = updateSetting;

  return (
    <Page title="Settings" className="settings">
      <h2 className="group">Your brief</h2>

      <label className="field">
        <span>Brief time</span>
        <input type="time" value={s.brief_time} onChange={(e) => set("brief_time", e.target.value)} />
      </label>

      <label className="field">
        <span>Voice</span>
        <select value={s.voice} onChange={(e) => set("voice", e.target.value)}>
          {VOICES.map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </label>

      <fieldset className="field">
        <legend>Voice speed</legend>
        <div className="seg" role="radiogroup" aria-label="Voice speed" data-testid="speed-setting">
          {PLAYBACK_RATES.map((r) => (
            <button
              key={r}
              role="radio"
              aria-checked={s.playback_rate === r}
              className={s.playback_rate === r ? "on" : ""}
              onClick={() => set("playback_rate", r)}
            >
              {r.toFixed(1)}×
            </button>
          ))}
        </div>
        <span className="small soft">For the brief and spoken answers. The pitch stays natural.</span>
      </fieldset>

      <h2 className="group">Talking</h2>
      <fieldset className="field">
        <legend>Speech recognition</legend>
        <div className="seg">
          <button className={s.stt_mode === "browser" ? "on" : ""} onClick={() => set("stt_mode", "browser")}>
            Browser
          </button>
          <button className={s.stt_mode === "server" ? "on" : ""} onClick={() => set("stt_mode", "server")}>
            Server
          </button>
        </div>
        {!browserSttSupported() && (
          <span className="small soft">This browser has no Web Speech API; server STT is used.</span>
        )}
      </fieldset>

      <label className="check switch-row">
        <input type="checkbox" role="switch" checked={s.auto_resume} onChange={(e) => set("auto_resume", e.target.checked)} />
        <span>
          Back to the brief after an answer
          <span className="small soft block">Picks up where you interrupted, without asking.</span>
        </span>
      </label>

      <label className="check switch-row">
        <input type="checkbox" role="switch" checked={s.headphones_mode} onChange={(e) => set("headphones_mode", e.target.checked)} />
        <span>
          Headphones mode
          <span className="small soft block">Experimental. Keeps the mic open so you can interrupt by talking. Use with headphones only.</span>
        </span>
      </label>

      <h2 className="group">Under the hood</h2>
      <label className="check switch-row">
        <input
          type="checkbox"
          role="switch"
          checked={s.show_debug}
          onChange={(e) => set("show_debug", e.target.checked)}
          data-testid="show-debug"
        />
        <span>
          Show what's happening
          <span className="small soft block">
            A live log next to the player: what I heard, each model call (time, tokens, cost), searches, and audio
            timing.
          </span>
        </span>
      </label>

      <details className="field">
        <summary>Advanced (voice detection)</summary>
        <label className="field">
          <span>Voice detector</span>
          <select
            value={s.vad_engine}
            onChange={(e) => set("vad_engine", e.target.value as ClientSettings["vad_engine"])}
          >
            <option value="silero">Silero (default)</option>
            <option value="energy">Simple energy</option>
          </select>
        </label>
        <label className="field">
          <span>End of speech after silence: {s.silence_ms} ms</span>
          <input
            type="range"
            min={300}
            max={3000}
            step={50}
            value={s.silence_ms}
            onChange={(e) => set("silence_ms", Number(e.target.value))}
          />
        </label>
        <label className="field">
          <span>Barge-in onset: {s.barge_in_onset_ms} ms</span>
          <input
            type="range"
            min={100}
            max={800}
            step={10}
            value={s.barge_in_onset_ms}
            onChange={(e) => set("barge_in_onset_ms", Number(e.target.value))}
          />
        </label>
        <label className="field">
          <span>Interrupt on</span>
          <select value={s.tap_event} onChange={(e) => set("tap_event", e.target.value as ClientSettings["tap_event"])}>
            <option value="pointerdown">Touch down (fastest)</option>
            <option value="click">Tap release</option>
          </select>
        </label>
        <p className="small soft">
          Media Session (AirPods controls): {mediaSessionSupported() ? "available" : "not available"} · Secure context:{" "}
          {String(window.isSecureContext)}
        </p>
      </details>

      <div className="field signout">
        <span className="small soft">
          Signed in as {me?.email ?? a.email} {a.via === "dev" && "(dev bypass)"}
        </span>
        <button className="text-btn danger" onClick={() => void signOut()}>
          Sign out
        </button>
      </div>
    </Page>
  );
}
