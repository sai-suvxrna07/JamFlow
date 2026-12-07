/**
 * Browser microphone recorder for vocal takes.
 *
 * Level metering paints to a canvas from a plain (non-reactive) peak value so
 * the main thread is not flooded with Vue updates — same freeze-avoidance idea
 * as the playhead UI gate from the studio freeze fix.
 */

export type VocalRecorderState = "idle" | "requesting" | "countdown" | "recording" | "stopped";

export interface VocalTake {
  blob: Blob;
  mimeType: string;
  durationMs: number;
  objectUrl: string;
}

export interface VocalRecorderOptions {
  bpm?: number;
  beatsPerBar?: number;
  countdownBars?: number;
  metronomeEnabled?: boolean;
  preferredMimeTypes?: string[];
  onStateChange?: (state: VocalRecorderState) => void;
  onCountdownBeat?: (remainingBeats: number) => void;
  onError?: (message: string) => void;
  /** Called at most ~12 Hz with a 0..1 peak for accessibility / coarse UI. */
  onLevel?: (peak: number) => void;
}

const DEFAULT_MIME_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
];

export function pickRecorderMimeType(preferred: string[] = DEFAULT_MIME_TYPES): string | null {
  if (typeof MediaRecorder === "undefined") return null;
  for (const mime of preferred) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return "";
}

