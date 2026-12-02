<script setup lang="ts">
import WaveSurfer from "wavesurfer.js";
import { onMounted, onUnmounted, ref, watch } from "vue";

const props = defineProps<{
  audioUrl: string | null;
}>();

const containerRef = ref<HTMLDivElement | null>(null);
let wavesurfer: WaveSurfer | null = null;

function mountWaveform(): void {
  wavesurfer?.destroy();
  wavesurfer = null;

  if (!containerRef.value || !props.audioUrl) {
    return;
  }
  if (!/^(https?:|blob:|data:)/.test(props.audioUrl)) {
    return;
  }

  wavesurfer = WaveSurfer.create({
    container: containerRef.value,
    waveColor: "#38bdf8",
    progressColor: "#14b8a6",
    cursorColor: "#f8fafc",
    height: 64,
    barWidth: 2,
    barGap: 1,
    interact: false,
  });
  void wavesurfer.load(props.audioUrl);
}

onMounted(mountWaveform);
watch(() => props.audioUrl, mountWaveform);
onUnmounted(() => {
  wavesurfer?.destroy();
  wavesurfer = null;
});
</script>

<template>
  <div class="waveform-box">
    <div v-if="audioUrl && /^(https?:|blob:|data:)/.test(audioUrl)" ref="containerRef" />
    <p v-else class="muted">
      Attach a local audio file (WAV/MP3/OGG) or HTTPS URL to preview its waveform.
    </p>
  </div>
</template>

<style scoped>
.waveform-box {
  padding: 0.75rem;
  border: 1px solid #242936;
  border-radius: 8px;
  background: #0c0f16;
  min-height: 82px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
</style>
