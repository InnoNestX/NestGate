# Security policy

Please report vulnerabilities privately through GitHub: **Security → Report a vulnerability** on this repository. Do not open a public issue. We aim to reply within 7 days.

In scope: `bin/nestgate`, `lib/gate.py`, `install.sh` and the Worker in `worker/`. Especially relevant:

- bypassing the gate's shared-secret check (`lib/gate.py`)
- bypassing the Worker sign-in or TOTP, session fixation, open redirects
- identity-header spoofing in `worker` mode
- secrets leaking into logs, process arguments or files with loose permissions

Out of scope: vulnerabilities in LM Studio, Open WebUI, cloudflared or Cloudflare itself. Report those to the respective projects.
