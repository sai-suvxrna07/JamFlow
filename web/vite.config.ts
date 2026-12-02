import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [vue()],
  envDir: "..",
  server: {
    port: Number(process.env.WEB_PORT) || 5173,
  },
});
