// Inline SVG charts, built as DOM rather than concatenated markup.

import { svg } from "./dom.js";

export function sparkline(values, { w = 110, h = 26 } = {}) {
  if (!values || values.length < 2) return null;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const points = values
    .map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - min) / range) * (h - 4)).toFixed(1)}`)
    .join(" ");
  const rising = values[values.length - 1] >= values[0];
  return svg("svg", { width: w, height: h },
    svg("polyline", {
      points,
      fill: "none",
      stroke: rising ? "var(--ok)" : "var(--bad)",
      "stroke-width": 1.5,
    }),
  );
}
