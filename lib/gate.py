# webui-gate: tiny loopback reverse proxy in front of Open WebUI (stdlib only).
# Listens on 127.0.0.1:GATE_PORT (the tunnel points here) and forwards to 127.0.0.1:WEBUI_PORT only
# when the request carries X-Gateway-Secret == GATE_SECRET (constant-time compare). Every request is
# checked: non-upgrade requests are forwarded one per upstream connection (Connection: close), and
# WebSocket upgrades are piped raw only after their handshake request passed the check.
import asyncio, hmac, os, sys

SECRET = os.environ.get("GATE_SECRET", "").encode()
LISTEN_PORT = int(os.environ.get("GATE_PORT", "8081"))
UP_PORT = int(os.environ.get("WEBUI_PORT", "8080"))
MAX_HEAD = 64 * 1024
HOP = {b"connection", b"keep-alive", b"proxy-connection", b"te", b"trailer", b"upgrade", b"x-gateway-secret"}

def deny(w, code=b"403 Forbidden"):
    body = b"Forbidden\n"
    w.write(b"HTTP/1.1 " + code + b"\r\nContent-Type: text/plain\r\nX-Gate: deny\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)

async def pipe(r, w):
    try:
        while True:
            d = await r.read(65536)
            if not d:
                break
            w.write(d)
            await w.drain()
    except Exception:
        pass
    finally:
        try:
            if w.can_write_eof():
                w.write_eof()
        except Exception:
            pass

async def send_body(cr, uw, length, chunked):
    try:
        if chunked:
            while True:
                line = await cr.readuntil(b"\r\n")
                uw.write(line)
                size = int(line.split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while True:  # trailers until empty line
                        t = await cr.readuntil(b"\r\n")
                        uw.write(t)
                        if t == b"\r\n":
                            break
                    break
                uw.write(await cr.readexactly(size + 2))
                await uw.drain()
        else:
            left = length
            while left > 0:
                d = await cr.read(min(65536, left))
                if not d:
                    break
                uw.write(d)
                left -= len(d)
                await uw.drain()
        await uw.drain()
    except Exception:
        pass

async def handle(cr, cw):
    uw = None
    try:
        try:
            head = await asyncio.wait_for(cr.readuntil(b"\r\n\r\n"), 60)
        except Exception:
            return
        if len(head) > MAX_HEAD:
            deny(cw, b"431 Request Header Fields Too Large"); return
        lines = head[:-4].split(b"\r\n")
        reqline, hdrs = lines[0], []
        ok, upgrade, length, chunked = False, False, 0, False
        for l in lines[1:]:
            k, _, v = l.partition(b":")
            kl, v = k.strip().lower(), v.strip()
            if kl == b"x-gateway-secret":
                ok = bool(SECRET) and hmac.compare_digest(v, SECRET)
            elif kl == b"upgrade" and v.lower() == b"websocket":
                upgrade = True
            elif kl == b"content-length":
                length = int(v) if v.isdigit() else 0
            elif kl == b"transfer-encoding" and b"chunked" in v.lower():
                chunked = True
            if kl not in HOP:
                hdrs.append(k.strip() + b": " + v)
        if not ok:
            deny(cw); return
        if upgrade:
            hdrs += [b"Connection: Upgrade", b"Upgrade: websocket"]
        else:
            hdrs.append(b"Connection: close")
        try:
            ur, uw = await asyncio.open_connection("127.0.0.1", UP_PORT)
        except Exception:
            deny(cw, b"502 Bad Gateway"); return
        uw.write(reqline + b"\r\n" + b"\r\n".join(hdrs) + b"\r\n\r\n")
        await uw.drain()
        if upgrade:
            await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
        else:
            await asyncio.gather(send_body(cr, uw, length, chunked), pipe(ur, cw))
    finally:
        for w in (cw, uw):
            try:
                if w is not None:
                    await w.drain()
                    w.close()
            except Exception:
                pass

async def main():
    if len(SECRET) < 32:
        print("webui-gate: GATE_SECRET missing or too short", file=sys.stderr); sys.exit(2)
    srv = await asyncio.start_server(handle, "127.0.0.1", LISTEN_PORT, limit=MAX_HEAD + 1024)
    print(f"webui-gate listening on 127.0.0.1:{LISTEN_PORT} -> 127.0.0.1:{UP_PORT}", flush=True)
    async with srv:
        await srv.serve_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
