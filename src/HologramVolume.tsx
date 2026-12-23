import { useEffect, useRef } from "react";
import { projectParticle } from "./animationMath";
import { micVisuals } from "./visualSignals";
import type { Presence } from "./uiState";

const points = Array.from({ length: 420 }, (_, i) => {
  const longitude = i * 2.39996323;
  const latitude = i < 300 ? Math.sin(longitude * .71) * .32 + .13 : 1 - 2 * (i - 299.5) / 120;
  const ring = Math.sqrt(Math.max(0, 1 - latitude * latitude));
  const radius = 167 + Math.sin(i * 1.7) * 5;
  return { x: radius * ring * Math.cos(longitude), y: radius * latitude,
    z: radius * ring * Math.sin(longitude) };
});

/** Perspective-projected 3D volume. The existing glass SVG supplies its silhouette. */
export default function HologramVolume({ presence }: { presence: Presence }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const presenceRef = useRef(presence);
  presenceRef.current = presence;
  useEffect(() => {
    const canvas = ref.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let previous = 0;
    let rotation = 0;
    let visible = true;
    let cssSize = 520;
    function resize() {
      cssSize = Math.max(1, canvas!.clientWidth);
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas!.width = Math.round(cssSize * ratio);
      canvas!.height = canvas!.width;
    }
    function draw(now: number) {
      context!.clearRect(0, 0, canvas!.width, canvas!.height);
      context!.setTransform(canvas!.width / 520, 0, 0, canvas!.height / 520, 0, 0);
      // Frame-independent integration avoids a rotation jump when changing state.
      const speed = presenceRef.current === "speaking" ? 2.8 : presenceRef.current === "thinking" ? 1.9 : 1;
      if (!motion.matches) rotation += Math.min((now - previous) / 1000, .08) * speed;
      previous = now;
      for (const point of points) {
        const p = projectParticle(point, rotation);
        const depth = Math.max(0, Math.min(1, (p.depth + 176) / 352));
        context!.fillStyle = `rgba(216,188,255,${.12 + depth * .62})`;
        context!.beginPath();
        context!.arc(p.x, p.y, (.45 + depth * .7 + micVisuals.level * .25) * p.scale, 0, Math.PI * 2);
        context!.fill();
      }
      context!.setTransform(1, 0, 0, 1, 0, 0);
    }
    function tick(now: number) {
      frame = 0;
      if (document.hidden || !visible || motion.matches) return;
      if (now - previous >= 1000 / 30) draw(now);
      frame = requestAnimationFrame(tick);
    }
    function restart() {
      cancelAnimationFrame(frame);
      previous = performance.now();
      if (!document.hidden && visible) {
        draw(previous);
        if (!motion.matches) frame = requestAnimationFrame(tick);
      }
    }
    const resizeObserver = new ResizeObserver(() => { resize(); restart(); });
    const intersection = new IntersectionObserver(entries => { visible = entries[0]?.isIntersecting ?? false; restart(); });
    resizeObserver.observe(canvas);
    intersection.observe(canvas);
    document.addEventListener("visibilitychange", restart);
    motion.addEventListener("change", restart);
    resize(); restart();
    return () => {
      cancelAnimationFrame(frame);
      resizeObserver.disconnect(); intersection.disconnect();
      document.removeEventListener("visibilitychange", restart);
      motion.removeEventListener("change", restart);
    };
  }, []);
  return <canvas className="hologram-volume" ref={ref} aria-hidden="true" />;
}
