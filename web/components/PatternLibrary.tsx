"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Compass,
  Moon,
  RotateCcw,
  ScanLine,
  Search,
  ShieldCheck,
  Sun,
  X,
} from "lucide-react";
import {
  NETWORK_PATTERNS,
  PATTERN_CATEGORIES,
  UNCLASSIFIED_PATTERN_CUES,
  type NetworkPattern,
  type PatternCategory,
} from "../lib/patterns";
import { AsyncStateView } from "./extended/AsyncStateView";
import { PatternGraph } from "./PatternGraph";

function detectionBadgeClass(support: NetworkPattern["detectionSupport"]): string {
  if (support === "live-rule") return "ffx-badge";
  if (support === "graph-engine") return "ffx-badge ffx-badge-neutral";
  return "ffx-badge ffx-badge-warning";
}

function matchesQuery(pattern: NetworkPattern, rawQuery: string): boolean {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return true;
  const searchable = [
    pattern.name,
    pattern.category,
    pattern.shortDescription,
    pattern.description,
    pattern.howItWorks,
    pattern.flowSummary,
    pattern.detectionLabel,
    ...pattern.indicators,
    ...pattern.legitimateExplanations,
    ...pattern.investigationConsiderations,
  ]
    .join(" ")
    .toLowerCase();
  return searchable.includes(q);
}

