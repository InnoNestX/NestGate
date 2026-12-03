// Bindings, vars and secrets the Worker reads (see wrangler.example.jsonc and README "worker mode").

export interface Env {
  // vars
  ROOT_DOMAIN: string;
  BRAND: string;
  UI_MODE?: string; // "openwebui" (default) or "builtin"
  OWU_ORIGIN?: string; // tunnel hostname of the gate in front of Open WebUI
  OWU_ADMINS?: string; // comma-separated Worker usernames that become Open WebUI admins ("*" = everyone)
  OWU_EMAIL_DOMAIN?: string;
  ORIGIN?: string; // "builtin" mode only: OpenAI-compatible engine that /v1/* is proxied to
  SCHEME?: string; // local development only ("http"); defaults to "https"
  PORT?: string; // local development only
  // secrets
  USERS_JSON?: string; // {username: {pw_hash, pw_salt, totp_secret, email?}}
  COOKIE_SECRET: string;
  UPSTREAM_SECRET?: string; // = GATE_SECRET on the Mac
  // bindings
  RL: KVNamespace; // rate limiting, TOTP replay protection, single-session ids
  FILES: KVNamespace; // "builtin" mode per-user files
  ASSETS: Fetcher; // bundled client libraries under /_static/
}

export interface UserRecord {
  pw_hash: string;
  pw_salt: string;
  totp_secret: string;
  email?: string;
}

export type Users = Record<string, UserRecord>;
