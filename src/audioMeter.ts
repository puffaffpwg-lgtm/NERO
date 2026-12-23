/** Presentation-only analyser attached to the already-authorized capture stream. */
export function normalizedLoudness(samples: Float32Array): number {
  if (!samples.length) return 0;
  let power = 0;
  for (const sample of samples) power += sample * sample;
  const rms = Math.sqrt(power / samples.length);
  return Number.isFinite(rms) ? Math.min(1, Math.max(0, (rms - .008) / .16)) : 0;
}

export function startInputMeter(stream: MediaStream, report: (level: number) => void,
  createContext = () => new AudioContext()): () => void {
  let context: AudioContext | undefined;
  let source: MediaStreamAudioSourceNode | undefined;
  let analyser: AnalyserNode | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  let stopped = false;
  const emit = (level: number) => { try { report(level); } catch { /* Visual observers cannot stop recording. */ } };
  const stop = () => {
    if (stopped) return;
    stopped = true;
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
    try { source?.disconnect(); } catch { /* Already detached. */ }
    try { analyser?.disconnect(); } catch { /* Already detached. */ }
    if (context && context.state !== "closed") void context.close().catch(() => {});
    context = undefined;
    emit(0);
  };
  try {
    context = createContext();
    source = context.createMediaStreamSource(stream);
    analyser = context.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser); // Never connect the mic to destination/speakers.
    const samples = new Float32Array(analyser.fftSize);
    let smoothed = 0;
    timer = setInterval(() => {
      try {
        if (typeof document !== "undefined" && document.hidden) { emit(0); return; }
        analyser!.getFloatTimeDomainData(samples);
        const level = normalizedLoudness(samples);
        smoothed += (level - smoothed) * (level > smoothed ? .72 : .3);
        emit(smoothed < .008 ? 0 : smoothed);
      } catch { stop(); }
    }, 50);
    if (context.state === "suspended") void context.resume().catch(stop);
  } catch { stop(); }
  return stop;
}
