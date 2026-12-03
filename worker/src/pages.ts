// Page templates for the public site (www). All visible text is English.

export function escapeHtml(s: unknown): string {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" } as Record<string, string>)[c]);
}

export const BASE_CSS = String.raw`
:root{--bg:#f6f7fb;--bg2:#ffffff;--fg:#0f172a;--muted:#5b6478;--line:#e3e7f0;--accent:#4f46e5;--accent2:#7c3aed;--accent-fg:#fff;--card:#ffffff;--shadow:0 10px 30px rgba(15,23,42,.08);--ok:#16a34a;--bad:#dc2626;--badbg:#fef2f2;--badline:#fecaca}
@media (prefers-color-scheme:dark){:root{--bg:#0b1020;--bg2:#0f1630;--fg:#e8ecf8;--muted:#98a2bd;--line:#1f2a4a;--accent:#7c83ff;--accent2:#a78bfa;--accent-fg:#0b1020;--card:#121a38;--shadow:0 10px 30px rgba(0,0,0,.45);--ok:#4ade80;--bad:#f87171;--badbg:#2a1216;--badline:#5b1d25}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",Roboto,"Helvetica Neue",Arial,sans-serif;line-height:1.55;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
.wrap{max-width:1120px;margin:0 auto;padding:0 24px}
.brand{display:inline-flex;align-items:center;gap:10px;font-weight:700;font-size:18px;letter-spacing:-.01em}
.brand svg{width:30px;height:30px;display:block}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:10px 18px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--fg);font:inherit;font-weight:600;font-size:14px;cursor:pointer;transition:transform .08s,box-shadow .15s,background .15s}
.btn:hover{box-shadow:var(--shadow)}.btn:active{transform:translateY(1px)}
.btn.primary{background:linear-gradient(135deg,var(--accent),var(--accent2));border-color:transparent;color:#fff}
.btn.lg{padding:13px 24px;font-size:15px;border-radius:12px}
header.top{position:sticky;top:0;z-index:20;backdrop-filter:saturate(180%) blur(12px);background:color-mix(in srgb,var(--bg) 80%,transparent);border-bottom:1px solid var(--line)}
header.top .wrap{display:flex;align-items:center;height:64px;gap:28px}
nav.main{display:flex;gap:22px;margin-left:12px;color:var(--muted);font-size:14px;font-weight:500}
nav.main a:hover{color:var(--fg)}
.spacer{flex:1}
.hero{padding:84px 0 56px;background:radial-gradient(900px 400px at 75% -10%,color-mix(in srgb,var(--accent) 22%,transparent),transparent),radial-gradient(700px 360px at 5% 0%,color-mix(in srgb,var(--accent2) 16%,transparent),transparent)}
.hero .grid{display:grid;grid-template-columns:1.05fr .95fr;gap:48px;align-items:center}
.eyebrow{display:inline-block;padding:5px 12px;border-radius:999px;border:1px solid var(--line);background:var(--card);font-size:12px;font-weight:600;color:var(--muted);margin-bottom:18px}
h1.hl{font-size:clamp(34px,5vw,56px);line-height:1.06;letter-spacing:-.03em;margin:0 0 18px}
.lead{font-size:18px;color:var(--muted);max-width:560px;margin:0 0 28px}
.cta{display:flex;gap:12px;flex-wrap:wrap}
.mock{background:var(--card);border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow);padding:18px}
.mock .bar{display:flex;gap:6px;margin-bottom:14px}.mock .bar i{width:10px;height:10px;border-radius:50%;background:var(--line);display:block}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px}
.kpi{border:1px solid var(--line);border-radius:12px;padding:10px 12px}.kpi b{display:block;font-size:20px}.kpi span{font-size:11px;color:var(--muted)}
.chart{display:flex;align-items:flex-end;gap:8px;height:130px;padding:10px;border:1px solid var(--line);border-radius:12px}
.chart i{flex:1;border-radius:6px 6px 2px 2px;background:linear-gradient(180deg,var(--accent),var(--accent2));display:block;opacity:.9}
.chart i:nth-child(1){height:35%}.chart i:nth-child(2){height:55%}.chart i:nth-child(3){height:42%}.chart i:nth-child(4){height:70%}.chart i:nth-child(5){height:60%}.chart i:nth-child(6){height:88%}.chart i:nth-child(7){height:76%}
.logos{display:flex;gap:34px;flex-wrap:wrap;justify-content:center;color:var(--muted);font-weight:700;letter-spacing:.08em;font-size:13px;padding:26px 0;opacity:.8}
section.sec{padding:76px 0}
section.alt{background:var(--bg2);border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.sec h2{font-size:clamp(26px,3.4vw,38px);letter-spacing:-.02em;margin:0 0 12px;text-align:center}
.sec p.sub{text-align:center;color:var(--muted);max-width:640px;margin:0 auto 44px}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:24px}
.card .ic{width:40px;height:40px;border-radius:10px;display:grid;place-items:center;background:color-mix(in srgb,var(--accent) 14%,transparent);color:var(--accent);margin-bottom:14px;font-weight:700}
.card h3{margin:0 0 6px;font-size:17px}.card p{margin:0;color:var(--muted);font-size:14.5px}
.price{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;align-items:stretch}
.plan{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);border-radius:18px;padding:28px}
.plan.hot{border-color:var(--accent);box-shadow:var(--shadow)}
.plan h3{margin:0;font-size:18px}.plan .amt{font-size:38px;font-weight:800;letter-spacing:-.03em;margin:12px 0 2px}.plan .amt small{font-size:14px;font-weight:500;color:var(--muted)}
.plan ul{list-style:none;padding:0;margin:18px 0 24px;color:var(--muted);font-size:14.5px;flex:1}.plan li{padding:6px 0 6px 24px;position:relative}.plan li:before{content:"";position:absolute;left:0;top:13px;width:12px;height:7px;border-left:2px solid var(--ok);border-bottom:2px solid var(--ok);transform:rotate(-45deg)}
.faq{max-width:760px;margin:0 auto}
details{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 20px;margin-bottom:10px}
summary{cursor:pointer;font-weight:600}details p{margin:10px 0 0;color:var(--muted);font-size:14.5px}
footer.foot{padding:44px 0;border-top:1px solid var(--line);color:var(--muted);font-size:14px}
footer.foot .wrap{display:flex;gap:24px;flex-wrap:wrap;align-items:center;justify-content:space-between}
footer.foot nav{display:flex;gap:18px}
.center{min-height:100vh;display:grid;place-items:center;padding:24px;background:radial-gradient(800px 380px at 80% -10%,color-mix(in srgb,var(--accent) 20%,transparent),transparent),radial-gradient(600px 320px at 0% 100%,color-mix(in srgb,var(--accent2) 14%,transparent),transparent)}
.auth{width:100%;max-width:410px}
.auth .brand{margin-bottom:22px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:30px;box-shadow:var(--shadow)}
.panel h1{font-size:22px;margin:0 0 4px;letter-spacing:-.01em}.panel p.sub{margin:0 0 20px;color:var(--muted);font-size:14.5px}
.steps{display:flex;gap:6px;margin-bottom:18px}.steps i{height:4px;flex:1;border-radius:4px;background:var(--line);display:block}.steps i.on{background:linear-gradient(90deg,var(--accent),var(--accent2))}
label{display:block;font-size:13px;font-weight:600;margin:14px 0 6px}
input.f{width:100%;padding:12px 14px;border-radius:10px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;outline:none}
input.f:focus{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 25%,transparent)}
input.code{letter-spacing:.6em;text-align:center;font-size:22px;font-weight:700}
.panel .btn{width:100%;margin-top:22px}
.err{margin-top:16px;padding:10px 12px;border-radius:10px;background:var(--badbg);border:1px solid var(--badline);color:var(--bad);font-size:14px}
.alt-link{display:block;text-align:center;margin-top:16px;font-size:13.5px;color:var(--muted)}.alt-link:hover{color:var(--fg)}
.fine{text-align:center;color:var(--muted);font-size:12.5px;margin-top:18px}
@media (max-width:860px){.hero .grid,.cards,.price{grid-template-columns:1fr}nav.main{display:none}.hero{padding:48px 0 32px}}
`;

