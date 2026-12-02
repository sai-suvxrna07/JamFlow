export type ParsedMidiEvent =
  | {
      type: "noteon";
      channel: number;
      note: number;
      velocity: number; // normalized 0..1
      rawVelocity: number; // 0..127
    }
  | {
      type: "noteoff";
      channel: number;
      note: number;
      velocity: number;
    }
  | {
      type: "cc";
      channel: number;
      controller: number;
      value: number; // normalized 0..1
      rawValue: number; // 0..127
    };

export interface MidiParseResult {
  event: ParsedMidiEvent | null;
  nextRunningStatus: number | null;
}

/**
 * Pure-TS MIDI 1.0 channel voice message parser supporting:
 * - Note On (0x90..0x9F), treating velocity === 0 as Note Off
 * - Note Off (0x80..0x8F)
 * - Control Change (0xB0..0xBF)
 * - Running Status (when data[0] < 0x80, reuses prior channel status byte)
 */
export function parseMidiMessage(
  data: Uint8Array | number[],
  runningStatus: number | null = null,
): MidiParseResult {
  if (!data || data.length === 0) {
    return { event: null, nextRunningStatus: runningStatus };
  }

  const firstByte = data[0] & 0xff;
  // System real-time messages (0xF8..0xFF) do not affect running status
  if (firstByte >= 0xf8) {
    return { event: null, nextRunningStatus: runningStatus };
  }
  // System common messages (0xF0..0xF7) clear running status
  if (firstByte >= 0xf0) {
    return { event: null, nextRunningStatus: null };
  }

  let status: number;
  let dataOffset: number;
  let nextStatus: number | null;

  if (firstByte >= 0x80) {
    status = firstByte;
    dataOffset = 1;
    nextStatus = status;
  } else if (runningStatus !== null && runningStatus >= 0x80 && runningStatus < 0xf0) {
    status = runningStatus;
    dataOffset = 0;
    nextStatus = runningStatus;
  } else {
    return { event: null, nextRunningStatus: null };
  }

  const command = status & 0xf0;
  const channel = status & 0x0f;

  if (command === 0x90 || command === 0x80) {
    if (data.length < dataOffset + 2) {
      return { event: null, nextRunningStatus: nextStatus };
    }
    const note = data[dataOffset] & 0x7f;
    const rawVelocity = data[dataOffset + 1] & 0x7f;
    if (command === 0x80 || rawVelocity === 0) {
      return {
        event: {
          type: "noteoff",
          channel,
          note,
          velocity: rawVelocity / 127,
        },
        nextRunningStatus: nextStatus,
      };
    }
    return {
      event: {
        type: "noteon",
        channel,
        note,
        velocity: Math.max(0.05, rawVelocity / 127),
        rawVelocity,
      },
      nextRunningStatus: nextStatus,
    };
  }

  if (command === 0xb0) {
    if (data.length < dataOffset + 2) {
      return { event: null, nextRunningStatus: nextStatus };
    }
    const controller = data[dataOffset] & 0x7f;
    const rawValue = data[dataOffset + 1] & 0x7f;
    return {
      event: {
        type: "cc",
        channel,
        controller,
        value: rawValue / 127,
        rawValue,
      },
      nextRunningStatus: nextStatus,
    };
  }

  return { event: null, nextRunningStatus: nextStatus };
}

export interface MidiInputDeviceInfo {
  id: string;
  name: string;
  manufacturer: string;
}

export function isWebMidiSupported(): boolean {
  return (
    typeof navigator !== "undefined" &&
    typeof (navigator as Navigator & { requestMIDIAccess?: unknown }).requestMIDIAccess ===
      "function"
  );
}

interface MidiPortLike {
  id: string;
  name?: string | null;
  manufacturer?: string | null;
  onmidimessage: ((event: { data: Uint8Array | null }) => void) | null;
}

interface MidiAccessLike {
  inputs: ReadonlyMap<string, MidiPortLike>;
  onstatechange: (() => void) | null;
}

export interface WebMidiCallbacks {
  onEvent: (event: ParsedMidiEvent) => void;
  onDevicesChange?: (devices: MidiInputDeviceInfo[]) => void;
}

/**
 * Optional browser Web MIDI API controller.
 * Gracefully degrades to a no-op when navigator.requestMIDIAccess is unavailable.
 */
export class WebMidiController {
  private access: MidiAccessLike | null = null;
  private selectedInputId: string | null = null;
  private runningStatus: number | null = null;
  private callbacks: WebMidiCallbacks | null = null;

  async connect(callbacks: WebMidiCallbacks): Promise<{
    supported: boolean;
    devices: MidiInputDeviceInfo[];
    error: string | null;
  }> {
    this.callbacks = callbacks;
    if (!isWebMidiSupported()) {
      return { supported: false, devices: [], error: null };
    }

    try {
      const nav = navigator as unknown as {
        requestMIDIAccess: (opts?: { sysex?: boolean }) => Promise<MidiAccessLike>;
      };
      const access = await nav.requestMIDIAccess({ sysex: false });
      this.access = access;
      access.onstatechange = () => {
        const list = this.listInputs();
        this.callbacks?.onDevicesChange?.(list);
      };
      const devices = this.listInputs();
      if (devices.length > 0 && !this.selectedInputId) {
        this.selectInput(devices[0].id);
      }
      return { supported: true, devices, error: null };
    } catch (err) {
      return {
        supported: true,
        devices: [],
        error: err instanceof Error ? err.message : "MIDI access denied.",
      };
    }
  }

  listInputs(): MidiInputDeviceInfo[] {
    if (!this.access) return [];
    const result: MidiInputDeviceInfo[] = [];
    for (const port of this.access.inputs.values()) {
      result.push({
        id: port.id,
        name: port.name?.trim() || `MIDI Input ${result.length + 1}`,
        manufacturer: port.manufacturer?.trim() || "",
      });
    }
    return result;
  }

  selectInput(deviceId: string | null): void {
    if (!this.access) {
      this.selectedInputId = deviceId;
      return;
    }
    // Detach previous listeners
    for (const port of this.access.inputs.values()) {
      port.onmidimessage = null;
    }
    this.selectedInputId = deviceId;
    this.runningStatus = null;

    if (!deviceId) return;
    const target = this.access.inputs.get(deviceId);
    if (!target) return;

    target.onmidimessage = (msg) => {
      if (!msg.data) return;
      const parsed = parseMidiMessage(msg.data, this.runningStatus);
      this.runningStatus = parsed.nextRunningStatus;
      if (parsed.event) {
        this.callbacks?.onEvent(parsed.event);
      }
    };
  }

  getSelectedInputId(): string | null {
    return this.selectedInputId;
  }

  dispose(): void {
    if (this.access) {
      for (const port of this.access.inputs.values()) {
        port.onmidimessage = null;
      }
      this.access.onstatechange = null;
    }
    this.access = null;
    this.selectedInputId = null;
    this.runningStatus = null;
    this.callbacks = null;
  }
}

export const webMidiController = new WebMidiController();
