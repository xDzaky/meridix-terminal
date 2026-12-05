/**
 * MERIDIX Supabase REST Auth & Session Manager (Vanilla TypeScript, Zero Framework Bloat).
 * Reads public config from GET /api/v1/public/config and stores JWT session in localStorage.
 */

export interface PublicRuntimeConfig {
  supabase_url: string;
  supabase_anon_key: string;
  builder_wallet: string;
  builder_fee_tenths_bps_pro: number;
  builder_fee_tenths_bps_desk: number;
  builder_max_fee_rate: string;
  default_network: string;
}

export interface AuthSession {
  access_token: string;
  refresh_token: string;
  expires_at: number;
  email?: string;
}

const KEY_ACCESS = "meridix_access_token";
const KEY_REFRESH = "meridix_refresh_token";
const KEY_EXPIRES = "meridix_expires_at";

let _cachedPublicConfig: PublicRuntimeConfig | null = null;

export async function loadPublicConfig(): Promise<PublicRuntimeConfig> {
  if (_cachedPublicConfig) return _cachedPublicConfig;
  const resp = await fetch("/api/v1/public/config");
  if (!resp.ok) {
    throw new Error(`Failed to load public config (HTTP ${resp.status})`);
  }
  _cachedPublicConfig = (await resp.json()) as PublicRuntimeConfig;
  return _cachedPublicConfig;
}

export function saveAuthSession(data: {
  access_token?: string;
  refresh_token?: string;
  expires_in?: number;
  expires_at?: number;
}): AuthSession | null {
  const token = String(data.access_token || "").trim();
  if (!token) return null;
  const refresh = String(data.refresh_token || "").trim();
  const expiresAt =
    typeof data.expires_at === "number" && data.expires_at > 0
      ? data.expires_at
      : Math.floor(Date.now() / 1000) + Number(data.expires_in || 3600);
  try {
    window.localStorage.setItem(KEY_ACCESS, token);
    if (refresh) window.localStorage.setItem(KEY_REFRESH, refresh);
    window.localStorage.setItem(KEY_EXPIRES, String(expiresAt));
  } catch {
    // Ignore storage quota / private mode failures
  }
  return { access_token: token, refresh_token: refresh, expires_at: expiresAt };
}

export function getStoredSession(): AuthSession | null {
  try {
    const token = window.localStorage.getItem(KEY_ACCESS) || "";
    if (!token) return null;
    const refresh = window.localStorage.getItem(KEY_REFRESH) || "";
    const expiresAt = Number(window.localStorage.getItem(KEY_EXPIRES) || "0");
    return { access_token: token, refresh_token: refresh, expires_at: expiresAt };
  } catch {
    return null;
  }
}

export function clearStoredSession(): void {
  try {
    window.localStorage.removeItem(KEY_ACCESS);
    window.localStorage.removeItem(KEY_REFRESH);
    window.localStorage.removeItem(KEY_EXPIRES);
  } catch {
    // Ignore storage errors
  }
}

export function consumeOAuthCallbackHash(): boolean {
  const hash = window.location.hash || "";
  if (!hash.includes("access_token=")) return false;
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const accessToken = params.get("access_token") || "";
  const refreshToken = params.get("refresh_token") || "";
  const expiresIn = Number(params.get("expires_in") || "3600");
  if (!accessToken) return false;
  saveAuthSession({
    access_token: accessToken,
    refresh_token: refreshToken,
    expires_in: expiresIn,
  });
  try {
    window.history.replaceState({}, "", window.location.pathname + window.location.search);
  } catch {
    // Ignore history API issues
  }
  return true;
}

