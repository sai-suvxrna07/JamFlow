import { createPinia } from "pinia";
import { createApp } from "vue";

import App from "./App.vue";
import { initMonitoring } from "./lib/monitoring";
import "./style.css";

const app = createApp(App);
app.use(createPinia());

initMonitoring(app, import.meta.env.VITE_SENTRY_DSN)
  .catch(() => false)
  .finally(() => app.mount("#app"));