const LOGO = (brand: string): string => `<svg viewBox="0 0 32 32" role="img" aria-label="${escapeHtml(brand)} logo"><rect width="32" height="32" rx="8" fill="#4f46e5"/><path d="M9 22V10M16 22V10M23 22V10M6.5 14.5h19M6.5 18.5h19" stroke="#fff" stroke-width="2" stroke-linecap="round" fill="none"/></svg>`;

const FAVICON = `<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%234f46e5'/%3E%3Cpath d='M9 22V10M16 22V10M23 22V10M6.5 14.5h19M6.5 18.5h19' stroke='white' stroke-width='2' stroke-linecap='round' fill='none'/%3E%3C/svg%3E">`;

export interface ShellOptions {
  title: string;
  body: string;
  nonce: string;
  css?: string;
  extraHead?: string;
  lang?: string;
}

export function shell({ title, body, nonce, css = BASE_CSS, extraHead = "", lang = "en" }: ShellOptions): string {
  return `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><meta name="color-scheme" content="light dark"><title>${escapeHtml(title)}</title>${FAVICON}<style>${css}</style>${extraHead}</head><body>${body}</body></html>`;
}

export function homePage(brand: string, nonce: string): string {
  const b = escapeHtml(brand);
  const body = `
<header class="top"><div class="wrap">
  <a class="brand" href="/" aria-label="${b} home">${LOGO(brand)}<span>${b}</span></a>
  <nav class="main" aria-label="Primary"><a href="#features">Features</a><a href="#how">How it works</a><a href="#pricing">Pricing</a><a href="#faq">FAQ</a></nav>
  <span class="spacer"></span>
  <a class="btn primary" href="/login">Sign in</a>
</div></header>
<main>
<section class="hero"><div class="wrap grid">
  <div>
    <span class="eyebrow">Workflow intelligence for operations teams</span>
    <h1 class="hl">See your operations clearly. Act on them faster.</h1>
    <p class="lead">${b} brings your teams, data sources and recurring processes into one calm workspace, with dashboards, scheduled reports and automations that keep everyone aligned.</p>
    <div class="cta"><a class="btn primary lg" href="/login">Sign in to your workspace</a><a class="btn lg" href="#features">Explore features</a></div>
  </div>
  <div class="mock" aria-hidden="true">
    <div class="bar"><i></i><i></i><i></i></div>
    <div class="kpis"><div class="kpi"><b>98.4%</b><span>On-time runs</span></div><div class="kpi"><b>1,284</b><span>Tasks closed</span></div><div class="kpi"><b>12 min</b><span>Median cycle</span></div></div>
    <div class="chart"><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
  </div>
</div></section>

<section class="sec" id="features"><div class="wrap">
  <h2>Everything your team needs to stay in sync</h2>
  <p class="sub">A focused toolkit for planning, tracking and reporting, designed to be adopted in an afternoon.</p>
  <div class="cards">
    <div class="card"><div class="ic">01</div><h3>Unified dashboards</h3><p>Combine metrics from multiple sources into shareable views that update on a schedule you control.</p></div>
    <div class="card"><div class="ic">02</div><h3>Workflow automation</h3><p>Turn repeatable steps into visual workflows with approvals, reminders and hand-offs built in.</p></div>
    <div class="card"><div class="ic">03</div><h3>Data connectors</h3><p>Bring in spreadsheets, databases and common business tools without writing glue code.</p></div>
    <div class="card"><div class="ic">04</div><h3>Role-based access</h3><p>Grant the right people the right level of visibility with workspace-level permissions.</p></div>
    <div class="card"><div class="ic">05</div><h3>Audit trails</h3><p>Every change is recorded with who, what and when, so reviews and handovers stay simple.</p></div>
    <div class="card"><div class="ic">06</div><h3>Scheduled reports</h3><p>Deliver weekly summaries to stakeholders automatically and keep everyone on the same page.</p></div>
  </div>
</div></section>

<section class="sec alt" id="how"><div class="wrap">
  <h2>From scattered to structured in three steps</h2>
  <p class="sub">Start small, then grow the workspace as your team does.</p>
  <div class="cards">
    <div class="card"><div class="ic">1</div><h3>Connect</h3><p>Link your sources and invite your teammates.</p></div>
    <div class="card"><div class="ic">2</div><h3>Map your process</h3><p>Describe how work moves and let the workspace track it.</p></div>
    <div class="card"><div class="ic">3</div><h3>Review and improve</h3><p>Use live dashboards and reports to find friction and fix it.</p></div>
  </div>
</div></section>

<section class="sec" id="pricing"><div class="wrap">
  <h2>Simple plans that scale with you</h2>
  <p class="sub">Indicative pricing for illustration. Existing members can sign in to access their workspace.</p>
  <div class="price">
    <div class="plan"><h3>Starter</h3><div class="amt">$0<small> / month</small></div><span style="color:var(--muted);font-size:14px">For individuals exploring the basics</span>
      <ul><li>1 workspace</li><li>Basic dashboards</li><li>Community support</li></ul><a class="btn" href="/login">Sign in</a></div>
    <div class="plan hot"><h3>Team</h3><div class="amt">$29<small> / seat / month</small></div><span style="color:var(--muted);font-size:14px">For growing teams that need automation</span>
      <ul><li>Unlimited workspaces</li><li>Workflow automation</li><li>Scheduled reports</li><li>Priority support</li></ul><a class="btn primary" href="/login">Sign in</a></div>
    <div class="plan"><h3>Enterprise</h3><div class="amt">Custom</div><span style="color:var(--muted);font-size:14px">For organizations with advanced needs</span>
      <ul><li>Single sign-on</li><li>Extended audit history</li><li>Dedicated success manager</li></ul><a class="btn" href="#faq">Contact sales</a></div>
  </div>
</div></section>

<section class="sec alt" id="faq"><div class="wrap">
  <h2>Frequently asked questions</h2>
  <p class="sub">Can't find what you need? Your account manager can help.</p>
  <div class="faq">
    <details><summary>How do I get access?</summary><p>Access is provided by invitation. If your organization already uses ${b}, use the Sign in button and enter your credentials.</p></details>
    <details><summary>Is two-step verification supported?</summary><p>Yes. Every account is protected with a password and a one-time verification code from an authenticator app.</p></details>
    <details><summary>Where is my data stored?</summary><p>Workspace data is encrypted in transit and stored with strict access controls.</p></details>
    <details><summary>Can I export my reports?</summary><p>Reports can be exported on a schedule or on demand in common formats.</p></details>
  </div>
</div></section>
</main>
<footer class="foot"><div class="wrap">
  <a class="brand" href="/">${LOGO(brand)}<span>${b}</span></a>
  <nav aria-label="Footer"><a href="#features">Features</a><a href="#pricing">Pricing</a><a href="#faq">FAQ</a><a href="/login">Sign in</a></nav>
  <span>&copy; 2026 ${b} Systems, Inc. All rights reserved.</span>
</div></footer>`;
  return shell({ title: `${brand} | Workflow intelligence for operations teams`, body, nonce });
}