export function PatternLibrary() {
  const [dark, setDark] = useState(false);
  const [search, setSearch] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<PatternCategory | "all">("all");
  const [activePatternId, setActivePatternId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string>("");
  const detailHeadingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    setDark(document.documentElement.dataset.theme === "dark");

    function syncFromUrl() {
      const requested = new URLSearchParams(window.location.search).get("pattern");
      if (requested && NETWORK_PATTERNS.some((p) => p.id === requested)) {
        setActivePatternId(requested);
      } else {
        setActivePatternId(null);
      }
    }

    syncFromUrl();
    window.addEventListener("popstate", syncFromUrl);
    return () => window.removeEventListener("popstate", syncFromUrl);
  }, []);

  const activePattern = useMemo(
    () => NETWORK_PATTERNS.find((p) => p.id === activePatternId) ?? null,
    [activePatternId],
  );

  useEffect(() => {
    if (activePattern) {
      setSelectedEdgeId(activePattern.edges[activePattern.edges.length - 1]?.id ?? "");
      detailHeadingRef.current?.focus();
    } else {
      setSelectedEdgeId("");
    }
  }, [activePattern]);

  const filteredPatterns = useMemo(() => {
    return NETWORK_PATTERNS.filter((pattern) => {
      const categoryOk = selectedCategory === "all" || pattern.category === selectedCategory;
      return categoryOk && matchesQuery(pattern, search);
    });
  }, [search, selectedCategory]);

  const hasActiveFilters = search.trim().length > 0 || selectedCategory !== "all";

  function clearFilters() {
    setSearch("");
    setSelectedCategory("all");
  }

  function switchTheme() {
    const nextDark = !dark;
    const themeName = nextDark ? "dark" : "light";
    document.documentElement.dataset.theme = themeName;
    setDark(nextDark);
    try {
      localStorage.setItem("ff-theme", themeName);
    } catch {
      /* optional preference */
    }
  }

  function openPattern(patternId: string) {
    setActivePatternId(patternId);
    const nextUrl = `/patterns?pattern=${encodeURIComponent(patternId)}`;
    window.history.pushState(null, "", nextUrl);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function backToLibrary() {
    setActivePatternId(null);
    window.history.pushState(null, "", "/patterns");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  const selectedEdge =
    activePattern?.edges.find((edge) => edge.id === selectedEdgeId) ?? null;

  return (
    <div className="ffp">
      <header className="ffp-top">
        <div className="ffp-wrap ffp-header">
          <Link className="ffp-brand" href="/">
            <span className="ffp-brand-mark" aria-hidden="true" />
            FreezeFrame
          </Link>

          <nav className="ffp-nav" aria-label="Primary navigation">
            <Link href="/" className="ffp-nav-link">
              <Compass size={16} aria-hidden="true" />
              Overview
            </Link>
            <Link href="/explorer" className="ffp-nav-link">
              <ScanLine size={16} aria-hidden="true" />
              Live explorer
            </Link>
            <Link href="/patterns" className="ffp-nav-link" aria-current="page">
              <BookOpen size={16} aria-hidden="true" />
              Patterns
            </Link>
          </nav>

          <div className="ffp-header-actions">
            <button
              type="button"
              className="ffp-icon-btn"
              onClick={switchTheme}
              aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
              title={dark ? "Light mode" : "Dark mode"}
            >
              {dark ? <Sun size={17} aria-hidden="true" /> : <Moon size={17} aria-hidden="true" />}
            </button>
          </div>
        </div>
      </header>

      <main className="ffp-wrap ffp-main">
        {activePattern ? (
          <article className="ffp-detail" aria-label={`${activePattern.name} pattern details`}>
            <div className="ffp-detail-nav">
              <button type="button" className="ffp-btn" onClick={backToLibrary}>
                <ArrowLeft size={16} aria-hidden="true" />
                Back to Patterns
              </button>
              <Link href="/explorer" className="ffp-btn ffp-btn-ghost">
                Open live explorer
                <ArrowRight size={15} aria-hidden="true" />
              </Link>
            </div>

            <header className="ffp-detail-head">
              <div className="ffp-badges">
                <span className={detectionBadgeClass(activePattern.detectionSupport)}>
                  {activePattern.detectionLabel}
                </span>
                <span className="ffx-badge ffx-badge-neutral">{activePattern.category}</span>
              </div>
              <h1 ref={detailHeadingRef} tabIndex={-1} className="ffp-title">
                {activePattern.name}
              </h1>
              <p className="ffp-subtitle">{activePattern.description}</p>
            </header>

            <section className="ffp-detail-grid" aria-label="Pattern diagram and transaction flow">
              <div className="ffp-panel ffp-graph-panel">
                <div className="ffp-panel-head">
                  <h2>How money moves</h2>
                  <span>
                    {activePattern.nodes.length} accounts · {activePattern.edges.length} transfers
                  </span>
                </div>
                <PatternGraph
                  pattern={activePattern}
                  dark={dark}
                  selectedEdgeId={selectedEdgeId}
                  onSelectEdge={setSelectedEdgeId}
                />
                {selectedEdge && (
                  <output className="ffp-edge-output" aria-live="polite">
                    <strong>{selectedEdge.id}</strong> · {selectedEdge.source} →{" "}
                    {selectedEdge.target} · {selectedEdge.amountLabel} · {selectedEdge.timeLabel} —{" "}
                    {selectedEdge.description}
                  </output>
                )}
              </div>

              <div className="ffp-panel ffp-flow-panel">
                <div className="ffp-panel-head">
                  <h2>Steps</h2>
                  <span>Tap a transfer</span>
                </div>
                <p className="ffp-flow-summary">{activePattern.flowSummary}</p>
                <ol className="ffp-flow-list" aria-label="Ordered example transfers">
                  {activePattern.edges.map((edge, idx) => (
                    <li key={edge.id}>
                      <button
                        type="button"
                        className="ffp-flow-row"
                        aria-pressed={selectedEdgeId === edge.id}
                        onClick={() => setSelectedEdgeId(edge.id)}
                      >
                        <span className="ffp-step-index">{idx + 1}</span>
                        <span className="ffp-flow-main">
                          <strong>
                            {edge.id} · {edge.source} → {edge.target}
                          </strong>
                          <small>{edge.description}</small>
                        </span>
                        <span className="ffp-flow-meta">
                          <strong>{edge.amountLabel}</strong>
                          <small>{edge.timeLabel}</small>
                        </span>
                      </button>
                    </li>
                  ))}
                </ol>
              </div>
            </section>

            <section className="ffp-panel ffp-explain-panel">
              <h2>What it is</h2>
              <p>{activePattern.howItWorks}</p>
            </section>

            <section className="ffp-info-grid">
              <div className="ffp-panel ffp-info-card">
                <h2 className="ffp-info-title">
                  <AlertTriangle size={18} className="ffp-icon-warn" aria-hidden="true" />
                  Red flags
                </h2>
                <ul className="ffp-list">
                  {activePattern.indicators.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>

              <div className="ffp-panel ffp-info-card">
                <h2 className="ffp-info-title">
                  <ShieldCheck size={18} className="ffp-icon-accent" aria-hidden="true" />
                  Normal lookalikes
                </h2>
                <ul className="ffp-list">
                  {activePattern.legitimateExplanations.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            </section>

            <details className="ff-advanced">
              <summary>Extra notes for reviewers</summary>
              <div className="ff-advanced-body" style={{ fontSize: 13.5, color: "var(--ink-secondary)", lineHeight: 1.6 }}>
                <p style={{ margin: 0 }}>
                  <strong style={{ color: "var(--ink)" }}>How FreezeFrame handles this:</strong>{" "}
                  {activePattern.detectionNote}
                </p>
                <ul className="ffp-list" style={{ margin: 0 }}>
                  {activePattern.investigationConsiderations.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            </details>
          </article>
        ) : (
          <>
            <section className="ffp-hero">
              <div className="ffp-badges">
                <span className="ffx-badge ffx-badge-warning">Demo examples</span>
                <span className="ffx-badge ffx-badge-neutral">
                  {NETWORK_PATTERNS.length} patterns
                </span>
              </div>
              <h1 className="ffp-title">Pattern Library</h1>
              <p className="ffp-subtitle">
                Six money-flow shapes explained simply — what looks risky and what can be normal.
              </p>
            </section>

            <section className="ffp-controls" aria-label="Search and filter patterns">
              <div className="ffp-search-row">
                <label className="ffp-search-box">
                  <Search size={17} aria-hidden="true" className="ffp-search-icon" />
                  <input
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="Search patterns…"
                    aria-label="Search network patterns"
                  />
                  {search && (
                    <button
                      type="button"
                      className="ffp-search-clear"
                      aria-label="Clear search query"
                      onClick={() => setSearch("")}
                    >
                      <X size={15} aria-hidden="true" />
                    </button>
                  )}
                </label>

                {hasActiveFilters && (
                  <button type="button" className="ffp-btn" onClick={clearFilters}>
                    <RotateCcw size={15} aria-hidden="true" />
                    Clear filters
                  </button>
                )}
              </div>

              <div className="ffp-filter-bar" role="group" aria-label="Filter by category">
                <button
                  type="button"
                  className="ffp-chip"
                  aria-pressed={selectedCategory === "all"}
                  onClick={() => setSelectedCategory("all")}
                >
                  All
                </button>
                {PATTERN_CATEGORIES.map((category) => (
                  <button
                    key={category}
                    type="button"
                    className="ffp-chip"
                    aria-pressed={selectedCategory === category}
                    onClick={() => setSelectedCategory(category)}
                  >
                    {category}
                  </button>
                ))}
              </div>

              <p className="ffp-result-count" aria-live="polite">
                {filteredPatterns.length} of {NETWORK_PATTERNS.length} patterns
                {selectedCategory !== "all" ? ` · ${selectedCategory}` : ""}
                {search.trim() ? ` matching “${search.trim()}”` : ""}
              </p>
            </section>

            <section aria-label="Known network patterns">
              {filteredPatterns.length === 0 ? (
                <div className="ffp-empty">
                  <AsyncStateView
                    state="empty"
                    title="No matching patterns"
                    message="Try clearing filters or searching for fan-in, layering, or loop."
                  />
                  <button type="button" className="ffp-btn ffp-btn-primary" onClick={clearFilters}>
                    <RotateCcw size={15} aria-hidden="true" />
                    Clear filters
                  </button>
                </div>
              ) : (
                <div className="ffp-card-grid">
                  {filteredPatterns.map((pattern) => (
                    <article key={pattern.id} className="ffp-card">
                      <PatternGraph pattern={pattern} dark={dark} compact />
                      <div className="ffp-card-body">
                        <div className="ffp-badges">
                          <span className={detectionBadgeClass(pattern.detectionSupport)}>
                            {pattern.detectionLabel}
                          </span>
                          <span className="ffx-badge ffx-badge-neutral">{pattern.category}</span>
                        </div>
                        <h2 className="ffp-card-title">{pattern.name}</h2>
                        <p className="ffp-card-desc">{pattern.shortDescription}</p>
                        <div className="ffp-card-foot">
                          <span className="ffp-card-meta">
                            {pattern.nodes.length} accounts · {pattern.edges.length} transfers
                          </span>
                          <button
                            type="button"
                            className="ffp-explore-btn"
                            onClick={() => openPattern(pattern.id)}
                          >
                            See how
                            <ArrowRight size={15} aria-hidden="true" />
                          </button>
                        </div>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>

            <section
              className="ffp-unclassified"
              aria-labelledby="unclassified-patterns-heading"
            >
              <div className="ffp-unclassified-head">
                <div>
                  <h2 id="unclassified-patterns-heading" className="ffp-section-title">
                    Other shapes
                  </h2>
                  <p className="ffp-section-desc">
                    FreezeFrame only checks the known rules above — it does <strong>not</strong>{" "}
                    auto-discover unknown patterns.
                  </p>
                </div>
              </div>

              <div className="ffp-cue-grid">
                {UNCLASSIFIED_PATTERN_CUES.map((cue) => (
                  <article key={cue.id} className="ffp-panel ffp-cue-card">
                    <h3>{cue.title}</h3>
                    <p>{cue.description}</p>
                    <p className="ffp-cue-action">
                      <strong>Check:</strong> {cue.analystAction}
                    </p>
                  </article>
                ))}
              </div>
            </section>
          </>
        )}
      </main>

      <footer className="ffp-wrap ffp-foot">
        <span>FreezeFrame · Demo examples only — not live cases</span>
        <span>All times UTC</span>
      </footer>
    </div>
  );
}
