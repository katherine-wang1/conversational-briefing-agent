import { settings } from "../lib/settings";
import { useStore } from "../lib/store";
import { useConversation } from "../session/instance";
import { stopControl } from "../session/stop";

/** The stop / pause / resume pill. On the drive screen it sits at the bottom (`placement="drive"`);
 * on every other page and over sheets it floats (`"float"`, pause/stop only: resuming belongs on
 * the drive screen and the brief page). Stopping needs no gesture; resuming is a tap (iOS audio). */
export function StopControl({ placement }: { placement: "drive" | "float" }) {
  const conv = useConversation();
  const s = useStore(conv.state);
  const st = useStore(settings);
  const ctl = stopControl(s, st.auto_resume);
  if (!ctl || (placement === "float" && ctl.action === "resume")) return null;
  return (
    <button
      type="button"
      className={`stop-ctl stop-${placement} ${ctl.action}`}
      data-chrome
      data-testid={placement === "drive" ? "stop-control" : "stop-float"}
      data-action={ctl.action}
      aria-label={ctl.aria}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        if (ctl.action === "resume") conv.resume();
        else conv.stop();
      }}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        {ctl.action === "resume" ? (
          <path d="M8 5.5v13l10.5-6.5z" />
        ) : ctl.action === "pause" ? (
          <path d="M8 5.5h2.6v13H8zM13.4 5.5H16v13h-2.6z" />
        ) : (
          <rect x="6.5" y="6.5" width="11" height="11" rx="2" />
        )}
      </svg>
      <span>{ctl.label}</span>
    </button>
  );
}
