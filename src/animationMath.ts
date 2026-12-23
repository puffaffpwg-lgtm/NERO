export function revealCount(length: number, elapsed: number, reducedMotion = false): number {
  if (reducedMotion) return length;
  const duration = Math.min(1600, Math.max(280, length * 20));
  return Math.min(length, Math.max(0, Math.floor(length * Math.max(0, elapsed) / duration)));
}

/** Rotate actual 3D geometry, then apply perspective into the SVG's coordinate system. */
export function projectParticle(point: { x: number; y: number; z: number }, time: number) {
  const yaw = time * .18 + Math.sin(time * .17) * .18;
  const pitch = Math.sin(time * .23) * .27;
  const roll = Math.sin(time * .13) * .14;
  const x = point.x * Math.cos(yaw) + point.z * Math.sin(yaw);
  const z = -point.x * Math.sin(yaw) + point.z * Math.cos(yaw);
  const y = point.y * Math.cos(pitch) - z * Math.sin(pitch);
  const depth = point.y * Math.sin(pitch) + z * Math.cos(pitch);
  const rotatedX = x * Math.cos(roll) - y * Math.sin(roll);
  const rotatedY = x * Math.sin(roll) + y * Math.cos(roll);
  const perspective = 700 / (700 - depth);
  return { x: 260 + rotatedX * perspective, y: 245 + rotatedY * perspective,
    depth, scale: perspective };
}
