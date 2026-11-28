import type { ReactNode } from "react";
import { navigate, type Route } from "../lib/router";

/** A secondary page: a back arrow, a large title, and content. */
export function Page({
  title,
  intro,
  back = "menu",
  className = "",
  children,
}: {
  title: string;
  intro?: ReactNode;
  back?: Route | null;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={`page ${className}`}>
      {back && (
        <header className="page-top">
          <button className="icon-btn back" onClick={() => navigate(back)} aria-label="Back">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M15 5l-7 7 7 7" />
            </svg>
          </button>
        </header>
      )}
      <h1>{title}</h1>
      {intro && <p className="intro">{intro}</p>}
      {children}
    </div>
  );
}

/** Quiet inline error line. */
export function ErrorLine({ children }: { children: ReactNode }) {
  return (
    <p className="error-line" role="alert">
      {children}
    </p>
  );
}
