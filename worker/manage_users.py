#!/usr/bin/env python3
"""User management for the nestgate Worker (password + TOTP). Secrets are never printed.

Local source of truth: $NESTGATE_HOME/worker-users/users.local.json (chmod 600)
Per-user files in $NESTGATE_HOME/worker-users/ (chmod 600):
  <user>_login.txt, <user>_otpauth.txt, <user>_totp_secret.txt, <user>_qr.png
"""
import base64, hashlib, json, os, re, secrets, shutil, string, subprocess, sys, urllib.parse

HOME = os.path.expanduser("~")
CONF_DIR = os.environ.get("NESTGATE_HOME", os.path.join(HOME, ".config", "nestgate"))
OTP_DIR = os.path.join(CONF_DIR, "worker-users")
USERS_FILE = os.path.join(OTP_DIR, "users.local.json")
ENV_FILE = os.path.join(CONF_DIR, "cf.env")
WORKER_DIR = os.path.dirname(os.path.abspath(__file__))
BRAND = os.environ.get("NESTGATE_BRAND", "NestGate")
ITER = 100000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,31}$")


def ensure_dir():
    os.makedirs(OTP_DIR, exist_ok=True)
    os.chmod(OTP_DIR, 0o700)


def write600(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def load():
    if not os.path.exists(USERS_FILE):
        return {}
    with open(USERS_FILE) as f:
        return json.load(f)


def save(users):
    ensure_dir()
    write600(USERS_FILE, json.dumps(users, indent=2) + "\n")


def gen_password(n=24):
    alpha = string.ascii_letters + string.digits + "-_.!@#%"
    while True:
        pw = "".join(secrets.choice(alpha) for _ in range(n))
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def hash_pw(pw):
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER, 32)
    return base64.b64encode(h).decode(), base64.b64encode(salt).decode()


def gen_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def write_login(user, pw):
    write600(os.path.join(OTP_DIR, f"{user}_login.txt"), f"username={user}\npassword={pw}\n")


def write_otp_files(user, secret):
    uri = "otpauth://totp/{b}:{u}?secret={s}&issuer={b}&algorithm=SHA1&digits=6&period=30".format(
        b=urllib.parse.quote(BRAND), u=urllib.parse.quote(user), s=secret)
    write600(os.path.join(OTP_DIR, f"{user}_otpauth.txt"), uri + "\n")
    write600(os.path.join(OTP_DIR, f"{user}_totp_secret.txt"), secret + "\n")
    try:
        import qrcode
        img = qrcode.make(uri)
        p = os.path.join(OTP_DIR, f"{user}_qr.png")
        img.save(p)
        os.chmod(p, 0o600)
    except ImportError:
        print("warning: qrcode module missing; QR PNG not created (run via ./manage-users.sh, which adds it with uv)")


def check_name(user):
    if not NAME_RE.match(user):
        sys.exit("Invalid username: use 2-32 chars of a-z 0-9 _ . - (lowercase).")


def push(users):
    env = dict(os.environ)
    if os.path.exists(ENV_FILE):  # optional: API token instead of `wrangler login`
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")
    WRANGLER = ["wrangler"] if shutil.which("wrangler", path=env["PATH"]) else ["npx", "--yes", "wrangler"]
    payload = json.dumps(users, separators=(",", ":"))
    r = subprocess.run(WRANGLER + ["secret", "put", "USERS_JSON"], input=payload.encode(), cwd=WORKER_DIR,
                       env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        tail = r.stdout.decode(errors="replace")[-400:]
        sys.exit("wrangler secret put failed:\n" + tail)
    print(f"USERS_JSON updated on the Worker ({len(users)} user(s)).")


def new_user_record(user):
    pw = gen_password()
    h, s = hash_pw(pw)
    sec = gen_totp_secret()
    write_login(user, pw)
    write_otp_files(user, sec)
    return {"pw_hash": h, "pw_salt": s, "totp_secret": sec}


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__ + "\nCommands: init [user] | list | add <user> | remove <user> | reset-password <user> | reset-totp <user> | push")
    cmd, args = sys.argv[1], sys.argv[2:]
    ensure_dir()
    users = load()
    if cmd == "init":
        u = args[0] if args else "admin"
        check_name(u)
        if u not in users:
            users[u] = new_user_record(u)
        save(users); push(users)
        print(f"Created {u}. Login and 2FA QR code are in {OTP_DIR}.")
    elif cmd == "list":
        for u in sorted(users):
            print(u)
    elif cmd == "add":
        check_name(args[0])
        if args[0] in users:
            sys.exit("User already exists.")
        users[args[0]] = new_user_record(args[0]); save(users); push(users)
        print(f"Created {args[0]}. Files are in {OTP_DIR}.")
    elif cmd == "remove":
        if args[0] not in users:
            sys.exit("No such user.")
        if len(users) == 1:
            sys.exit("Refusing to remove the last user.")
        del users[args[0]]
        for suffix in ("_login.txt", "_otpauth.txt", "_totp_secret.txt", "_qr.png"):
            p = os.path.join(OTP_DIR, args[0] + suffix)
            if os.path.exists(p):
                os.remove(p)
        save(users); push(users)
        print(f"Removed {args[0]}.")
    elif cmd == "reset-password":
        if args[0] not in users:
            sys.exit("No such user.")
        pw = gen_password()
        users[args[0]]["pw_hash"], users[args[0]]["pw_salt"] = hash_pw(pw)
        write_login(args[0], pw); save(users); push(users)
        print(f"Password reset. New login file: {OTP_DIR}/{args[0]}_login.txt")
    elif cmd == "reset-totp":
        if args[0] not in users:
            sys.exit("No such user.")
        sec = gen_totp_secret()
        users[args[0]]["totp_secret"] = sec
        write_otp_files(args[0], sec); save(users); push(users)
        print(f"TOTP reset. Scan the new QR: {OTP_DIR}/{args[0]}_qr.png")
    elif cmd == "push":
        push(users)
    else:
        sys.exit("Unknown command.")


if __name__ == "__main__":
    main()
