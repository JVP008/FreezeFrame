import { DELAY_CURVE_POINTS } from "../lib/showcase";

const CHART_W = 560;
const CHART_H = 220;
const PAD_L = 44;
const PAD_R = 26;
const PAD_T = 28;
const PAD_B = 40;
const MAX_VAL = 9000;

function toX(xRatio: number) {
  return PAD_L + xRatio * (CHART_W - PAD_L - PAD_R);
}

function toY(value: number) {
  const usable = CHART_H - PAD_T - PAD_B;
  return PAD_T + (1 - value / MAX_VAL) * usable;
}

function formatInrShort(val: number) {
  if (val === 0) return "₹0";
  if (val % 1000 === 0) return `₹${val / 1000}k`;
  return `₹${val.toLocaleString("en-IN")}`;
}

export function DelayCurve() {
  const pts = DELAY_CURVE_POINTS.map((p) => ({
    ...p,
    x: toX(p.xRatio),
    y: toY(p.amount),
  }));

  // Smooth cubic spline segments without overshoot
  const linePath = pts.reduce((acc, p, i) => {
    if (i === 0) return `M ${p.x} ${p.y}`;
    const prev = pts[i - 1];
    const cpX = (prev.x + p.x) / 2;
    return `${acc} C ${cpX} ${prev.y}, ${cpX} ${p.y}, ${p.x} ${p.y}`;
  }, "");

  const baselineY = toY(0);
  const areaPath = `${linePath} L ${pts[pts.length - 1].x} ${baselineY} L ${pts[0].x} ${baselineY} Z`;

  const gridTicks = [0, 3000, 6000, 9000];

  return (
    <div className="delay-chart-wrap">
      <svg
        viewBox={`0 0 ${CHART_W} ${CHART_H}`}
        className="delay-chart-svg"
        role="img"
        aria-label="Response delay curve at 1m (₹7,500), 5m (₹2,500), 15m (₹1,100), and 30m (₹0)"
      >
        <defs>
          <linearGradient id="ff-curve-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.16" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </linearGradient>
        </defs>

        {gridTicks.map((tick) => {
          const y = toY(tick);
          return (
            <g key={tick}>
              <line
                x1={PAD_L}
                x2={CHART_W - PAD_R}
                y1={y}
                y2={y}
                className="chart-grid-line"
              />
              <text x={PAD_L - 10} y={y + 3.5} textAnchor="end" className="chart-axis-text">
                {formatInrShort(tick)}
              </text>
            </g>
          );
        })}

        <path d={areaPath} fill="url(#ff-curve-fill)" />
        <path d={linePath} fill="none" className="chart-line" />

        {pts.map((p, i) => {
          const labelY = p.amount === 0 ? p.y - 12 : p.y - 12;
          return (
            <g key={p.label}>
              <line
                x1={p.x}
                x2={p.x}
                y1={p.y}
                y2={baselineY}
                className="chart-drop-guide"
              />
              <circle
                cx={p.x}
                cy={p.y}
                r={i === 0 ? 4.5 : 3.5}
                className={i === 0 ? "chart-dot chart-dot-lead" : "chart-dot"}
              />
              <text x={p.x} y={labelY} textAnchor="middle" className="chart-val-text">
                {p.amount === 0 ? "₹0" : `₹${p.amount.toLocaleString("en-IN")}`}
              </text>
              <text x={p.x} y={CHART_H - 18} textAnchor="middle" className="chart-x-label">
                {p.label}
              </text>
              <text x={p.x} y={CHART_H - 4} textAnchor="middle" className="chart-x-sub">
                {p.sublabel}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
