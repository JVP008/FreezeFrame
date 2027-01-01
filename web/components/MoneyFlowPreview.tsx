export function MoneyFlowPreview() {
  return (
    <div className="flow-canvas" aria-label="Stylized money flow from P1-P4 to A, B, and C as of 09:08 UTC">
      <div className="flow-header-row">
        <span className="micro-label">Money flow preview</span>
        <span className="flow-caption">09:00 → 09:08 UTC · Ordered path</span>
      </div>

      <div className="flow-stage">
        {/* Column 1: Payers P1–P4 */}
        <div className="flow-col flow-col-payers">
          <div className="payer-stack">
            {["P1", "P2", "P3", "P4"].map((id) => (
              <div key={id} className="payer-chip">
                <span>{id}</span>
              </div>
            ))}
          </div>
          <span className="flow-col-note">₹2,500 ea</span>
        </div>

        {/* Connector 1: Clean converging bus SVG */}
        <div className="flow-bus" aria-hidden="true">
          <svg viewBox="0 0 60 120" preserveAspectRatio="none" className="flow-bus-svg">
            <path id="bus-p1" d="M0 15 C28 15, 32 60, 60 60" className="bus-stroke" />
            <path id="bus-p2" d="M0 45 C26 45, 34 60, 60 60" className="bus-stroke" />
            <path id="bus-p3" d="M0 75 C26 75, 34 60, 60 60" className="bus-stroke" />
            <path id="bus-p4" d="M0 105 C28 105, 32 60, 60 60" className="bus-stroke" />
            <circle cx="57.5" cy="60" r="2.2" className="bus-dot" />
            <circle r="2.6" className="bus-pulse">
              <animateMotion dur="2.2s" repeatCount="indefinite" begin="0s">
                <mpath href="#bus-p1" />
              </animateMotion>
            </circle>
            <circle r="2.6" className="bus-pulse">
              <animateMotion dur="2.2s" repeatCount="indefinite" begin="0.45s">
                <mpath href="#bus-p2" />
              </animateMotion>
            </circle>
            <circle r="2.6" className="bus-pulse">
              <animateMotion dur="2.2s" repeatCount="indefinite" begin="0.9s">
                <mpath href="#bus-p3" />
              </animateMotion>
            </circle>
            <circle r="2.6" className="bus-pulse">
              <animateMotion dur="2.2s" repeatCount="indefinite" begin="1.35s">
                <mpath href="#bus-p4" />
              </animateMotion>
            </circle>
          </svg>
        </div>

        {/* Column 2: Node A */}
        <div className="flow-col">
          <div className="flow-node">
            <div className="flow-node-top">
              <span className="flow-node-id">A</span>
              <span className="flow-weight">w 1.00</span>
            </div>
            <div className="flow-node-sub">Anchor · 90%</div>
          </div>
          <span className="flow-col-note">₹10k in</span>
        </div>

        {/* Edge T05: A -> B */}
        <div className="flow-edge">
          <div className="flow-edge-label">
            <span className="edge-id">T05</span>
            <span className="edge-amt">₹9,000</span>
          </div>
          <div className="flow-edge-line">
            <span className="edge-pulse" aria-hidden="true" />
            <span className="edge-arrow" aria-hidden="true" />
          </div>
          <span className="flow-edge-time">09:03</span>
        </div>

        {/* Column 3: Node B (active relay) */}
        <div className="flow-col">
          <div className="flow-node flow-node-active">
            <div className="flow-node-top">
              <span className="flow-node-id">B</span>
              <span className="flow-weight flow-weight-accent">w 0.50</span>
            </div>
            <div className="flow-node-sub">Relay · 67%</div>
          </div>
          <span className="flow-col-note flow-col-note-accent">Hold target</span>
        </div>

        {/* Edge T06: B -> C */}
        <div className="flow-edge flow-edge-active">
          <div className="flow-edge-label">
            <span className="edge-id edge-id-accent">T06</span>
            <span className="edge-amt">₹6,000</span>
          </div>
          <div className="flow-edge-line flow-edge-line-accent">
            <span className="edge-pulse edge-pulse-accent" aria-hidden="true" />
            <span className="edge-arrow edge-arrow-accent" aria-hidden="true" />
          </div>
          <span className="flow-edge-time">09:08</span>
        </div>

        {/* Column 4: Node C (pending exit) */}
        <div className="flow-col">
          <div className="flow-node flow-node-pending">
            <div className="flow-node-top">
              <span className="flow-node-id">C</span>
              <span className="flow-weight">w 0.25</span>
            </div>
            <div className="flow-node-sub">Recipient</div>
          </div>
          <span className="flow-col-note">09:10 hidden</span>
        </div>
      </div>

      <div className="flow-metrics">
        <div className="flow-metric">
          <span className="micro-label">Transfers visible</span>
          <strong className="metric-num">6 of 8</strong>
          <span className="metric-hint">T07–T08 not yet observed</span>
        </div>
        <div className="flow-metric">
          <span className="micro-label">Hold window at B</span>
          <strong className="metric-num">09:05 UTC</strong>
          <span className="metric-hint">Pre-relay snapshot</span>
        </div>
        <div className="flow-metric">
          <span className="micro-label">Proportional disputed</span>
          <strong className="metric-num metric-num-accent">₹7,500</strong>
          <span className="metric-hint">Possible range ₹7k–₹9k</span>
        </div>
      </div>
    </div>
  );
}
