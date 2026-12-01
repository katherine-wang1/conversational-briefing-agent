import { useEffect, useRef, type RefObject } from "react";
import type { DriveState } from "../screens/talkView";

/** "The Daily": a small front page with a face that rides along on the drive screen. It parks
 * beside the orb, wanders while the brief plays, hops over to look at the orb while you talk,
 * wobbles while thinking and bounces while answering. Pointer-transparent; purely decorative.
 * Built from CSS (sized in em, so the same markup renders at any size via `font-size`). */
export function CompanionFigure({ className = "" }: { className?: string }) {
  return (
    <div className={`daily ${className}`} aria-hidden="true">
      <div className="daily-shadow" />
      <div className="daily-body">
        <div className="daily-page">
          <div className="daily-band">
            <span className="daily-name">The Daily</span>
          </div>
          <div className="daily-rule" />
          <div className="daily-mid">
            <i className="daily-eye l" />
            <i className="daily-eye r" />
            <i className="daily-mouth" />
          </div>
          <div className="daily-cols">
            <i />
            <i />
            <i />
          </div>
        </div>
        <div className="daily-dots">
          <b />
          <b />
          <b />
        </div>
      </div>
    </div>
  );
}

const SIZE = 44;
const SPEED: Record<DriveState, number> = { ready: 0, playing: 0.45, listening: 1.3, thinking: 0, speaking: 0.8 };

export function Companion({
  state,
  stage,
  anchor,
}: {
  state: DriveState;
  /** The full-screen container the companion moves within. */
  stage: RefObject<HTMLElement>;
  /** The orb: the companion parks beside it and avoids flying through it. */
  anchor: RefObject<HTMLElement>;
}) {
  const el = useRef<HTMLDivElement>(null);
  const stateRef = useRef(state);
  const retarget = useRef<() => void>(() => {});

  useEffect(() => {
    stateRef.current = state;
    retarget.current();
  }, [state]);

  useEffect(() => {
    const root = el.current;
    const box = stage.current;
    if (!root || !box) return;
    const fig = root.querySelector<HTMLElement>(".daily")!;
    const body = root.querySelector<HTMLElement>(".daily-body")!;
    const shadow = root.querySelector<HTMLElement>(".daily-shadow")!;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

    const W = () => box.clientWidth;
    const H = () => box.clientHeight;
    const orb = () => {
      const s = box.getBoundingClientRect();
      const b = anchor.current?.getBoundingClientRect();
      if (!b) return { x: W() / 2 - 90, y: H() / 2 - 90, w: 180, h: 180 };
      return { x: b.left - s.left, y: b.top - s.top, w: b.width, h: b.height };
    };
    const park = () => {
      const b = orb();
      return { x: b.x + b.w - SIZE * 0.6, y: b.y - SIZE + 6 };
    };
    const listenSpot = () => {
      const b = orb();
      return { x: b.x + b.w / 2 - SIZE / 2, y: b.y - SIZE - 22 };
    };
    const wander = () => {
      const b = orb();
      for (let i = 0; i < 16; i++) {
        const p = {
          x: (0.1 + Math.random() * 0.8) * W() - SIZE / 2,
          y: (0.24 + Math.random() * 0.62) * H() - SIZE / 2,
        };
        const hit = p.x + SIZE > b.x - 14 && p.x < b.x + b.w + 14 && p.y + SIZE > b.y - 14 && p.y < b.y + b.h + 14;
        if (!hit) return p;
      }
      return park();
    };

    let pos = park();
    let target = { ...pos };
    let vel = { x: 0, y: 0 };
    let hop = 0;
    let last = performance.now();
    retarget.current = () => {
      const s = stateRef.current;
      target = s === "ready" ? park() : s === "listening" ? listenSpot() : s === "thinking" ? { ...pos } : wander();
      last = performance.now();
    };
    retarget.current();

    let blinkTimer: ReturnType<typeof setTimeout>;
    const blink = () => {
      fig.classList.add("blink");
      setTimeout(() => fig.classList.remove("blink"), 120);
      blinkTimer = setTimeout(blink, 2200 + Math.random() * 2800);
    };
    blinkTimer = setTimeout(blink, 1500);
    const onResize = () => retarget.current();
    window.addEventListener("resize", onResize);

    const t0 = performance.now();
    let raf = 0;
    const frame = (now: number) => {
      const s = stateRef.current;
      const t = (now - t0) / 1000;
      const sp = reduced ? 0 : SPEED[s];
      const dx = target.x - pos.x;
      const dy = target.y - pos.y;
      if ((s === "playing" || s === "speaking") && (Math.hypot(dx, dy) < 5 || now - last > 5600)) {
        target = wander();
        last = now;
      }
      if (s === "ready" && Math.hypot(dx, dy) < 1) target = park(); // follow layout changes
      if (reduced) {
        pos = { ...target };
        vel = { x: 0, y: 0 };
      } else {
        const k = 0.0016 + sp * 0.0026 + (s === "ready" ? 0.004 : 0);
        vel = { x: vel.x * 0.9 + dx * k, y: vel.y * 0.9 + dy * k };
        pos = { x: pos.x + vel.x, y: pos.y + vel.y };
      }
      const moving = Math.hypot(vel.x, vel.y) > 0.35;
      let bob = Math.sin(t * 2.1) * 0.05;
      let sx = 1;
      let sy = 1;
      let rot = Math.max(-12, Math.min(12, vel.x * 4));
      if (!reduced && moving) {
        hop += 0.17;
        const h = Math.abs(Math.sin(hop));
        bob = -h * 0.25;
        if (h < 0.14) {
          sx = 1.13;
          sy = 0.87;
        } else {
          sx = 0.96;
          sy = 1.05;
        }
      }
      if (!reduced && s === "thinking") {
        bob = Math.sin(t * 5) * 0.04;
        rot = Math.sin(t * 2.6) * 9;
      }
      if (!reduced && s === "speaking" && !moving) {
        const b = Math.abs(Math.sin(t * 6.5));
        bob = -b * 0.09;
        sy = 1 + b * 0.05;
        sx = 1 - b * 0.04;
      }
      if (s === "listening") rot = 0;
      root.style.transform = `translate3d(${pos.x.toFixed(1)}px, ${pos.y.toFixed(1)}px, 0)`;
      body.style.transform = `translateY(${bob.toFixed(3)}em) rotate(${rot.toFixed(2)}deg) scale(${sx}, ${sy})`;
      shadow.style.transform = `scale(${(1 + bob * 1.2).toFixed(3)})`;
      shadow.style.opacity = String(Math.max(0.3, 1 + bob * 1.6));
      const lx = s === "listening" ? 0 : Math.max(-1.4, Math.min(1.4, vel.x));
      const ly = s === "listening" ? 1.4 : Math.max(-1.2, Math.min(1.2, vel.y));
      fig.style.setProperty("--lx", lx.toFixed(2));
      fig.style.setProperty("--ly", ly.toFixed(2));
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      clearTimeout(blinkTimer);
      window.removeEventListener("resize", onResize);
    };
  }, [stage, anchor]);

  return (
    <div ref={el} className={`companion st-${state}`} data-testid="companion">
      <CompanionFigure className={state === "speaking" ? "talk" : state === "thinking" ? "think" : ""} />
    </div>
  );
}
