import { useState } from "react";
import { signInDev, signInWithGoogle, signInWithMagicLink } from "../lib/auth";
import { config, supabaseConfigured } from "../lib/config";
import { CompanionFigure } from "../components/Companion";
import { ErrorLine } from "../components/Page";

export function Login() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const magic = async () => {
    setBusy(true);
    setError(null);
    try {
      await signInWithMagicLink(email.trim());
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page login">
      <CompanionFigure className="hero-daily" />
      <h1>
        The Daily. <span className="soft">Your news, read out loud on the drive. Interrupt any time to ask.</span>
      </h1>

      {supabaseConfigured ? (
        <>
          <label className="field">
            <span>Email</span>
            <input
              type="email"
              autoComplete="email"
              inputMode="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
            />
          </label>
          <button className="primary wide" disabled={!email || busy} onClick={() => void magic()}>
            {sent ? "Link sent — check your email" : "Email me a sign-in link"}
          </button>
          <button className="secondary wide" onClick={() => void signInWithGoogle().catch((e) => setError(String(e)))}>
            Continue with Google
          </button>
          <p className="small soft">Invite only. Ask Kate for an invite.</p>
        </>
      ) : (
        <p className="small soft">Supabase isn't configured (VITE_SUPABASE_URL / VITE_SUPABASE_ANON_KEY).</p>
      )}

      {config.devBypass && (
        <div className="devbox">
          <p className="small soft">Development</p>
          <button className="secondary wide" data-testid="dev-login" onClick={() => signInDev(email.trim() || "dev@example.com")}>
            Dev sign-in (bypass)
          </button>
        </div>
      )}
      {error && <ErrorLine>{error}</ErrorLine>}
    </div>
  );
}
