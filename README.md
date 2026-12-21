# Crew Game

A multiplayer social-deduction game for a **local network (LAN / intranet)**.
One PC runs the server, everyone else just opens a link in their browser
(PC, phone or tablet). **No internet and no installs needed.**
Made for educational purposes (learning sockets, WebSockets, game servers and HTML5 canvas).

## Features

- Browser client: share one link, no client install
- Server admin panel (Tkinter GUI): start the game, kick or ban players, change settings, broadcast messages
- Lobby before the game, with optional permission for the first player (host) to start it
- Random player colours, reshuffled every round
- Roles: crewmates and impostors, with tasks, kills, body reports, emergency button
- Text-chat meetings with voting (no self-vote, impostors cannot vote for each other)
- Automatic meeting every 100 seconds (configurable)
- CCTV room: watch live cameras of every room
- 10 different task sub-games: wires, simon, timing, asteroids, hold, align, keypad, card swipe, memory grid, number order
- Players who join mid-game wait in the lobby for the next round
- Fixed phone-sized view (portrait or landscape) so zooming out cannot reveal more of the map
- Hide key (H) and size buttons for a small corner window
- Futuristic neon look, all graphics drawn in code (no image files)

## Requirements

- Python 3.8+ with Tkinter (included in the normal Windows installer)
- Nothing else: only the Python standard library is used

## Quick start

1. Put `server.py`, `server_web.py` and `game.html` in the same folder.
2. Run:
   ```
   python server_web.py
   ```
3. Click **Start Server** in the admin window. It shows a link such as `http://192.168.1.5:8080`.
4. Share that link. Players open it, enter a name and press **Enter Ship**.
5. When 3 or more players have joined, press **START GAME** in the admin panel
   (or let the host player start it, if enabled).

Console mode without a window: `python server_web.py --nogui 8080`

If players cannot connect, allow Python (or TCP port 8080) through the Windows Firewall on the server PC.

## Controls

| Action | Keys | Phone |
|---|---|---|
| Move | WASD / arrow keys | on-screen joystick |
| Use task / console / emergency button | E or Space | USE button |
| Kill (impostor) | Q | KILL button |
| Report body | R | REPORT button |
| Hide screen | H or ` | HIDE button |

## Admin panel

- **START GAME / End game**: control rounds
- **Make selected host**: lets one player start the game
- **Kick selected / Kick + ban IP / Clear bans**: moderate players
- **Game settings**: impostors, tasks, kill cooldown, vision, meeting times, auto meeting interval, speed

## Files

| File | Purpose |
|---|---|
| `server.py` | Game logic and admin GUI |
| `server_web.py` | Small HTTP + WebSocket server that serves the game |
| `game.html` | The whole game client (HTML, CSS, JavaScript) |
| `LICENSE` | Public domain dedication for the code |
| `OFL.txt` | Licence of the embedded Orbitron font |

## Credits

- **Orbitron font** by The Orbitron Project Authors
  (https://github.com/theleagueof/orbitron), licensed under the SIL Open Font License 1.1
  (see `OFL.txt`). It is embedded in `game.html` through the Fontsource package `@fontsource/orbitron`.
- **Python** and its standard library (`socket`, `threading`, `json`, `tkinter`, `hashlib`) by the Python Software Foundation.
- **WebSocket protocol** (RFC 6455), implemented by hand in `server_web.py`.
- **Graphics**: all drawn at runtime with the HTML5 Canvas, CSS and code. No external images, sounds or assets are used.
- **Code** written with the help of Claude, an AI assistant by Anthropic.
- **Game idea**: the social-deduction genre of party games. This project is an independent, original
  implementation and contains no code, art, names or other assets from any commercial game.
  It is not affiliated with or endorsed by any game company.

## License

The code in this repository is released into the public domain under the [Unlicense](LICENSE),
so you can use it for anything without asking.
The embedded Orbitron font keeps its own licence, the SIL OFL 1.1 (see `OFL.txt`).
