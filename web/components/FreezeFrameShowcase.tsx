"use client";

import { useEffect, useState } from "react";
import { DelayCurve } from "./DelayCurve";
import { MoneyFlowPreview } from "./MoneyFlowPreview";
import {
  HOLD_COMPARISON,
  LEDGER_SUMMARY,
  PRIORITY_QUEUE,
  SNAPSHOT_META,
} from "../lib/showcase";

function BrandMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
      <rect x="2" y="2" width="10" height="10" rx="2" stroke="currentColor" strokeWidth="1.5" />
      <rect x="6" y="6" width="10" height="10" rx="2" stroke="var(--accent)" strokeWidth="1.5" />
    </svg>
  );
}

function SunIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
    </svg>
  );
}

export function FreezeFrameShowcase() {
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const current = document.documentElement.dataset.theme;
    if (current === "dark" || current === "light") {
      setTheme(current);
    }
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const toggleTheme = () => {
    const next = theme === "light" ? "dark" : "light";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      window.localStorage.setItem("ff-theme", next);
    } catch {
      // Ignore storage errors in private browsing
    }
  };

  return (
    <div className="page-shell">
      <header className={`nav-wrap ${scrolled ? "nav-scrolled" : ""}`}>
        <nav className="nav-pill" aria-label="Primary navigation">
          <a href="#overview" className="nav-brand">
            <BrandMark />
            <span>FreezeFrame</span>
          </a>

          <div className="nav-links">
            <a href="#overview" className="nav-link nav-link-active">
              Overview
            </a>
            <a href="#analytics" className="nav-link">
              Impact
            </a>
            <a href="#queue" className="nav-link">
              Cases
            </a>
            <a href="/patterns" className="nav-link">
              Patterns
            </a>
          </div>

          <div className="nav-actions">
            <button
              type="button"
              onClick={toggleTheme}
              className="theme-btn"
              aria-label={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
              title={theme === "light" ? "Dark mode" : "Light mode"}
            >
              {theme === "light" ? <MoonIcon /> : <SunIcon />}
            </button>
            <a href="/explorer" className="nav-cta">
              Live explorer
            </a>
          </div>
        </nav>
      </header>

      <main>
        <section id="overview" className="hero-section">
          <div className="hero-inner">
            <p className="hero-eyebrow">
              {SNAPSHOT_META.source} · {SNAPSHOT_META.asOf}
            </p>
            <h1 className="hero-title">
              <span>Spot the chain.</span>
              <span className="hero-title-accent">Hold only the trail.</span>
            </h1>
            <p className="hero-subtitle">
              Track where stolen money jumps next — and pause only what’s flagged, not innocent
              accounts.
            </p>
            <div className="hero-ctas">
              <a href="/explorer" className="btn btn-primary">
                Try live demo
              </a>
              <a href="#analytics" className="btn btn-secondary">
                See why speed matters
              </a>
            </div>
          </div>

          <div className="container preview-anchor">
            <div className="showcase-frame">
              <div className="frame-topbar">
                <div className="frame-dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
                <span className="frame-meta">
                  {SNAPSHOT_META.caseId} · {SNAPSHOT_META.asOf}
                </span>
                <span className="frame-status">
                  <span className="status-dot status-dot-accent" aria-hidden="true" />
                  Demo data
                </span>
              </div>

              <div className="frame-grid">
                <div className="frame-main">
                  <MoneyFlowPreview />
                </div>

                <aside className="frame-aside">
                  <span className="micro-label micro-label-accent">Flagged · case-01</span>
                  <h2 className="aside-title">Fast pass-through at 09:08 UTC</h2>
                  <p className="aside-copy">
                    4 senders paid A. A sent ₹9,000 to B, and B sent ₹6,000 to C within 5 minutes.
                  </p>

                  <div className="aside-divider" />

                  <div className="ledger-mini" aria-label="Visible transfers">
                    <div className="ledger-mini-head">
                      <span>ID</span>
                      <span>Path</span>
                      <span className="align-right">Amount</span>
                    </div>
                    {LEDGER_SUMMARY.map((row) => (
                      <div
                        key={row.id}
                        className={`ledger-mini-row ${row.active ? "ledger-mini-row-active" : ""}`}
                      >
                        <span className="ledger-id">{row.id}</span>
                        <span className="ledger-route">
                          {row.route}
                          <small>{row.time}</small>
                        </span>
                        <span className="ledger-amt align-right">{row.amount}</span>
                      </div>
                    ))}
                  </div>

                  <p className="aside-caution">
                    A busy shop can look like this too. Always check before freezing.
                  </p>
                </aside>
              </div>
            </div>
          </div>
        </section>

        <section id="analytics" className="section container">
          <div className="section-head">
            <p className="micro-label micro-label-accent">Why speed matters</p>
            <h2 className="section-title">Every minute, money moves further.</h2>
          </div>

          <div className="bento-top">
            <article className="card bento-wide">
              <div className="card-head-row">
                <div>
                  <h3 className="card-title">Money still in account B</h3>
                  <p className="card-copy">
                    How fast you act decides how much can still be held.
                  </p>
                </div>
                <div className="card-stat">
                  <span className="micro-label">1m → 30m</span>
                  <strong className="card-stat-num">₹7,500 → ₹0</strong>
                </div>
              </div>

              <DelayCurve />

              <div className="card-foot">
                <span>
                  <strong>1m:</strong> ₹7,500 &nbsp;·&nbsp; <strong>5m:</strong> ₹2,500
                </span>
                <span className="foot-muted">15m &amp; 30m estimated</span>
              </div>
            </article>

            <article className="card card-surface bento-narrow">
              <div>
                <h3 className="card-title">Targeted hold vs. full freeze</h3>
                <p className="card-copy">
                  Innocent money paused during review.
                </p>
              </div>

              <div className="compare-bars">
                <div className="compare-item">
                  <div className="compare-meta">
                    <span className="compare-name">{HOLD_COMPARISON.targeted.label}</span>
                    <strong className="compare-val compare-val-accent">
                      {HOLD_COMPARISON.targeted.amount}
                    </strong>
                  </div>
                  <div className="bar-track" aria-hidden="true">
                    <div
                      className="bar-fill bar-fill-accent"
                      style={{ width: `${HOLD_COMPARISON.targeted.percent}%` }}
                    />
                  </div>
                  <span className="compare-scope">{HOLD_COMPARISON.targeted.scope}</span>
                </div>

                <div className="compare-item">
                  <div className="compare-meta">
                    <span className="compare-name">{HOLD_COMPARISON.blanket.label}</span>
                    <strong className="compare-val">{HOLD_COMPARISON.blanket.amount}</strong>
                  </div>
                  <div className="bar-track" aria-hidden="true">
                    <div
                      className="bar-fill bar-fill-muted"
                      style={{ width: `${HOLD_COMPARISON.blanket.percent}%` }}
                    />
                  </div>
                  <span className="compare-scope">{HOLD_COMPARISON.blanket.scope}</span>
                </div>
              </div>

              <div className="card-foot">
                <span className="foot-accent">{HOLD_COMPARISON.reductionNote}</span>
              </div>
            </article>
          </div>
        </section>

        <section id="queue" className="section container">
          <div className="section-head section-head-left">
            <p className="micro-label micro-label-accent">Example queue</p>
            <h2 className="section-title">Four cases, ranked by risk.</h2>
          </div>

          <div className="queue-shell">
            <div className="queue-header" aria-hidden="true">
              <span>Case</span>
              <span>Flow</span>
              <span className="align-right">Amount</span>
              <span className="align-right">Gap</span>
              <span className="align-right">Score</span>
              <span className="align-right">Action</span>
            </div>

            {PRIORITY_QUEUE.map((item) => (
              <div key={item.id} className="queue-row">
                <div className="queue-id">{item.id}</div>
                <div className="queue-main">
                  <div className="queue-title-line">
                    <span className="queue-path">{item.path}</span>
                    <span className="queue-pattern">{item.pattern}</span>
                  </div>
                  <div className="queue-desc">{item.rationale}</div>
                </div>
                <div className="queue-num align-right">{item.amountLabel}</div>
                <div className="queue-muted align-right">{item.gap}</div>
                <div className="queue-score align-right">{item.score}</div>
                <div className="queue-status align-right">
                  <span className={`status-dot status-dot-${item.tone}`} aria-hidden="true" />
                  <span>{item.status}</span>
                </div>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="footer container">
        <div className="footer-top">
          <div className="footer-brand-col">
            <div className="nav-brand">
              <BrandMark />
              <span>FreezeFrame</span>
            </div>
            <p className="footer-note">
              Demo data only — no real accounts, holds, or recoveries.
            </p>
          </div>
          <div className="footer-links">
            <a href="#overview">Overview</a>
            <a href="#analytics">Impact</a>
            <a href="#queue">Cases</a>
            <a href="/patterns">Patterns</a>
            <a href="/explorer">Open explorer</a>
          </div>
        </div>
        <div className="footer-bottom">
          <span>FreezeFrame</span>
          <span>All times UTC</span>
        </div>
      </footer>
    </div>
  );
}
