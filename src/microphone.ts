import { invoke } from "@tauri-apps/api/core";
import { commandAfterWake } from "./wakeWord.ts";
import { startInputMeter } from "./audioMeter.ts";
import type { MicVisualEvent } from "./visualSignals.ts";

export type MicMode = "idle" | "push" | "wake";
type Transcription = { status: string; text?: string };

export class Microphone {
  private stream: MediaStream | null = null;
  private recorder: MediaRecorder | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private sequence = 0;
  private armed = false;
  private cueMuted = false;
  private wakeBusy = false;
  private wakePending: { blob: Blob; captured: number } | null = null;
  private readonly onText: (text: string, wake: boolean) => void;
  private readonly onStatus: (message: string) => void;
  private readonly onMode: (mode: MicMode) => void;
  private readonly onFollowup?: (text: string, captured: number) => void;
  private readonly onVisual?: (event: MicVisualEvent) => void;
  private stopMeter: (() => void) | null = null;
  mode: MicMode = "idle";

  constructor(
    onText: (text: string, wake: boolean) => void,
    onStatus: (message: string) => void,
    onMode: (mode: MicMode) => void,
    onFollowup?: (text: string, captured: number) => void,
    onVisual?: (event: MicVisualEvent) => void,
  ) {
    this.onText = onText;
    this.onStatus = onStatus;
    this.onMode = onMode;
    this.onFollowup = onFollowup;
    this.onVisual = onVisual;
  }

  async start(mode: Exclude<MicMode, "idle">): Promise<void> {
    this.stop();
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      throw new Error("Микрофон недоступен в WebView2. Проверь разрешение Windows.");
    }
    const sequence = ++this.sequence;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (error) {
      if (sequence !== this.sequence) return;
      throw error;
    }
    if (sequence !== this.sequence) { stream.getTracks().forEach(t => t.stop()); return; }
    this.stream = stream;
    this.setActivationSoundPlaying(this.cueMuted);
    this.mode = mode;
    this.onMode(mode);
    this.onStatus(mode === "wake" ? "Слушаю ключевое слово «Неро»" : "Говори — нажми ещё раз для распознавания");
    try {
      if (mode === "wake") this.recordWake(sequence);
      else this.recordOnce(sequence);
      if (this.onVisual) this.stopMeter = startInputMeter(stream, level => this.visual({ kind: "level", level: this.cueMuted ? 0 : level }));
    } catch (error) {
      this.stop(); // Never leave an unrecorded, live microphone on error.
      throw error;
    }
  }

  setActivationSoundPlaying(playing: boolean): void {
    this.cueMuted = playing;
    for (const track of this.stream?.getAudioTracks() ?? []) track.enabled = !playing;
    if (playing) this.visual({ kind: "level", level: 0 });
  }

  private visual(event: MicVisualEvent) {
    try { this.onVisual?.(event); } catch { /* UI failures never affect capture/STT. */ }
  }

  private newRecorder(sequence: number, onBlob: (blob: Blob) => void): MediaRecorder {
    const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]
      .find(candidate => MediaRecorder.isTypeSupported(candidate));
    const recorder = new MediaRecorder(this.stream!, type ? { mimeType: type } : undefined);
    const chunks: Blob[] = [];
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    recorder.onstop = () => {
      if (sequence === this.sequence && chunks.length) {
        onBlob(new Blob(chunks, { type: recorder.mimeType }));
      }
    };
    this.recorder = recorder;
    recorder.start();
    return recorder;
  }

  private recordOnce(sequence: number) {
    this.newRecorder(sequence, blob => {
      this.onStatus("Распознаю локально…");
      void this.transcribe(blob).then(result => {
        if (sequence !== this.sequence) return;
        if (result) this.onText(result, false);
        else this.onStatus("Речь не распознана");
        this.stop();
      }).catch(error => {
        if (sequence === this.sequence) { this.onStatus(String(error)); this.stop(); }
      });
    });
    this.timer = setTimeout(() => this.finishPush(), 30000);
  }

  finishPush() {
    if (this.mode !== "push") return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (this.recorder?.state === "recording") this.recorder.stop();
  }

  private recordWake(sequence: number) {
    if (sequence !== this.sequence || this.mode !== "wake") return;
    const recorder = this.newRecorder(sequence, blob => {
      // Start the next window before STT so the microphone does not go deaf
      // during a slower local transcription. Keep at most one pending window.
      try { this.recordWake(sequence); }
      catch (error) { this.onStatus(`Микрофон: ${String(error)}`); this.stop(); return; }
      this.wakePending = { blob, captured: performance.now() };
      void this.processWake(sequence);
    });
    this.timer = setTimeout(() => {
      if (sequence === this.sequence && recorder.state === "recording") recorder.stop();
    }, 3000);
  }

  private async processWake(sequence: number) {
    if (this.wakeBusy) return;
    this.wakeBusy = true;
    try {
      while (sequence === this.sequence && this.mode === "wake" && this.wakePending) {
        const { blob, captured } = this.wakePending;
        this.wakePending = null;
        this.onStatus("Распознаю…");
        const result = await this.transcribe(blob);
        if (sequence !== this.sequence || this.mode !== "wake") return;
        if (result) {
          const command = commandAfterWake(result);
          if (command !== null) {
            this.visual({ kind: "activation" });
            this.armed = !command;
            if (command) this.onText(command, true);
            else this.onStatus("Неро слушает команду…");
          } else if (this.armed) {
            this.armed = false;
            this.onText(result, true);
          } else this.onFollowup?.(result, captured);
        }
        this.onStatus(this.armed ? "Неро слушает команду…" : "Слушаю ключевое слово «Неро»");
      }
    } catch (error) {
      if (sequence === this.sequence) { this.onStatus(String(error)); this.stop(); }
    } finally {
      this.wakeBusy = false;
      if (sequence !== this.sequence && this.mode === "wake" && this.wakePending) {
        void this.processWake(this.sequence);
      }
    }
  }

  private async transcribe(blob: Blob): Promise<string | null> {
    if (blob.size > 2 * 1024 * 1024) throw new Error("Запись слишком длинная.");
    const base64 = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
      reader.onerror = () => reject(new Error("Не удалось прочитать запись."));
      reader.readAsDataURL(blob);
    });
    const result = await invoke<Transcription>("stt_transcribe", { audioBase64: base64 });
    if (result.status === "ok") return result.text?.trim() ?? null;
    if (result.status === "no_speech") return null;
    if (result.status === "model_missing") throw new Error("Установите Whisper Small: Настройки → AI-провайдеры → Голос → Локальное распознавание.");
    throw new Error(`Не удалось распознать речь: ${result.status}`);
  }

  stop(): void {
    this.sequence++;
    this.stopMeter?.();
    this.stopMeter = null;
    this.visual({ kind: "level", level: 0 });
    this.mode = "idle";
    this.onMode("idle");
    this.armed = false;
    this.wakePending = null;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (this.recorder?.state === "recording") this.recorder.stop();
    this.recorder = null;
    this.stream?.getTracks().forEach(track => track.stop());
    this.stream = null;
  }
}
