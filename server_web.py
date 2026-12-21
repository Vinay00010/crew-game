#!/usr/bin/env python3
"""
Crew Game WEB SERVER - players just open a link in any browser (PC, phone, tablet).
Needs server.py and game.html in the same folder. Python standard library only.

Run:   python server_web.py            (admin GUI: kick / ban / start game)
       python server_web.py --nogui [port]
Share the link shown in the admin window, e.g.  http://192.168.1.5:8080
"""
import socket, threading, json, os, sys, hashlib, base64, struct

import server as core

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
HERE = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(HERE, "game.html")


def frame(op, data=b""):
    n = len(data)
    if n < 126:
        head = bytes([0x80 | op, n])
    elif n < 65536:
        head = bytes([0x80 | op, 126]) + struct.pack(">H", n)
    else:
        head = bytes([0x80 | op, 127]) + struct.pack(">Q", n)
    return head + data


class WSConn(core.Conn):
    def __init__(self, sock, addr):
        super().__init__(sock, addr)
        self.ws = False

    def raw(self, b):
        try:
            with self.lock:
                self.sock.sendall(b)
        except Exception:
            self.close()

    def send(self, obj):
        if self.alive and self.ws:
            self.raw(frame(1, json.dumps(obj, separators=(",", ":")).encode()))


class Reader:
    def __init__(self, c, game):
        self.c, self.game, self.buf = c, game, b""

    def _fill(self):
        while self.game.running and self.c.alive:
            try:
                d = self.c.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return False
            if not d:
                return False
            self.buf += d
            return True
        return False

    def read(self, n):
        while len(self.buf) < n:
            if not self._fill():
                return None
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def until(self, marker, limit):
        while marker not in self.buf:
            if len(self.buf) > limit or not self._fill():
                return None
        i = self.buf.index(marker) + len(marker)
        out, self.buf = self.buf[:i], self.buf[i:]
        return out


class WebGame(core.GameServer):
    def accept_loop(self):
        while self.running:
            try:
                s, a = self.srv.accept()
            except OSError:
                break
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(5)
            c = WSConn(s, a)
            self.conns.add(c)
            threading.Thread(target=self.client_loop, args=(c,), daemon=True).start()

    def client_loop(self, c):
        try:
            self.serve(c)
        except Exception as e:
            self.log(f"connection error from {c.addr[0]}: {e}")
        self.drop(c)

    def serve(self, c):
        r = Reader(c, self)
        head = r.until(b"\r\n\r\n", 16384)
        if head is None:
            return
        lines = head.decode("latin1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 2:
            return
        path = parts[1].split("?")[0]
        hdr = {}
        for l in lines[1:]:
            if ":" in l:
                k, v = l.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        if path == "/ws" and hdr.get("upgrade", "").lower() == "websocket":
            return self.websocket(c, r, hdr)
        if path in ("/", "/index.html", "/game.html"):
            try:
                body = open(HTML, "rb").read()
                code, ctype = "200 OK", "text/html; charset=utf-8"
            except OSError:
                body, code, ctype = b"game.html not found next to server_web.py", "500 Error", "text/plain"
        elif path == "/favicon.ico":
            body, code, ctype = b"", "204 No Content", "image/x-icon"
        else:
            body, code, ctype = b"Not found", "404 Not Found", "text/plain"
        c.raw(f"HTTP/1.1 {code}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
              f"Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + body)
        try:  # graceful close so the browser receives everything
            c.sock.shutdown(socket.SHUT_WR)
            c.sock.settimeout(1)
            while c.sock.recv(1024):
                pass
        except Exception:
            pass

    def websocket(self, c, r, hdr):
        key = hdr.get("sec-websocket-key")
        if not key:
            return
        acc = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        c.raw(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
        c.ws = True
        msg = b""
        while self.running and c.alive:
            h = r.read(2)
            if h is None:
                return
            fin, op, masked, n = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x80, h[1] & 0x7F
            if n == 126:
                x = r.read(2)
                n = struct.unpack(">H", x)[0] if x else -1
            elif n == 127:
                x = r.read(8)
                n = struct.unpack(">Q", x)[0] if x else -1
            if n < 0 or n > 65536:
                return
            mask = r.read(4) if masked else None
            payload = r.read(n) if n else b""
            if payload is None or (masked and mask is None):
                return
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 8:
                c.raw(frame(8))
                return
            if op == 9:
                c.raw(frame(10, payload))
            elif op in (0, 1):
                msg += payload
                if len(msg) > 65536:
                    return
                if fin:
                    try:
                        self.handle(c, json.loads(msg.decode()))
                    except Exception as e:
                        self.log(f"bad message from {c.addr[0]}: {e}")
                    msg = b""


if __name__ == "__main__":
    if "--nogui" in sys.argv:
        a = [x for x in sys.argv[1:] if x != "--nogui"]
        core.run_console(int(a[0]) if a else 8080, WebGame)
    else:
        core.run_gui(WebGame, url_fmt="http://{ip}:{port}", default_port="8080",
                     title="Crew Game WEB Server - Admin Panel")
