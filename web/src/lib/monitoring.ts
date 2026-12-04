import type { App } from "vue";

const SECRET_PATTERNS: Array<[RegExp, string]> = [
  [/(access_token|refresh_token|provider_token|code|token)=([^&#\s]+)/gi, "$1=[REDACTED]"],
  [/(bearer\s+)[A-Za-z0-9._~+/=-]+/gi, "$1[REDACTED]"],
  [/eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*/g, "[REDACTED_JWT]"],
];

export function scrubSecrets(value: string): string {
  return SECRET_PATTERNS.reduce(
    (acc, [pattern, replacement]) => acc.replace(pattern, replacement),
    value,
  );
}

function scrubDeep<T>(value: T, depth = 0): T {
  if (depth > 6 || value === null || value === undefined) {
    return value;
  }
  if (typeof value === "string") {
    return scrubSecrets(value) as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => scrubDeep(item, depth + 1)) as T;
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = /^(authorization|cookie|apikey)$/i.test(key)
        ? "[REDACTED]"
        : scrubDeep(item, depth + 1);
    }
    return out as T;
  }
  return value;
}

/** Initialise Sentry only when VITE_SENTRY_DSN is set; the SDK chunk is never loaded otherwise. */
export async function initMonitoring(app: App, dsn: string | undefined): Promise<boolean> {
  const trimmed = dsn?.trim();
  if (!trimmed) {
    return false;
  }
  const Sentry = await import("@sentry/vue");
  Sentry.init({
    app,
    dsn: trimmed,
    environment: import.meta.env.MODE,
    sendDefaultPii: false,
    tracesSampleRate: 0,
    beforeSend(event) {
      return scrubDeep(event);
    },
    beforeBreadcrumb(breadcrumb) {
      return scrubDeep(breadcrumb);
    },
  });
  return true;
}
