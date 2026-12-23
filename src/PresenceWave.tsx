import { useEffect, useId, useRef } from "react";
import { micVisuals } from "./visualSignals";
import type { Presence } from "./uiState";

const lines = Array.from({ length: 15 }, (_, row) => Array.from({ length: 100 }, (_, i) => {
  const x = i * 5;
  const t = i / 99;
  const envelope = Math.exp(-((t - .48) ** 2) / .04);
  const y = 50 + Math.sin(t * 16 + row * .18) * envelope * (7 + row * 1.8);
  return `${i ? "L" : "M"}${x},${y.toFixed(2)}`;
}).join(" "));

/** The microphone controls amplitude. Playback motion is a state indicator, not TTS amplitude. */
export default function PresenceWave({ presence }: { presence: Presence }) {
  const id = useId().replace(/:/g, "");
  const ref = useRef<SVGSVGElement>(null);
  useEffect(() => micVisuals.subscribe(level => {
    ref.current?.style.setProperty("--mic-amplitude", String(.04 + level * 1.2));
  }), []);
  return <svg ref={ref} className={`presence-wave-art ${presence}`} viewBox="0 0 500 100" fill="none" aria-hidden="true">
    <defs><linearGradient id={id}><stop stopColor="#b279ff" stopOpacity="0" /><stop offset=".3" stopColor="#c99bff" /><stop offset=".65" stopColor="#8dcfff" /><stop offset="1" stopColor="#8dcfff" stopOpacity="0" /></linearGradient></defs>
    <g className="wave-amplitude"><g className="wave-flow" stroke={`url(#${id})`} strokeWidth=".8">{lines.map((d, i) => <path key={i} d={d} opacity={.25 + i % 4 * .12} />)}</g></g>
    <path d="M0 50H500" stroke={`url(#${id})`} strokeWidth=".6" opacity=".5" />
  </svg>;
}
