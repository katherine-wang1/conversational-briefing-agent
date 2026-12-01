import { forwardRef } from "react";

/** The drive screen's single control: a sphere of slowly turning pastel colour. Colour, spin speed
 * and size are driven from CSS by the `data-state` of an ancestor (`.drive[data-state=…]`) and by
 * `hearing` (the user's voice is detected). Purely visual; the whole screen takes the tap. */
export const Orb = forwardRef<HTMLDivElement, { hearing?: boolean; small?: boolean }>(function Orb(
  { hearing = false, small = false },
  ref,
) {
  return (
    <div ref={ref} className={`orb${hearing ? " hearing" : ""}${small ? " orb-small" : ""}`} aria-hidden="true">
      <div className="orb-glow" />
      <div className="orb-ball">
        <div className="orb-spin">
          <i />
          <i />
          <i />
        </div>
        <div className="orb-shine" />
      </div>
    </div>
  );
});
