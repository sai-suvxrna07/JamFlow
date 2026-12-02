export interface StereoMeterReading {
  peakL: number;
  peakR: number;
  rmsL: number;
  rmsR: number;
}

export const SILENT_METER: StereoMeterReading = {
  peakL: 0,
  peakR: 0,
  rmsL: 0,
  rmsR: 0,
};

export function linearToMeterNorm(linear: number): number {
  if (!Number.isFinite(linear) || linear <= 0.0001) return 0;
  const db = 20 * Math.log10(linear);
  // Map -60 dB .. +3 dB into 0..1
  return Math.max(0, Math.min(1, (db + 60) / 63));
}

export function computeBufferPeakRms(samples: Float32Array): { peak: number; rms: number } {
  let peak = 0;
  let sumSq = 0;
  for (let i = 0; i < samples.length; i++) {
    const v = samples[i] ?? 0;
    const abs = Math.abs(v);
    if (abs > peak) peak = abs;
    sumSq += v * v;
  }
  const rms = samples.length > 0 ? Math.sqrt(sumSq / samples.length) : 0;
  return { peak, rms };
}

let workletRegistrationPromise: Promise<boolean> | null = null;

export async function ensureMeterWorkletLoaded(
  rawContext: BaseAudioContext | null | undefined,
): Promise<boolean> {
  if (!rawContext || !("audioWorklet" in rawContext) || !rawContext.audioWorklet) {
    return false;
  }
  if (!workletRegistrationPromise) {
    workletRegistrationPromise = rawContext.audioWorklet
      .addModule("/worklets/meter-processor.js")
      .then(() => true)
      .catch(() => false);
  }
  return workletRegistrationPromise;
}

/**
 * Attaches an AudioWorklet stereo meter node (preferred) or falls back cleanly
 * to a dual-channel AnalyserNode when AudioWorklet is unavailable.
 */
export class StereoMeterTap {
  private reading: StereoMeterReading = { ...SILENT_METER };
  private mode: "worklet" | "analyser" | "none" = "none";
  private workletNode: AudioWorkletNode | null = null;
  private splitter: ChannelSplitterNode | null = null;
  private analyserL: AnalyserNode | null = null;
  private analyserR: AnalyserNode | null = null;
  private bufL: Float32Array<ArrayBuffer> | null = null;
  private bufR: Float32Array<ArrayBuffer> | null = null;
  private disposed = false;

  attach(rawContext: BaseAudioContext | null | undefined, sourceNode: AudioNode | null): void {
    this.dispose();
    this.disposed = false;
    if (!rawContext || !sourceNode) return;

    // Immediately attach lightweight AnalyserNode fallback so metering works right away
    this.attachAnalyserFallback(rawContext, sourceNode);

    // Upgrade asynchronously to AudioWorkletProcessor if supported
    void ensureMeterWorkletLoaded(rawContext).then((loaded) => {
      if (!loaded || this.disposed) return;
      try {
        const node = new AudioWorkletNode(rawContext, "musico-meter-processor", {
          numberOfInputs: 1,
          numberOfOutputs: 0,
          channelCount: 2,
        });
        node.port.onmessage = (event: MessageEvent<StereoMeterReading>) => {
          if (event.data) {
            this.reading = event.data;
          }
        };
        sourceNode.connect(node);
        this.workletNode = node;
        this.mode = "worklet";
      } catch {
        // Keep AnalyserNode fallback active
      }
    });
  }

  private attachAnalyserFallback(rawContext: BaseAudioContext, sourceNode: AudioNode): void {
    try {
      const splitter = rawContext.createChannelSplitter(2);
      const aL = rawContext.createAnalyser();
      const aR = rawContext.createAnalyser();
      aL.fftSize = 256;
      aR.fftSize = 256;
      sourceNode.connect(splitter);
      splitter.connect(aL, 0);
      splitter.connect(aR, 1);
      this.splitter = splitter;
      this.analyserL = aL;
      this.analyserR = aR;
      this.bufL = new Float32Array(new ArrayBuffer(aL.fftSize * 4));
      this.bufR = new Float32Array(new ArrayBuffer(aR.fftSize * 4));
      this.mode = "analyser";
    } catch {
      this.mode = "none";
    }
  }

  getMode(): "worklet" | "analyser" | "none" {
    return this.mode;
  }

  read(): StereoMeterReading {
    if (this.mode === "worklet") {
      return this.reading;
    }
    if (this.mode === "analyser" && this.analyserL && this.analyserR && this.bufL && this.bufR) {
      this.analyserL.getFloatTimeDomainData(this.bufL);
      this.analyserR.getFloatTimeDomainData(this.bufR);
      const l = computeBufferPeakRms(this.bufL);
      const r = computeBufferPeakRms(this.bufR);
      this.reading = {
        peakL: l.peak,
        peakR: r.peak,
        rmsL: l.rms,
        rmsR: r.rms,
      };
      return this.reading;
    }
    return SILENT_METER;
  }

  resetToSilence(): void {
    this.reading = { ...SILENT_METER };
  }

  dispose(): void {
    this.disposed = true;
    try {
      this.workletNode?.disconnect();
    } catch {
      // ignore
    }
    try {
      this.splitter?.disconnect();
      this.analyserL?.disconnect();
      this.analyserR?.disconnect();
    } catch {
      // ignore
    }
    this.workletNode = null;
    this.splitter = null;
    this.analyserL = null;
    this.analyserR = null;
    this.mode = "none";
    this.reading = { ...SILENT_METER };
  }
}
