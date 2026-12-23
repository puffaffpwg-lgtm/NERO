import { useId } from "react";
import type { Presence } from "./uiState";
import HologramVolume from "./HologramVolume";

// A curved particle ribbon, generated once. No animation loop or audio capture.
const ribbon = (t: number, strand: number) => {
  const width = Math.sin(Math.PI * t) * 29 + 9;
  return { x: 91 + t * 342, y: 318 + 60 * Math.sin(t * 5.4 - 1.15) - 83 * t + strand * width };
};
const threads = Array.from({ length: 28 }, (_, row) => Array.from({ length: 85 }, (_, i) => {
  const point = ribbon(i / 84, (row - 13.5) / 13.5);
  return `${i ? "L" : "M"}${point.x.toFixed(2)},${point.y.toFixed(2)}`;
}).join(" "));
const particles = Array.from({ length: 640 }, (_, i) => {
  const t = ((i * 73) % 641) / 641;
  const point = ribbon(t, Math.sin(i * 2.39996));
  return { ...point, r: .4 + (i % 5) * .13, opacity: .2 + (i % 11) * .055 };
});
const dust = Array.from({ length: 125 }, (_, i) => {
  const angle = i * 2.39996;
  const radius = 65 + ((i * 79) % 157);
  return { x: 260 + Math.cos(angle) * radius, y: 243 + Math.sin(angle) * radius,
    r: .4 + (i % 3) * .27, opacity: .15 + (i % 7) * .07 };
});

