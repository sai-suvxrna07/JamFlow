/* global sampleRate */
// AudioWorkletProcessor emitting throttled (~30 Hz) stereo Peak & RMS readings via MessagePort.
class MusicoMeterProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._peakL = 0;
    this._peakR = 0;
    this._sumSqL = 0;
    this._sumSqR = 0;
    this._samples = 0;
    this._framesPerReport = Math.max(256, Math.round(sampleRate / 30));
  }

  process(inputs) {
    const input = inputs[0];
    if (input && input.length > 0) {
      const chL = input[0];
      const chR = input.length > 1 ? input[1] : chL;
      const len = chL.length;
      for (let i = 0; i < len; i++) {
        const l = chL[i];
        const r = chR[i];
        const absL = Math.abs(l);
        const absR = Math.abs(r);
        if (absL > this._peakL) this._peakL = absL;
        if (absR > this._peakR) this._peakR = absR;
        this._sumSqL += l * l;
        this._sumSqR += r * r;
      }
      this._samples += len;
    } else {
      this._samples += 128;
    }

    if (this._samples >= this._framesPerReport) {
      const rmsL = Math.sqrt(this._sumSqL / Math.max(1, this._samples));
      const rmsR = Math.sqrt(this._sumSqR / Math.max(1, this._samples));
      this.port.postMessage({
        peakL: this._peakL,
        peakR: this._peakR,
        rmsL,
        rmsR,
      });
      this._peakL = 0;
      this._peakR = 0;
      this._sumSqL = 0;
      this._sumSqR = 0;
      this._samples = 0;
    }

    return true;
  }
}

registerProcessor("musico-meter-processor", MusicoMeterProcessor);
