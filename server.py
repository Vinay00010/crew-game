#!/usr/bin/env python3
"""
Crew Game SERVER (Among-Us-style, educational) - admin GUI + authoritative game logic.
Pure Python standard library (socket, threading, tkinter). Works on an offline LAN.

Run:   python server.py            (GUI)
       python server.py --nogui    (console mode, optional port as 2nd argument)
"""
import socket, threading, json, time, random, math, queue, sys

# ----------------------------------------------------------------- map data
WORLD = (1600, 1000)
ROOMS = {
    "Reactor":    (100, 80, 450, 330),
    "Navigation": (1150, 80, 1500, 330),
    "Cafeteria":  (600, 350, 1000, 650),
    "Storage":    (100, 670, 450, 920),
    "Electrical": (1150, 670, 1500, 920),
    "Security":   (580, 40, 780, 200),
}
CONSOLE = (680, 110)  # CCTV console position
CAM_ROOMS = ["Reactor", "Navigation", "Cafeteria", "Storage", "Electrical"]
CORRIDORS = [
    (440, 180, 1160, 240), (760, 230, 840, 360),      # top corridor + link to cafeteria
    (440, 760, 1160, 820), (760, 640, 840, 770),      # bottom corridor + link
    (240, 320, 300, 680), (1300, 320, 1360, 680),     # left / right vertical corridors
]
FLOORS = list(ROOMS.values()) + CORRIDORS
BUTTON = (800, 500)  # emergency button
# (name, room, x, y, minigame type)
STATIONS = [
    ("Fix Wiring", "Reactor", 150, 130, "wires"),
    ("Start Reactor", "Reactor", 400, 280, "simon"),
    ("Calibrate Nav", "Navigation", 1300, 130, "timing"),
    ("Clear Asteroids", "Navigation", 1450, 280, "asteroids"),
    ("Empty Garbage", "Storage", 150, 870, "hold"),
    ("Align Engine", "Storage", 400, 720, "align"),
    ("Divert Power", "Electrical", 1450, 870, "keypad"),
    ("Swipe Card", "Electrical", 1200, 720, "swipe"),
    ("Download Data", "Cafeteria", 650, 400, "memory"),
    ("Upload Data", "Cafeteria", 950, 600, "numbers"),
]
COLORS = ["red", "blue", "green", "pink", "orange", "yellow",
          "black", "white", "purple", "brown", "cyan", "lime"]


def walkable(x, y):
    return any(r[0] <= x <= r[2] and r[1] <= y <= r[3] for r in FLOORS)


def can_stand(x, y, h=12):
    return all(walkable(x + a, y + b) for a in (-h, h) for b in (-h, h))


def dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)


# ----------------------------------------------------------------- networking helpers
class Conn:
    def __init__(self, sock, addr):
        self.sock, self.addr = sock, addr
        self.lock = threading.Lock()
        self.pid = None
        self.alive = True

    def send(self, obj):
        if not self.alive:
            return
        data = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
        try:
            with self.lock:
                self.sock.sendall(data)
        except Exception:
            self.close()

    def close(self):
        self.alive = False
        for fn in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                fn()
            except Exception:
                pass


class P:
    def __init__(self, pid, name, color, conn):
        self.id, self.name, self.color, self.conn = pid, name, color, conn
        self.x = self.y = 0.0
        self.dx = self.dy = 0.0
        self.face = 1
        self.alive = True
        self.role = "crew"
        self.tasks = {}
        self.last_kill = 0.0
        self.emerg = 1
        self.vote = None
        self.cam = False


