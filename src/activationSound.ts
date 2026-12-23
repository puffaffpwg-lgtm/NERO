export type ActivationSettings = { enabled: boolean; volume: number };

const STORAGE_KEY = "nero.voice.activationSound";
const asset = new URL("../backend/assets/nero-activation.wav", import.meta.url).href;

function normalizedVolume(volume: unknown): number {
  return typeof volume === "number" && Number.isFinite(volume)
    ? Math.max(0, Math.min(100, Math.round(volume))) : 35;
}

export function readActivationSettings(): ActivationSettings {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null");
    return { enabled: saved?.enabled !== false, volume: normalizedVolume(saved?.volume) };
  } catch { return { enabled: true, volume: 35 }; }
}

export function saveActivationSettings(settings: ActivationSettings): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
}

export function activationVolume(settings = readActivationSettings()): number {
  return settings.enabled ? normalizedVolume(settings.volume) : 0;
}

export class DesktopAudioQueue {
  private tail: Promise<unknown> = Promise.resolve();
  private pending = 0;

  get busy() { return this.pending > 0; }

  enqueue<T>(play: () => Promise<T>): Promise<T> {
    this.pending += 1;
    const result = this.tail.then(play).finally(() => { this.pending -= 1; });
    this.tail = result.catch(() => {});
    return result;
  }
}

export async function playActivationSound(volume: number, muteCapture: (mute: boolean) => void): Promise<void> {
  if (!volume) return;
  const audio = new Audio(asset);
  audio.volume = volume / 100;
  muteCapture(true);
  try {
    await new Promise<void>((resolve) => {
      const finish = () => { clearTimeout(timeout); resolve(); };
      const timeout = setTimeout(finish, 1500);
      audio.onended = finish;
      audio.onerror = finish;
      void audio.play().catch(finish);
    });
  } finally {
    audio.pause();
    audio.onended = null;
    audio.onerror = null;
    // Let the speaker and room echo tail decay before restoring live capture.
    await new Promise(resolve => setTimeout(resolve, 90));
    muteCapture(false);
  }
}

export const desktopAudio = new DesktopAudioQueue();