export function createLevelMeterPainter(canvas: HTMLCanvasElement): {
  draw(peak: number): void;
  resize(): void;
} {
  const ctx = canvas.getContext("2d");
  let lastDrawMs = 0;
  const minIntervalMs = 33; // ~30 fps max; skips frames under load

  function resize(): void {
    const ratio =
      typeof globalThis !== "undefined" && "devicePixelRatio" in globalThis
        ? Number((globalThis as { devicePixelRatio?: number }).devicePixelRatio) || 1
        : 1;
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    canvas.width = Math.floor(width * ratio);
    canvas.height = Math.floor(height * ratio);
    ctx?.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  function draw(peak: number): void {
    if (!ctx) return;
    const now = performance.now();
    if (now - lastDrawMs < minIntervalMs) return;
    lastDrawMs = now;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#0c0f16";
    ctx.fillRect(0, 0, w, h);
    const clamped = Math.max(0, Math.min(1, peak));
    const barW = Math.max(2, w * clamped);
    ctx.fillStyle = clamped > 0.85 ? "#f87171" : clamped > 0.6 ? "#fbbf24" : "#2dd4bf";
    ctx.fillRect(0, 0, barW, h);
  }

  return { draw, resize };
}

export class VocalRecorder {
  private stream: MediaStream | null = null;
  private mediaRecorder: MediaRecorder | null = null;
  private audioCtx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private chunks: Blob[] = [];
  private state: VocalRecorderState = "idle";
  private levelRaf: number | null = null;
  private peakPlain = 0;
  private levelPublishAt = 0;
  private startedAtMs = 0;
  private take: VocalTake | null = null;
  private countdownTimer: number | null = null;
  private metronomeTimer: number | null = null;
  private options: VocalRecorderOptions;
  private meterPainter: ReturnType<typeof createLevelMeterPainter> | null = null;
  private timeDomain: Uint8Array | null = null;

  constructor(options: VocalRecorderOptions = {}) {
    this.options = options;
  }

  updateOptions(patch: Partial<VocalRecorderOptions>): void {
    this.options = { ...this.options, ...patch };
  }

  getState(): VocalRecorderState {
    return this.state;
  }

  getTake(): VocalTake | null {
    return this.take;
  }

  getPeak(): number {
    return this.peakPlain;
  }

  attachMeterCanvas(canvas: HTMLCanvasElement | null): void {
    this.meterPainter = canvas ? createLevelMeterPainter(canvas) : null;
    this.meterPainter?.resize();
  }

  async prepare(): Promise<void> {
    if (this.stream) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("This browser does not support microphone recording.");
    }
    this.setState("requesting");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      this.audioCtx = new AudioContext();
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 2048;
      this.analyser.smoothingTimeConstant = 0.8;
      this.sourceNode = this.audioCtx.createMediaStreamSource(this.stream);
      this.sourceNode.connect(this.analyser);
      this.timeDomain = new Uint8Array(new ArrayBuffer(this.analyser.fftSize));
      this.startLevelLoop();
      this.setState("idle");
    } catch (err) {
      this.setState("idle");
      const message =
        err instanceof DOMException && err.name === "NotAllowedError"
          ? "Microphone permission denied. Allow mic access to record vocals."
          : err instanceof Error
            ? err.message
            : "Could not access the microphone.";
      this.options.onError?.(message);
      throw new Error(message);
    }
  }

  async startWithCountdown(): Promise<void> {
    await this.prepare();
    if (!this.stream) throw new Error("Microphone is not ready.");

    this.clearTake();
    const bpm = Math.max(20, Math.min(300, this.options.bpm ?? 120));
    const beatsPerBar = Math.max(1, this.options.beatsPerBar ?? 4);
    const countdownBars = Math.max(0, this.options.countdownBars ?? 1);
    const totalBeats = countdownBars * beatsPerBar;
    const msPerBeat = 60_000 / bpm;

    if (totalBeats <= 0) {
      this.beginRecording();
      return;
    }

    this.setState("countdown");
    let remaining = totalBeats;
    this.options.onCountdownBeat?.(remaining);
    if (this.options.metronomeEnabled !== false) {
      this.clickMetronome(remaining === totalBeats || remaining % beatsPerBar === 0);
    }

    await new Promise<void>((resolve, reject) => {
      this.countdownTimer = window.setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
          if (this.countdownTimer !== null) {
            window.clearInterval(this.countdownTimer);
            this.countdownTimer = null;
          }
          try {
            this.beginRecording();
            resolve();
          } catch (err) {
            reject(err instanceof Error ? err : new Error("Failed to start recording."));
          }
          return;
        }
        this.options.onCountdownBeat?.(remaining);
        if (this.options.metronomeEnabled !== false) {
          this.clickMetronome(remaining % beatsPerBar === 0);
        }
      }, msPerBeat);
    });
  }

  async stop(): Promise<VocalTake | null> {
    if (this.countdownTimer !== null) {
      window.clearInterval(this.countdownTimer);
      this.countdownTimer = null;
      this.setState("idle");
      return null;
    }
    this.stopMetronomeLoop();
    if (!this.mediaRecorder || this.mediaRecorder.state === "inactive") {
      return this.take;
    }
    const recorder = this.mediaRecorder;
    await new Promise<void>((resolve) => {
      const prev = recorder.onstop;
      recorder.onstop = (event) => {
        if (typeof prev === "function") {
          prev.call(recorder, event);
        }
        resolve();
      };
      recorder.stop();
    });
    return this.take;
  }

  clearTake(): void {
    if (this.take?.objectUrl) {
      URL.revokeObjectURL(this.take.objectUrl);
    }
    this.take = null;
    this.chunks = [];
  }

  dispose(): void {
    if (this.countdownTimer !== null) {
      window.clearInterval(this.countdownTimer);
      this.countdownTimer = null;
    }
    this.stopMetronomeLoop();
    this.stopLevelLoop();
    if (this.mediaRecorder && this.mediaRecorder.state !== "inactive") {
      try {
        this.mediaRecorder.stop();
      } catch {
        // Ignore stop races during teardown.
      }
    }
    this.clearTake();
    this.sourceNode?.disconnect();
    this.analyser?.disconnect();
    void this.audioCtx?.close();
    this.audioCtx = null;
    this.analyser = null;
    this.sourceNode = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.mediaRecorder = null;
    this.meterPainter = null;
    this.setState("idle");
  }

  private beginRecording(): void {
    if (!this.stream) throw new Error("Microphone is not ready.");
    const mimeType = pickRecorderMimeType(this.options.preferredMimeTypes);
    if (mimeType === null) {
      throw new Error("MediaRecorder is not supported in this browser.");
    }
    this.chunks = [];
    this.mediaRecorder = mimeType
      ? new MediaRecorder(this.stream, { mimeType })
      : new MediaRecorder(this.stream);
    this.mediaRecorder.ondataavailable = (event: BlobEvent) => {
      if (event.data && event.data.size > 0) {
        this.chunks.push(event.data);
      }
    };
    this.mediaRecorder.onerror = () => {
      this.options.onError?.("Recording failed unexpectedly.");
      this.setState("idle");
    };
    this.mediaRecorder.onstop = () => {
      const type = this.mediaRecorder?.mimeType || mimeType || "audio/webm";
      const blob = new Blob(this.chunks, { type });
      const durationMs = Math.max(0, performance.now() - this.startedAtMs);
      if (this.take?.objectUrl) URL.revokeObjectURL(this.take.objectUrl);
      this.take = {
        blob,
        mimeType: type,
        durationMs,
        objectUrl: URL.createObjectURL(blob),
      };
      this.setState("stopped");
    };
    this.startedAtMs = performance.now();
    this.mediaRecorder.start(250);
    this.setState("recording");
    this.startMetronomeLoop();
  }

  private startMetronomeLoop(): void {
    this.stopMetronomeLoop();
    if (this.options.metronomeEnabled === false) return;
    const bpm = Math.max(20, Math.min(300, this.options.bpm ?? 120));
    const beatsPerBar = Math.max(1, this.options.beatsPerBar ?? 4);
    const msPerBeat = 60_000 / bpm;
    let beat = 0;
    this.clickMetronome(true);
    this.metronomeTimer = window.setInterval(() => {
      beat += 1;
      this.clickMetronome(beat % beatsPerBar === 0);
    }, msPerBeat);
  }

  private stopMetronomeLoop(): void {
    if (this.metronomeTimer !== null) {
      window.clearInterval(this.metronomeTimer);
      this.metronomeTimer = null;
    }
  }

  private clickMetronome(accent: boolean): void {
    if (!this.audioCtx) return;
    const ctx = this.audioCtx;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.value = accent ? 1200 : 800;
    gain.gain.value = 0.0001;
    osc.connect(gain);
    gain.connect(ctx.destination);
    const now = ctx.currentTime;
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(accent ? 0.08 : 0.045, now + 0.005);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.07);
    osc.start(now);
    osc.stop(now + 0.08);
  }

  private startLevelLoop(): void {
    this.stopLevelLoop();
    const tick = () => {
      if (this.analyser && this.timeDomain) {
        this.analyser.getByteTimeDomainData(this.timeDomain);
        let peak = 0;
        for (let i = 0; i < this.timeDomain.length; i += 1) {
          const centered = Math.abs((this.timeDomain[i] ?? 128) - 128) / 128;
          if (centered > peak) peak = centered;
        }
        // Plain field — never push every sample into Vue reactivity.
        this.peakPlain = peak;
        this.meterPainter?.draw(peak);
        const now = performance.now();
        if (now - this.levelPublishAt >= 80) {
          this.levelPublishAt = now;
          this.options.onLevel?.(peak);
        }
      }
      this.levelRaf = window.requestAnimationFrame(tick);
    };
    this.levelRaf = window.requestAnimationFrame(tick);
  }

  private stopLevelLoop(): void {
    if (this.levelRaf !== null) {
      window.cancelAnimationFrame(this.levelRaf);
      this.levelRaf = null;
    }
  }

  private setState(next: VocalRecorderState): void {
    this.state = next;
    this.options.onStateChange?.(next);
  }
}
