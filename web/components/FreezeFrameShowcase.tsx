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

function ArrowUpRight() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M7 17 17 7M7 7h10v10" />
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
      {/* Floating Capsule Navigation */}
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
              Analytics
            </a>
            <a href="#queue" className="nav-link">
              Queue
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
        {/* Hero Section */}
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
              Trace how disputed funds move before a loop closes. Compare targeted holds against
              blanket freezes using time-bounded evidence.
            </p>
            <div className="hero-ctas">
              <a href="#analytics" className="btn btn-primary">
                Explore snapshot
              </a>
              <a href="#queue" className="btn btn-secondary">
                View review queue
              </a>
            </div>
          </div>

          {/* Product Preview Window peeking above the fold */}
          <div className="container preview-anchor">
            <div className="showcase-frame">
              <div className="frame-topbar">
                <div className="frame-dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
                <span className="frame-meta">
                  {SNAPSHOT_META.caseId} · {SNAPSHOT_META.date} · {SNAPSHOT_META.asOf}
                </span>
                <span className="frame-status">
                  <span className="status-dot status-dot-accent" aria-hidden="true" />
                  Static preview
                </span>
              </div>

              <div className="frame-grid">
                <div className="frame-main">
                  <MoneyFlowPreview />
                </div>

                <aside className="frame-aside">
                  <span className="micro-label micro-label-accent">Active alert · case-01</span>
                  <h2 className="aside-title">Two-hop relay opened at 09:08 UTC</h2>
                  <p className="aside-copy">
                    Four payers funded A. A sent ₹9,000 to B, which forwarded ₹6,000 to C within
                    five minutes.
                  </p>

                  <div className="aside-divider" />

                  <div className="ledger-mini" aria-label="Visible ledger summary">
                    <div className="ledger-mini-head">
                      <span>Transfer</span>
                      <span>Route</span>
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
                    A busy merchant settlement can resemble this pattern. Review source transfers
                    before escalating.
                  </p>
                </aside>
              </div>
            </div>
          </div>
        </section>

        {/* Bento Analytics Section */}
        <section id="analytics" className="section container">
          <div className="section-head">
            <p className="micro-label micro-label-accent">Response &amp; impact</p>
            <h2 className="section-title">Every minute shifts what stays reachable.</h2>
            <p className="section-subtitle">
              Simulated B-account exposure and pause footprint on the fictional 09:08 UTC fixture.
            </p>
          </div>

          <div className="bento-top">
            {/* Wide Card: Response Delay Curve */}
            <article className="card bento-wide">
              <div className="card-head-row">
                <div>
                  <h3 className="card-title">Response-delay curve</h3>
                  <p className="card-copy">
                    Estimated disputed balance remaining inside account B by hold delay.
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
                  Worked fixture points: <strong>1m</strong> (₹7,500 pre-T06) and{" "}
                  <strong>5m</strong> (₹2,500 post-T06).
                </span>
                <span className="foot-muted">15m &amp; 30m illustrative</span>
              </div>
            </article>

            {/* Compact Card: Targeted Hold vs Blanket Freeze */}
            <article className="card card-surface bento-narrow">
              <div>
                <h3 className="card-title">Targeted hold vs. blanket freeze</h3>
                <p className="card-copy">
                  Illustrative legitimate balance paused while investigating case-01.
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

          {/* Row 2: 3 Equal Principles Cards */}
          <div className="bento-three">
            <article className="card card-surface trio-card">
              <div className="trio-visual">
                <div className="mini-timeline" aria-hidden="true">
                  <span className="tl-line" />
                  <div className="tl-point">
                    <span className="tl-dot tl-dot-solid" />
                    <small>09:00</small>
                  </div>
                  <div className="tl-point">
                    <span className="tl-dot tl-dot-solid" />
                    <small>09:03</small>
                  </div>
                  <div className="tl-point">
                    <span className="tl-dot tl-dot-accent" />
                    <small>09:08</small>
                  </div>
                  <div className="tl-point tl-point-muted">
                    <span className="tl-dot tl-dot-hollow" />
                    <small>09:10</small>
                  </div>
                </div>
              </div>
              <h3 className="card-title">Time-bounded cutoff</h3>
              <p className="card-copy">
                Only transfers observed by 09:08 UTC enter this view. Later loop activity stays
                excluded until its timestamp arrives.
              </p>
            </article>

            <article className="card card-surface trio-card">
              <div className="trio-visual">
                <div className="mini-bounds" aria-hidden="true">
                  <div className="bounds-labels">
                    <span>₹7,000</span>
                    <span className="bounds-mid">₹7,500 est.</span>
                    <span>₹9,000</span>
                  </div>
                  <div className="bounds-track">
                    <span className="bounds-band" />
                    <span className="bounds-marker" />
                  </div>
                  <span className="bounds-caption">B disputed balance interval at 09:05 UTC</span>
                </div>
              </div>
              <h3 className="card-title">Proportional bounds</h3>
              <p className="card-copy">
                Shows both the exact interval and proportional estimate rather than presenting an
                assumption as a settled recovery.
              </p>
            </article>

            <article className="card card-surface trio-card">
              <div className="trio-visual">
                <div className="mini-contrast" aria-hidden="true">
                  <div className="contrast-row">
                    <span>Rapid relay</span>
                    <span className="contrast-meta contrast-meta-accent">2 hops · 5m</span>
                  </div>
                  <div className="contrast-row">
                    <span>Retail settlement</span>
                    <span className="contrast-meta">1 hub · 60m</span>
                  </div>
                </div>
              </div>
              <h3 className="card-title">Merchant safeguard</h3>
              <p className="card-copy">
                A high sender count alone cannot establish a ring. Every alert carries a plain
                explanation and innocent alternative.
              </p>
            </article>
          </div>
        </section>

        {/* 4-Row Priority Queue Section */}
        <section id="queue" className="section container">
          <div className="section-head section-head-left">
            <p className="micro-label micro-label-accent">Review queue</p>
            <h2 className="section-title">Four cases ranked for review.</h2>
            <p className="section-subtitle">
              Static triage queue illustrating route shape, relay speed, score, and review status.
            </p>
          </div>

          <div className="queue-shell">
            <div className="queue-header" aria-hidden="true">
              <span>Case</span>
              <span>Path &amp; pattern</span>
              <span className="align-right">Forwarded</span>
              <span className="align-right">Timing</span>
              <span className="align-right">Score</span>
              <span className="align-right">Status</span>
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

        {/* Editorial Banner CTA */}
        <section className="section container">
          <div className="banner-card">
            <div className="banner-content">
              <div className="banner-copy">
                <span className="banner-eyebrow">Synthetic benchmark</span>
                <h2 className="banner-title">Built to explain every hold.</h2>
                <p className="banner-desc">
                  All figures on this page come from a fictional 09:08 UTC showcase fixture.
                  Simulated holds illustrate trade-offs — not measured recovery performance.
                </p>
              </div>
              <div className="banner-actions">
                <a href="#overview" className="banner-btn banner-btn-primary">
                  <span>Back to snapshot</span>
                  <ArrowUpRight />
                </a>
                <a href="#analytics" className="banner-btn banner-btn-secondary">
                  <span>Review delay curve</span>
                  <ArrowUpRight />
                </a>
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* Minimal Two-Tier Footer */}
      <footer className="footer container">
        <div className="footer-top">
          <div className="footer-brand-col">
            <div className="nav-brand">
              <BrandMark />
              <span>FreezeFrame</span>
            </div>
            <p className="footer-note">
              Fictional 09:08 UTC showcase · Ordered INR ledger preview
            </p>
          </div>
          <div className="footer-links">
            <a href="#overview">Overview</a>
            <a href="#analytics">Analytics</a>
            <a href="#queue">Queue</a>
          </div>
        </div>
        <div className="footer-bottom">
          <span>© 2026 FreezeFrame · Static product showcase</span>
          <span>Illustrative simulation only</span>
        </div>
      </footer>
    </div>
  );
}
