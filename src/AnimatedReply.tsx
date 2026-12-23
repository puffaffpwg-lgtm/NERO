import { useEffect, useState } from "react";
import { revealCount } from "./animationMath";

export default function AnimatedReply({ text, startedAt = 0 }: { text: string; startedAt?: number }) {
  const characters = Array.from(text);
  const [count, setCount] = useState(() => !startedAt ? characters.length
    : revealCount(characters.length, performance.now() - startedAt, window.matchMedia("(prefers-reduced-motion: reduce)").matches));
  useEffect(() => {
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const size = Array.from(text).length;
    let timer: ReturnType<typeof setInterval> | undefined;
    function tick() {
      const next = !startedAt ? size : revealCount(size, performance.now() - startedAt, motion.matches);
      setCount(next);
      if (next === size && timer !== undefined) clearInterval(timer);
    }
    tick();
    if (startedAt && !motion.matches && revealCount(size, performance.now() - startedAt) < size) timer = setInterval(tick, 32);
    const change = () => tick();
    motion.addEventListener("change", change);
    return () => { clearInterval(timer); motion.removeEventListener("change", change); };
  }, [text, startedAt]);
  return <><span className="reply-accessible">{text}</span><span aria-hidden="true">{characters.slice(0, count).join("")}<span className={`typing-caret ${count < characters.length ? "visible" : ""}`} /></span></>;
}