# ----------------------------------------------------------------- game server
class GameServer:
    DEFAULTS = dict(impostors=1, tasks=3, kill_cd=20, kill_range=80, vision=380,
                    discuss=20, vote=30, emergencies=1, speed=190, auto_meeting=100)

    def __init__(self, log=print):
        self.log = log
        self.settings = dict(self.DEFAULTS)
        self.lock = threading.RLock()
        self.players, self.conns = {}, set()
        self.banned = set()  # banned IP addresses
        self.player_start = False  # may a player (the host) start the game?
        self.host_id = None
        self.next_auto, self.am_warned = 0.0, False  # automatic meeting timer
        self.waiting = {}  # players who joined mid-game; they play next round
        self.next_id = 1
        self.phase, self.phase_end = "lobby", 0
        self.bodies, self.meeting, self.result, self.winner = [], None, None, None
        self.running, self.srv = False, None

    # ---- lifecycle
    def start(self, port):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", port))
        self.srv.listen(16)
        self.running = True
        threading.Thread(target=self.accept_loop, daemon=True).start()
        threading.Thread(target=self.loop, daemon=True).start()
        self.log(f"Server listening on port {port}")

    def stop(self):
        self.running = False
        try:
            self.srv.close()
        except Exception:
            pass
        with self.lock:
            for c in list(self.conns):
                c.close()
            self.conns.clear()
            self.players.clear()
            self.waiting.clear()
            self.phase, self.bodies = "lobby", []
        self.log("Server stopped")

    def accept_loop(self):
        while self.running:
            try:
                s, a = self.srv.accept()
            except OSError:
                break
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(3)
            c = Conn(s, a)
            self.conns.add(c)
            threading.Thread(target=self.client_loop, args=(c,), daemon=True).start()

    def client_loop(self, c):
        buf = b""
        while self.running and c.alive:
            try:
                d = c.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            buf += d
            if len(buf) > 65536:
                break
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                    self.handle(c, msg)
                except Exception as e:
                    self.log(f"bad message from {c.addr[0]}: {e}")
        self.drop(c)

    def drop(self, c):
        c.close()
        with self.lock:
            self.conns.discard(c)
            self.waiting.pop(c.pid, None)
            p = self.players.pop(c.pid, None) if c.pid else None
            self.ensure_host()
            if p:
                self.log(f"{p.name} disconnected")
                if self.phase in ("play", "meeting", "result"):
                    w = self.check_win()
                    if w:
                        self.finish(w)
                if not self.players and self.phase != "lobby":
                    self.to_lobby()

    # ---- message handling
    def handle(self, c, m):
        t = m.get("t")
        with self.lock:
            if t == "join":
                return self.on_join(c, m)
            p = self.players.get(c.pid)
            if not p:
                w = self.waiting.get(c.pid)
                if w and t == "in":
                    w.dx = max(-1.0, min(1.0, float(m.get("dx", 0))))
                    w.dy = max(-1.0, min(1.0, float(m.get("dy", 0))))
                return
            now = time.time()
            if t == "in":
                p.dx = max(-1.0, min(1.0, float(m.get("dx", 0))))
                p.dy = max(-1.0, min(1.0, float(m.get("dy", 0))))
            elif t == "taskdone":
                self.on_task(p, int(m.get("id", -1)))
            elif t == "start":
                self.on_start(p)
            elif t == "cam":
                p.cam = bool(m.get("on")) and self.phase == "play" and p.alive and \
                    dist(p.x, p.y, *CONSOLE) <= 90
                if p.cam:
                    p.dx = p.dy = 0
            elif t == "kill":
                self.on_kill(p, now)
            elif t == "report":
                self.on_report(p, now)
            elif t == "emergency":
                self.on_emergency(p, now)
            elif t == "chat" and self.phase == "meeting" and p.alive:
                txt = str(m.get("msg", ""))[:120].strip()
                if txt:
                    self.broadcast({"t": "chat", "name": p.name, "color": p.color, "msg": txt})
            elif t == "vote":
                self.on_vote(p, m.get("target"), now)

    def on_join(self, c, m):
        if c.pid is not None:
            return
        if c.addr[0] in self.banned:
            c.send({"t": "error", "msg": "You have been banned by the host."})
            return c.close()
        if len(self.players) + len(self.waiting) >= len(COLORS):
            c.send({"t": "error", "msg": "Server is full."})
            return c.close()
        name = (str(m.get("name", "")).strip() or "Player")[:12]
        everyone = list(self.players.values()) + list(self.waiting.values())
        names = {p.name for p in everyone}
        base, n = name, 2
        while name in names:
            name = f"{base}{n}"
            n += 1
        used = {p.color for p in everyone}
        color = random.choice([col for col in COLORS if col not in used])
        p = P(self.next_id, name, color, c)
        self.next_id += 1
        p.x, p.y = random.uniform(650, 950), random.uniform(400, 600)
        late = self.phase != "lobby"
        (self.waiting if late else self.players)[p.id] = p
        self.ensure_host()
        c.pid = p.id
        c.send({"t": "welcome", "id": p.id, "map": {
            "floors": FLOORS, "stations": STATIONS, "button": BUTTON,
            "world": WORLD, "rooms": ROOMS, "console": CONSOLE,
            "camrooms": CAM_ROOMS}})
        if late:
            c.send({"t": "toast", "msg": "Game in progress - you will join the next round."})
        self.log(f"{name} joined from {c.addr[0]} ({color})" + (" [waiting for next round]" if late else ""))

    def on_task(self, p, sid):
        if self.phase != "play" or sid not in p.tasks or p.tasks[sid]:
            return
        st = STATIONS[sid]
        if dist(p.x, p.y, st[2], st[3]) > 90:
            return
        p.tasks[sid] = True
        self.log(f"{p.name} ({p.role}) finished task: {st[0]} @ {st[1]}")
        w = self.check_win()
        if w:
            self.finish(w)

    def on_kill(self, p, now):
        s = self.settings
        if self.phase != "play" or not p.alive or p.role != "impostor":
            return
        if now - p.last_kill < s["kill_cd"]:
            return
        best, bd = None, s["kill_range"]
        for q in self.players.values():
            if q.alive and q.role == "crew":
                d = dist(p.x, p.y, q.x, q.y)
                if d <= bd:
                    best, bd = q, d
        if not best:
            return
        best.alive, best.cam = False, False
        self.bodies.append({"x": best.x, "y": best.y, "color": best.color, "name": best.name})
        p.x, p.y, p.last_kill = best.x, best.y, now
        best.conn.send({"t": "toast", "msg": f"You were killed by {p.name}!"})
        self.log(f"{p.name} killed {best.name}")
        w = self.check_win()
        if w:
            self.finish(w)

    def on_report(self, p, now):
        if self.phase != "play" or not p.alive:
            return
        for b in self.bodies:
            if dist(p.x, p.y, b["x"], b["y"]) <= 120:
                return self.start_meeting(p, f"body of {b['name']}", now)

    def on_emergency(self, p, now):
        if self.phase != "play" or not p.alive or p.emerg <= 0:
            return
        if dist(p.x, p.y, *BUTTON) <= 90:
            p.emerg -= 1
            self.start_meeting(p, "emergency button", now)

    def on_vote(self, p, target, now):
        if self.phase != "meeting" or not p.alive or p.vote is not None:
            return
        if now < self.meeting["vote_at"]:
            return
        try:
            target = int(target)
        except (TypeError, ValueError):
            return
        if target != -1 and not (target in self.players and self.players[target].alive):
            return
        if target == p.id:
            return p.conn.send({"t": "toast", "msg": "You cannot vote for yourself."})
        if target != -1 and p.role == "impostor" and self.players[target].role == "impostor":
            return p.conn.send({"t": "toast", "msg": "You cannot vote for a fellow impostor."})
        p.vote = target
        if all(q.vote is not None for q in self.players.values() if q.alive):
            self.phase_end = min(self.phase_end, now + 2.5)

    # ---- game flow
    def start_game(self):
        with self.lock:
            n = len(self.players)
            if self.phase != "lobby":
                return False, "A game is already running"
            if n < 3:
                return False, "Need at least 3 players"
            s, now = self.settings, time.time()
            imps = max(1, min(s["impostors"], (n - 1) // 2))
            ids = list(self.players)
            random.shuffle(ids)
            cols = random.sample(COLORS, len(ids))  # fresh random colours every game
            for pid, col in zip(ids, cols):
                self.players[pid].color = col
            for i, pid in enumerate(ids):
                p = self.players[pid]
                p.role = "impostor" if i < imps else "crew"
                p.alive, p.vote, p.emerg = True, None, s["emergencies"]
                k = min(s["tasks"], len(STATIONS))
                p.tasks = {sid: False for sid in random.sample(range(len(STATIONS)), k)}
                p.last_kill = now - (s["kill_cd"] - 10)
                p.dx = p.dy = 0
            self.next_auto, self.am_warned = now + s["auto_meeting"], False
            self.spawn_all()
            self.bodies, self.winner, self.result = [], None, None
            self.phase = "play"
            names = ", ".join(self.players[i].name for i in ids[:imps])
            self.log(f"GAME STARTED: {n} players, impostor(s): {names}")
            return True, "ok"

    def spawn_all(self, radius=110):
        ps = list(self.players.values())
        for i, p in enumerate(ps):
            a = 2 * math.pi * i / max(1, len(ps))
            p.x, p.y = 800 + radius * math.cos(a), 520 + radius * math.sin(a)
            p.dx = p.dy = 0

    def start_meeting(self, caller, kind, now):
        s = self.settings
        self.phase = "meeting"
        self.phase_end = now + s["discuss"] + s["vote"]
        cname = caller if isinstance(caller, str) else caller.name
        self.meeting = {"caller": cname, "kind": kind, "vote_at": now + s["discuss"]}
        self.bodies = []
        for p in self.players.values():
            p.vote = None
        self.spawn_all(130)
        self.log(f"MEETING called by {cname} ({kind})")

    def end_meeting(self, now):
        tally, ej = {}, None
        for p in self.players.values():
            if p.alive and p.vote is not None:
                tally[p.vote] = tally.get(p.vote, 0) + 1
        if tally:
            best = max(tally.values())
            tops = [k for k, v in tally.items() if v == best]
            if len(tops) == 1 and tops[0] in self.players:
                ej = self.players[tops[0]]
        res = {"ej": None, "skips": tally.get(-1, 0),
               "votes": [[self.players[k].name, v] for k, v in tally.items() if k in self.players]}
        if ej:
            ej.alive = False
            res.update(ej=ej.name, color=ej.color, imp=ej.role == "impostor")
            self.log(f"{ej.name} was ejected ({ej.role})")
        else:
            self.log("No one was ejected")
        self.result = res
        self.phase, self.phase_end = "result", now + 6

    def after_result(self, now):
        w = self.check_win()
        if w:
            return self.finish(w)
        self.phase = "play"
        self.spawn_all()
        self.next_auto, self.am_warned = now + self.settings["auto_meeting"], False
        for p in self.players.values():
            p.last_kill = now

    def check_win(self):
        ps = list(self.players.values())
        if not ps:
            return None
        imps = [p for p in ps if p.role == "impostor" and p.alive]
        crew_alive = [p for p in ps if p.role == "crew" and p.alive]
        tot, done = self.task_counts()
        if not imps:
            return "crew"
        if len(imps) >= len(crew_alive):
            return "impostor"
        if tot > 0 and done >= tot:
            return "crew"
        return None

    def task_counts(self):
        tot = done = 0
        for p in self.players.values():
            if p.role == "crew":
                tot += len(p.tasks)
                done += sum(p.tasks.values())
        return tot, done

    def finish(self, winner):
        self.phase, self.winner = "gameover", winner
        self.phase_end = time.time() + 10
        self.log(f"GAME OVER: {winner.upper()} win")

    def to_lobby(self):
        with self.lock:
            self.phase, self.bodies, self.winner = "lobby", [], None
            self.players.update(self.waiting)
            self.waiting.clear()
            self.ensure_host()
            for p in self.players.values():
                p.alive, p.role, p.tasks = True, "crew", {}
                p.x, p.y = random.uniform(650, 950), random.uniform(400, 600)
                p.dx = p.dy = 0
            self.log("Back to lobby")

    # ---- host / start permission
    def ensure_host(self):
        if not self.player_start:
            self.host_id = None
        elif self.host_id not in self.players:
            self.host_id = min(self.players) if self.players else None  # first joined player

    def set_player_start(self, v):
        with self.lock:
            self.player_start = bool(v)
            self.ensure_host()

    def make_host(self, pid):
        with self.lock:
            if pid in self.players:
                self.player_start, self.host_id = True, pid
                self.log(f"{self.players[pid].name} is now the host (can start the game)")

    def on_start(self, p):
        if self.phase != "lobby":
            return
        if not (self.player_start and p.id == self.host_id):
            return p.conn.send({"t": "toast", "msg": "Only the host can start the game."})
        ok, msg = self.start_game()
        if not ok:
            p.conn.send({"t": "toast", "msg": msg})

    # ---- admin helpers
    def kick(self, pid, ban=False):
        with self.lock:
            p = self.players.get(pid) or self.waiting.get(pid)
            if p:
                if ban:
                    self.banned.add(p.conn.addr[0])
                self.log(f"Kicked {p.name}" + (f" and banned IP {p.conn.addr[0]}" if ban else ""))
                p.conn.send({"t": "error", "msg": "You were kicked by the host."})
                p.conn.close()

    def say(self, text):
        self.broadcast({"t": "toast", "msg": "HOST: " + text})
        self.log("Broadcast: " + text)

    def broadcast(self, obj):
        for p in list(self.players.values()) + list(self.waiting.values()):
            p.conn.send(obj)

    def snapshot(self):
        with self.lock:
            rows = []
            for p in self.players.values():
                rows.append((p.id, p.name + (" *HOST*" if p.id == self.host_id else ""), p.color, "-" if self.phase == "lobby" else p.role,
                             "alive" if p.alive else "dead",
                             f"{sum(p.tasks.values())}/{len(p.tasks)}", p.conn.addr[0]))
            for p in self.waiting.values():
                rows.append((p.id, p.name, p.color, "waiting", "next round", "-", p.conn.addr[0]))
            tot, done = self.task_counts()
            return self.phase, rows, (done, tot)

    # ---- main loop
    def loop(self):
        last, n = time.time(), 0
        while self.running:
            time.sleep(0.025)
            now = time.time()
            dt, last, n = min(now - last, 0.1), now, n + 1
            with self.lock:
                self.update(now, dt)
                if n % 2 == 0:
                    self.broadcast_state(now)

    def update(self, now, dt):
        ph = self.phase
        if ph != "play":
            for p in self.players.values():
                p.cam = False
        elif self.settings["auto_meeting"] > 0:
            left = self.next_auto - now
            if left <= 10 and not self.am_warned:
                self.am_warned = True
                self.broadcast({"t": "toast", "msg": "Automatic meeting in 10 seconds!"})
            if left <= 0:
                return self.start_meeting("AUTO", "automatic meeting", now)
        if ph in ("lobby", "play"):
            sp = self.settings["speed"]
            for p in list(self.players.values()) + list(self.waiting.values()):
                if p.cam:
                    continue
                l = math.hypot(p.dx, p.dy)
                if l > 0:
                    if p.dx:
                        p.face = 1 if p.dx > 0 else -1
                    nx = p.x + p.dx / l * sp * dt
                    if can_stand(nx, p.y):
                        p.x = nx
                    ny = p.y + p.dy / l * sp * dt
                    if can_stand(p.x, ny):
                        p.y = ny
        elif ph == "meeting" and now >= self.phase_end:
            self.end_meeting(now)
        elif ph == "result" and now >= self.phase_end:
            self.after_result(now)
        elif ph == "gameover" and now >= self.phase_end:
            self.to_lobby()

    def broadcast_state(self, now):
        for w in list(self.waiting.values()):
            w.conn.send({"t": "s", "ph": "lobby", "wait": True, "prog": 0, "tm": 0, "win": None, "res": None,
                         "bd": [], "pl": [[q.id, q.name, q.color, round(q.x, 1), round(q.y, 1), 1, q.face, ""]
                                          for q in self.waiting.values()],
                         "me": {"id": w.id, "role": "crew", "alive": True, "x": round(w.x, 1), "y": round(w.y, 1),
                                "kcd": 0, "tasks": [], "em": 0, "vr": 0, "kr": 0, "voted": False},
                         "host": "", "canstart": False, "ps": self.player_start, "watch": 0})
        if not self.players:
            return
        s, ph = self.settings, self.phase
        tot, done = self.task_counts()
        base = {"t": "s", "ph": ph, "prog": (done / tot) if tot else 0,
                "tm": round(max(0, self.phase_end - now), 1) if ph != "lobby" else 0,
                "win": self.winner, "res": self.result if ph == "result" else None,
                "watch": sum(1 for q in self.players.values() if q.cam),
                "am": int(max(0, self.next_auto - now)) if ph == "play" and self.settings["auto_meeting"] > 0 else 0,
                "host": self.players[self.host_id].name if self.host_id in self.players else "",
                "ps": self.player_start}
        if ph == "meeting":
            base["mt"] = {"caller": self.meeting["caller"], "kind": self.meeting["kind"],
                          "open": now >= self.meeting["vote_at"],
                          "voted": [q.id for q in self.players.values() if q.vote is not None]}
        for p in list(self.players.values()):
            see_all = ph != "play" or not p.alive
            vr = s["vision"] * (1.25 if p.role == "impostor" else 1)
            pl = []
            for q in self.players.values():
                if not see_all and q is not p and (not q.alive or dist(p.x, p.y, q.x, q.y) > vr):
                    continue
                reveal = ph == "gameover" or q is p or (p.role == "impostor" and q.role == "impostor")
                pl.append([q.id, q.name, q.color, round(q.x, 1), round(q.y, 1),
                           int(q.alive), q.face, q.role if reveal and ph != "lobby" else ""])
            bodies = [[b["x"], b["y"], b["color"]] for b in self.bodies
                      if see_all or dist(p.x, p.y, b["x"], b["y"]) <= vr]
            msg = dict(base)
            msg["pl"], msg["bd"] = pl, bodies
            msg["canstart"] = self.player_start and p.id == self.host_id
            if p.cam and ph == "play":
                cams = {}
                for rn in CAM_ROOMS:
                    r = ROOMS[rn]
                    cams[rn] = [[[q.color, round(q.x), round(q.y), q.face] for q in self.players.values()
                                 if q.alive and r[0] <= q.x <= r[2] and r[1] <= q.y <= r[3]],
                                [[b["x"], b["y"], b["color"]] for b in self.bodies
                                 if r[0] <= b["x"] <= r[2] and r[1] <= b["y"] <= r[3]]]
                msg["cam"] = cams
            msg["me"] = {"id": p.id, "role": p.role, "alive": p.alive, "x": round(p.x, 1), "y": round(p.y, 1),
                         "kcd": round(max(0, s["kill_cd"] - (now - p.last_kill)), 1),
                         "tasks": [[k, int(v)] for k, v in p.tasks.items()],
                         "em": p.emerg, "vr": int(vr), "kr": s["kill_range"], "voted": p.vote is not None}
            p.conn.send(msg)


# ----------------------------------------------------------------- GUI
SETTINGS = [
    ("impostors", "Impostors", 1, 3, 1), ("tasks", "Tasks per player", 0, 10, 1),
    ("kill_cd", "Kill cooldown (s)", 5, 60, 5), ("kill_range", "Kill range (px)", 40, 200, 10),
    ("vision", "Crew vision (px)", 150, 1200, 50), ("discuss", "Discussion time (s)", 5, 120, 5),
    ("vote", "Voting time (s)", 10, 120, 5), ("emergencies", "Emergency meetings / player", 0, 5, 1),
    ("speed", "Player speed", 100, 350, 10), ("auto_meeting", "Auto meeting every (s, 0=off)", 0, 600, 10),
]


def local_ips():
    ips = set()
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(i for i in ips if not i.startswith("127.")) or ["127.0.0.1"]


def run_gui(server_cls=None, url_fmt="{ip}:{port}", default_port="5555", title="Crew Game Server - Admin Panel"):
    import tkinter as tk
    from tkinter import ttk, messagebox

    root = tk.Tk()
    root.title(title)
    BG, FG, AC = "#0b1020", "#cfe9ff", "#00e5ff"
    root.configure(bg=BG)
    sty = ttk.Style(root)
    sty.theme_use("clam")
    sty.configure(".", background=BG, foreground=FG, fieldbackground="#141b33", bordercolor="#1d3270")
    sty.configure("TButton", background="#16234a", foreground=AC, padding=5)
    sty.map("TButton", background=[("active", "#1d3270")])
    sty.configure("Treeview", background="#10172e", foreground=FG, fieldbackground="#10172e", rowheight=22)
    sty.configure("Treeview.Heading", background="#16234a", foreground=AC)
    sty.configure("TLabelframe", background=BG, bordercolor=AC)
    sty.configure("TLabelframe.Label", background=BG, foreground=AC)
    sty.configure("TCheckbutton", background=BG, foreground=FG)
    logq = queue.Queue()
    g = (server_cls or GameServer)(log=lambda s: logq.put(time.strftime("%H:%M:%S  ") + s))

    top = ttk.Frame(root, padding=6)
    top.pack(fill="x")
    ttk.Label(top, text="Port:").pack(side="left")
    port = tk.StringVar(value=default_port)
    ttk.Entry(top, textvariable=port, width=7).pack(side="left", padx=4)
    b_start = ttk.Button(top, text="Start Server")
    b_stop = ttk.Button(top, text="Stop Server", state="disabled")
    b_start.pack(side="left", padx=2)
    b_stop.pack(side="left", padx=2)
    addr = ttk.Label(top, text="Server stopped", font=("Arial", 11, "bold"))
    addr.pack(side="left", padx=12)

    mid = ttk.Frame(root, padding=6)
    mid.pack(fill="both", expand=True)
    sf = ttk.LabelFrame(mid, text="Game settings", padding=6)
    sf.pack(side="left", fill="y")
    vars_ = {}
    for i, (k, label, lo, hi, inc) in enumerate(SETTINGS):
        v = tk.IntVar(value=GameServer.DEFAULTS[k])
        vars_[k] = v
        ttk.Label(sf, text=label).grid(row=i, column=0, sticky="w", pady=2)
        ttk.Spinbox(sf, from_=lo, to=hi, increment=inc, textvariable=v, width=6).grid(row=i, column=1, padx=4)

    psv = tk.BooleanVar(value=False)

    def apply():
        try:
            for k, v in vars_.items():
                g.settings[k] = int(v.get())
            g.set_player_start(psv.get())
            logq.put(time.strftime("%H:%M:%S  ") + "Settings applied")
        except Exception:
            messagebox.showerror("Settings", "All settings must be whole numbers")

    ttk.Checkbutton(sf, text="Host player can start game\n(first joined = host)", variable=psv,
                    command=lambda: g.set_player_start(psv.get())).grid(row=len(SETTINGS), column=0, columnspan=2, pady=4, sticky="w")
    ttk.Button(sf, text="Apply settings", command=apply).grid(row=len(SETTINGS) + 1, column=0, columnspan=2, pady=6)

    right = ttk.Frame(mid)
    right.pack(side="left", fill="both", expand=True, padx=8)
    status = ttk.Label(right, text="Phase: lobby", font=("Arial", 11, "bold"))
    status.pack(anchor="w")
    cols = ("name", "color", "role", "status", "tasks", "ip")
    tree = ttk.Treeview(right, columns=cols, show="headings", height=10)
    for c_, w_ in zip(cols, (110, 70, 80, 60, 60, 110)):
        tree.heading(c_, text=c_.title())
        tree.column(c_, width=w_)
    tree.pack(fill="both", expand=True)
    ctl = ttk.Frame(right)
    ctl.pack(fill="x", pady=4)

    def start_game():
        apply()
        ok, msg = g.start_game()
        if not ok:
            messagebox.showwarning("Cannot start", msg)

    def kick(ban=False):
        sel = tree.selection()
        if sel:
            g.kick(int(sel[0]), ban)

    ttk.Button(ctl, text="START GAME", command=start_game).pack(side="left", padx=2)
    ttk.Button(ctl, text="End game / lobby", command=g.to_lobby).pack(side="left", padx=2)
    def make_host():
        sel = tree.selection()
        if sel:
            g.make_host(int(sel[0]))
            psv.set(True)

    ttk.Button(ctl, text="Make selected host", command=make_host).pack(side="left", padx=2)
    ttk.Button(ctl, text="Kick selected", command=kick).pack(side="left", padx=2)
    ttk.Button(ctl, text="Kick + ban IP", command=lambda: kick(True)).pack(side="left", padx=2)
    ttk.Button(ctl, text="Clear bans", command=lambda: (g.banned.clear(), logq.put("Bans cleared"))).pack(side="left", padx=2)
    bc = ttk.Frame(right)
    bc.pack(fill="x")
    msg = tk.StringVar()
    ttk.Entry(bc, textvariable=msg).pack(side="left", fill="x", expand=True)

    def send_msg():
        if msg.get().strip():
            g.say(msg.get().strip())
            msg.set("")

    ttk.Button(bc, text="Broadcast", command=send_msg).pack(side="left", padx=2)

    logbox = tk.Text(root, height=9, state="disabled", bg="#05070f", fg="#00ffa6")
    logbox.pack(fill="x", padx=6, pady=6)

    def start_server():
        try:
            apply()
            g.start(int(port.get()))
        except Exception as e:
            messagebox.showerror("Server", f"Cannot start: {e}")
            return
        b_start.config(state="disabled")
        b_stop.config(state="normal")
        addr.config(text="Share:  " + "   or   ".join(url_fmt.format(ip=ip, port=port.get()) for ip in local_ips()))

    def stop_server():
        g.stop()
        b_start.config(state="normal")
        b_stop.config(state="disabled")
        addr.config(text="Server stopped")

    b_start.config(command=start_server)
    b_stop.config(command=stop_server)

    def refresh():
        while not logq.empty():
            logbox.config(state="normal")
            logbox.insert("end", logq.get() + "\n")
            logbox.see("end")
            logbox.config(state="disabled")
        ph, rows, (done, tot) = g.snapshot()
        psv.set(g.player_start)
        status.config(text=f"Phase: {ph}    Players: {len(rows)}    Crew tasks: {done}/{tot}")
        sel = tree.selection()
        tree.delete(*tree.get_children())
        for r in rows:
            tree.insert("", "end", iid=str(r[0]), values=r[1:])
        for s_ in sel:
            if tree.exists(s_):
                tree.selection_set(s_)
        root.after(400, refresh)

    root.protocol("WM_DELETE_WINDOW", lambda: (g.stop(), root.destroy()))
    refresh()
    root.mainloop()


def run_console(port, server_cls=None):
    g = (server_cls or GameServer)(log=lambda s: print(time.strftime("%H:%M:%S  ") + s))
    g.start(port)
    print("IPs:", ", ".join(local_ips()), "| commands: start, lobby, list, say <text>, quit")
    while True:
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if cmd == "start":
            print(g.start_game())
        elif cmd == "lobby":
            g.to_lobby()
        elif cmd == "list":
            print(g.snapshot())
        elif cmd.startswith("say "):
            g.say(cmd[4:])
        elif cmd == "quit":
            break
    g.stop()


if __name__ == "__main__":
    if "--nogui" in sys.argv:
        a = [x for x in sys.argv[1:] if x != "--nogui"]
        run_console(int(a[0]) if a else 5555)
    else:
        run_gui()