/** Transparent glass shells and a luminous ribbon. Replaceable by a future avatar. */
export default function NeroCore({ presence, activation = 0 }: { presence: Presence; activation?: number }) {
  const uid = useId().replace(/:/g, "");
  const id = (name: string) => `${uid}-${name}`;
  const paint = (name: string) => `url(#${id(name)})`;
  return <div className={`nero-core ${presence}`} aria-hidden="true"><div className="hologram-shell"><svg viewBox="0 0 520 520" fill="none">
    <defs>
      <radialGradient id={id("aura")}><stop offset=".45" stopColor="#9770eb" stopOpacity="0" /><stop offset=".7" stopColor="#9062da" stopOpacity=".12" /><stop offset="1" stopColor="#9062da" stopOpacity="0" /></radialGradient>
      <radialGradient id={id("glass")}><stop stopColor="#101321" stopOpacity=".06" /><stop offset=".7" stopColor="#29213d" stopOpacity=".06" /><stop offset=".92" stopColor="#6a4e9a" stopOpacity=".2" /><stop offset="1" stopColor="#c7b1ff" stopOpacity=".48" /></radialGradient>
      <radialGradient id={id("rim")}><stop offset=".82" stopColor="#b491f5" stopOpacity="0" /><stop offset=".95" stopColor="#baa2f4" stopOpacity=".09" /><stop offset=".992" stopColor="#c0a3ff" stopOpacity=".6" /><stop offset="1" stopColor="#f4dfff" stopOpacity=".9" /></radialGradient>
      <linearGradient id={id("shell")} x1="160" y1="70" x2="310" y2="340" gradientUnits="userSpaceOnUse"><stop stopColor="#f7edff" stopOpacity=".8" /><stop offset=".27" stopColor="#c7b5ff" stopOpacity=".45" /><stop offset=".65" stopColor="#9074cf" stopOpacity=".12" /><stop offset="1" stopColor="#7d5fb4" stopOpacity="0" /></linearGradient>
      <linearGradient id={id("shell-blue")} x1="380" y1="102" x2="330" y2="385" gradientUnits="userSpaceOnUse"><stop stopColor="#bac1ff" stopOpacity=".2" /><stop offset=".55" stopColor="#c1a8f4" stopOpacity=".04" /><stop offset="1" stopColor="#b7a3ff" stopOpacity=".23" /></linearGradient>
      <linearGradient id={id("stream")} x1="100" y1="300" x2="423" y2="250" gradientUnits="userSpaceOnUse"><stop stopColor="#a38bff" stopOpacity=".08" /><stop offset=".35" stopColor="#c99fff" stopOpacity=".4" /><stop offset=".65" stopColor="#ecd1ff" stopOpacity=".95" /><stop offset="1" stopColor="#a77aff" stopOpacity=".38" /></linearGradient>
      <radialGradient id={id("flare")}><stop stopColor="#fff4ff" stopOpacity=".85" /><stop offset=".18" stopColor="#dcadff" stopOpacity=".55" /><stop offset="1" stopColor="#ae6bff" stopOpacity="0" /></radialGradient>
      <linearGradient id={id("orbit")}><stop stopColor="#d2aaff" stopOpacity=".8" /><stop offset=".45" stopColor="#bda1ff" stopOpacity=".4" /><stop offset="1" stopColor="#e5c4ff" stopOpacity=".85" /></linearGradient>
      <clipPath id={id("clip")}><circle cx="260" cy="245" r="176" /></clipPath>
      <filter id={id("soft")} x="-30%" y="-50%" width="160%" height="200%"><feGaussianBlur stdDeviation="4" /></filter>
    </defs>
    <circle cx="260" cy="246" r="245" fill={paint("aura")} />
    <g fill="#d5b8ff">{dust.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={p.r} opacity={p.opacity} />)}</g>
    <ellipse cx="260" cy="259" rx="221" ry="48" transform="rotate(-17 260 259)" stroke={paint("orbit")} strokeWidth="1" opacity=".32" />
    <circle cx="260" cy="245" r="176" fill={paint("glass")} />
    <g clipPath={paint("clip")}>
      <path d="M103 165C125 91 215 48 294 76C373 104 391 202 354 309C354 204 290 114 207 137C152 151 113 199 92 244C84 213 93 183 103 165Z" fill={paint("shell")} stroke={paint("shell")} strokeWidth=".6" />
      <path d="M254 69C388 77 470 226 413 337C389 383 332 414 276 421C361 382 380 305 358 225C339 150 309 99 254 69Z" fill={paint("shell-blue")} stroke={paint("shell-blue")} strokeWidth="1" />
      <path d="M99 304C155 379 213 390 260 421C173 418 102 360 86 274Z" fill={paint("shell-blue")} />
      <g className="sphere-ribbon"><g stroke={paint("stream")} strokeWidth=".65">{threads.map((path, i) => <path key={i} d={path} opacity={.3 + i % 4 * .12} />)}</g>
        <g fill="#dfc0ff">{particles.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={p.r} opacity={p.opacity} />)}</g>
        <ellipse cx="319" cy="288" rx="55" ry="30" fill={paint("flare")} opacity=".55" />
      </g>
      <ellipse cx="222" cy="82" rx="89" ry="25" fill={paint("flare")} opacity=".48" />
      <ellipse cx="254" cy="416" rx="91" ry="29" fill={paint("flare")} opacity=".75" />
    </g>
    <circle cx="260" cy="245" r="176" fill={paint("rim")} />
    <path d="M104 165A176 176 0 0 1 338 87" stroke="#e9d8ff" strokeWidth="1.7" opacity=".83" />
    <path d="M117 347A176 176 0 0 0 368 385" stroke="#d5b7ff" strokeWidth="1.25" opacity=".8" />
    <ellipse cx="260" cy="259" rx="221" ry="48" transform="rotate(-17 260 259)" stroke={paint("orbit")} strokeWidth="1.5" strokeDasharray="363 650" strokeDashoffset="-45" />
    <ellipse cx="260" cy="444" rx="122" ry="12" fill={paint("flare")} filter={paint("soft")} opacity=".7" />
  </svg></div><HologramVolume presence={presence} />{activation > 0 && <div key={activation} className="activation-pulse" />}</div>;
}