export async function registerWithEmail(email: string, password: string): Promise<{ session: AuthSession | null; needsConfirmation: boolean }> {
  const cfg = await loadPublicConfig();
  if (!cfg.supabase_url || !cfg.supabase_anon_key) {
    throw new Error("Supabase Auth is not configured on this server.");
  }
  const resp = await fetch(`${cfg.supabase_url}/auth/v1/signup`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      apikey: cfg.supabase_anon_key,
    },
    body: JSON.stringify({ email: email.trim(), password }),
  });
  const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
  if (!resp.ok) {
    throw new Error(String(body.msg || body.error_description || body.error || `Signup failed (HTTP ${resp.status})`));
  }
  const token = String(body.access_token || "");
  if (token) {
    const sess = saveAuthSession({
      access_token: token,
      refresh_token: String(body.refresh_token || ""),
      expires_in: Number(body.expires_in || 3600),
    });
    return { session: sess, needsConfirmation: false };
  }
  return { session: null, needsConfirmation: true };
}

export async function loginWithEmail(email: string, password: string): Promise<AuthSession> {
  const cfg = await loadPublicConfig();
  if (!cfg.supabase_url || !cfg.supabase_anon_key) {
    throw new Error("Supabase Auth is not configured on this server.");
  }
  const resp = await fetch(`${cfg.supabase_url}/auth/v1/token?grant_type=password`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      apikey: cfg.supabase_anon_key,
    },
    body: JSON.stringify({ email: email.trim(), password }),
  });
  const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
  if (!resp.ok) {
    throw new Error(String(body.error_description || body.msg || body.error || `Sign in failed (HTTP ${resp.status})`));
  }
  const sess = saveAuthSession({
    access_token: String(body.access_token || ""),
    refresh_token: String(body.refresh_token || ""),
    expires_in: Number(body.expires_in || 3600),
  });
  if (!sess) throw new Error("No access token returned by Supabase Auth.");
  return sess;
}

export async function loginWithGoogle(): Promise<void> {
  const cfg = await loadPublicConfig();
  if (!cfg.supabase_url) {
    throw new Error("Supabase Auth URL is not configured.");
  }
  const redirectTo = encodeURIComponent(`${window.location.origin}/app`);
  window.location.href = `${cfg.supabase_url}/auth/v1/authorize?provider=google&redirect_to=${redirectTo}`;
}

export async function refreshAuthSession(): Promise<AuthSession | null> {
  const current = getStoredSession();
  if (!current || !current.refresh_token) return null;
  try {
    const cfg = await loadPublicConfig();
    if (!cfg.supabase_url || !cfg.supabase_anon_key) return null;
    const resp = await fetch(`${cfg.supabase_url}/auth/v1/token?grant_type=refresh_token`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        apikey: cfg.supabase_anon_key,
      },
      body: JSON.stringify({ refresh_token: current.refresh_token }),
    });
    if (!resp.ok) {
      clearStoredSession();
      return null;
    }
    const body = (await resp.json()) as Record<string, unknown>;
    return saveAuthSession({
      access_token: String(body.access_token || ""),
      refresh_token: String(body.refresh_token || current.refresh_token),
      expires_in: Number(body.expires_in || 3600),
    });
  } catch {
    return null;
  }
}

export async function logoutSession(): Promise<void> {
  const current = getStoredSession();
  clearStoredSession();
  if (!current?.access_token) return;
  try {
    const cfg = await loadPublicConfig();
    if (cfg.supabase_url && cfg.supabase_anon_key) {
      await fetch(`${cfg.supabase_url}/auth/v1/logout`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${current.access_token}`,
          apikey: cfg.supabase_anon_key,
        },
      });
    }
  } catch {
    // Best-effort remote logout
  }
}

export async function ensureFreshAccessToken(): Promise<string | null> {
  const sess = getStoredSession();
  if (!sess) return null;
  const nowSec = Math.floor(Date.now() / 1000);
  if (sess.expires_at > 0 && sess.expires_at - nowSec < 60 && sess.refresh_token) {
    const refreshed = await refreshAuthSession();
    return refreshed ? refreshed.access_token : null;
  }
  return sess.access_token;
}
