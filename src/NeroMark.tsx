import { useId } from "react";

export default function NeroMark() {
  const id = useId().replace(/:/g, "");
  return <svg viewBox="0 0 100 110" fill="none" aria-hidden="true">
    <defs><linearGradient id={`${id}-metal`} x1="22" y1="18" x2="78" y2="98" gradientUnits="userSpaceOnUse"><stop stopColor="#f1edff" /><stop offset=".35" stopColor="#c3b9ef" /><stop offset=".65" stopColor="#8f75cb" /><stop offset="1" stopColor="#bca3ed" /></linearGradient><linearGradient id={`${id}-shade`}><stop stopColor="#a49ac9" /><stop offset="1" stopColor="#504365" /></linearGradient></defs>
    <path d="M20 17L36 33V87L20 72Z" fill={`url(#${id}-shade)`} />
    <path d="M64 34L80 17V97L64 81Z" fill={`url(#${id}-metal)`} />
    <path d="M20 17L80 77V97L20 37Z" fill={`url(#${id}-metal)`} />
    <path d="M20 17L80 77M64 34L80 17" stroke="#ece5ff" strokeWidth=".6" opacity=".65" />
  </svg>;
}