function authFrame(brand: string, inner: string): string {
  return `<div class="center"><div class="auth"><a class="brand" href="/" aria-label="${escapeHtml(brand)} home">${LOGO(brand)}<span>${escapeHtml(brand)}</span></a><div class="panel">${inner}</div><div class="fine">&copy; 2026 ${escapeHtml(brand)} Systems, Inc.</div></div></div>`;
}

export function loginPage(brand: string, nonce: string, error = ""): string {
  const err = error ? `<div class="err" role="alert">${escapeHtml(error)}</div>` : "";
  const inner = `<div class="steps" aria-hidden="true"><i class="on"></i><i></i></div>
<h1>Sign in to your workspace</h1><p class="sub">Step 1 of 2: enter your account credentials.</p>
<form method="post" action="/login" autocomplete="on">
<label for="id">Email or username</label><input class="f" id="id" name="identifier" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
<label for="pw">Password</label><input class="f" id="pw" name="password" type="password" autocomplete="current-password" required>
<button class="btn primary" type="submit">Continue</button>${err}
</form><a class="alt-link" href="/">Back to home</a>`;
  return shell({ title: `Sign in | ${brand}`, body: authFrame(brand, inner), nonce });
}

export function otpPage(brand: string, nonce: string, error = ""): string {
  const err = error ? `<div class="err" role="alert">${escapeHtml(error)}</div>` : "";
  const inner = `<div class="steps" aria-hidden="true"><i class="on"></i><i class="on"></i></div>
<h1>Two-step verification</h1><p class="sub">Step 2 of 2: enter the 6-digit code from your authenticator app.</p>
<form method="post" action="/login/verify" autocomplete="off">
<label for="code">Verification code</label><input class="f code" id="code" name="code" type="text" inputmode="numeric" pattern="[0-9 ]{6,7}" maxlength="7" autocomplete="one-time-code" placeholder="000000" required autofocus>
<button class="btn primary" type="submit">Verify and sign in</button>${err}
</form><a class="alt-link" href="/login">Use a different account</a>`;
  return shell({ title: `Verify your sign-in | ${brand}`, body: authFrame(brand, inner), nonce });
}

export function messagePage(brand: string, nonce: string, heading: string, text: string, status = 200): string {
  const inner = `<h1>${escapeHtml(heading)}</h1><p class="sub">${escapeHtml(text)}</p><a class="btn primary" href="/">Back to home</a>`;
  return shell({ title: `${heading} | ${brand}`, body: authFrame(brand, inner), nonce });
}
