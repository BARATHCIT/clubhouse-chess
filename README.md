# Clubhouse Chess

An internal company chess site: people sign in with their Gmail address (or just a name),
hit "Find a match," get randomly paired with a coworker, play a server-validated game of
chess, and climb a rating leaderboard. It also runs the **Orisenc Inter-Regional
Championship** tournament structure: 8 teams, 2 groups, a fixed round-robin schedule, and
a Grand Final, all managed from a separate admin dashboard.

- **Login:** no password/OAuth setup needed — enter a Gmail address or name and that's your
  identity (stored in SQLite). Good enough for an internal tool.
- **Matchmaking:** click "Find a match" → paired with the next waiting person, colors random.
- **Chess engine:** moves are validated server-side with `python-chess`, so the game can't be
  cheated from the browser console.
- **Rating:** standard Elo (K=32, starting rating 1200), tracked per player — this only
  applies to casual matchmaking games, not tournament boards.
- **Leaderboard:** `/leaderboard` — ranked "wall board" of everyone who has played casually.
- **Tournament:** `/tournament` — public standings + fixture results for every player.
- **Admin dashboard:** `/admin` — separate login for the tournament organizer. Assign
  players to Team + Board slots, start any board's match, watch it live, and the app
  tracks League Points / Board Points automatically per the official scoring rules.
- **Chess clocks:** tournament boards are timed — 10 minutes per side for Rounds 1–3, 30
  minutes per side for the Grand Final. Running out of time loses the game automatically,
  even if the other player never makes another move. Casual "Find a match" games stay
  untimed.

## Project layout

```
chess-app/
  app.py                    Flask + Flask-SocketIO backend (routes, sockets, Elo, tournament, DB)
  requirements.txt
  Procfile                   gunicorn start command for hosting platforms
  chess.db                    created automatically on first run (SQLite)
  templates/                  Jinja HTML pages (player-facing + admin_*.html)
  static/css/style.css         styling
  static/js/                   lobby.js, game.js, admin_watch.js
  static/vendor/                bundled Socket.IO / jQuery / chess.js / chessboard.js (no CDN dependency)
```

## Run it locally

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open **http://localhost:5000**. Open a second private/incognito browser window to test
matchmaking against yourself.

Set these before sharing this with anyone (all optional locally, required in production):

```bash
export SECRET_KEY="something-long-and-random"
export ADMIN_USERNAME="your-admin-username"
export ADMIN_PASSWORD="a-strong-password"
```

If `ADMIN_USERNAME`/`ADMIN_PASSWORD` aren't set, they default to `admin` / `change-me` —
fine for local testing, **not fine** for anything deployed and shared.

## Running the tournament

1. Share the site link so all 40 players sign in once (Gmail or name) — this registers them.
2. Go to `/admin`, sign in with your admin username/password.
3. Open **Roster** and assign each registered player to a Team (A–H) and Board (1–5).
   Every team needs exactly 5 players, one per board, before its fixtures can be started.
4. Open **Round 1 / 2 / 3** to see the fixed board pairings (straight from the official
   fixture list). Click **Start** on a board once both players are assigned — this creates
   a live game between exactly those two people (no random matchmaking involved) and you
   can click **Watch live** to spectate.
5. Results feed back automatically: board wins/draws/losses roll up into each team's
   **Board Points**, and once all 5 boards in a round's matchup finish, the winning team
   gets 2 **League Points** (1 each for a drawn match).
6. The **Dashboard** shows live group standings. Once both groups finish all 3 rounds, a
   button appears to create the **Grand Final** (5 boards, Group 1 winner vs Group 2
   winner) — pairing board *n* vs board *n* since the official document doesn't specify a
   pairing pattern for the final.
7. `/tournament` is a read-only view of the same standings/results — safe to share with
   everyone, no login-as-admin required.

**Limitations worth knowing:**
- Tie-breaking beyond League Points → Board Points (e.g. head-to-head) isn't automated —
  if two teams are still tied at the top of a group, check the fixture list manually
  before setting up the Grand Final.
- Tournament games and casual "Find a match" games are kept completely separate — playing
  in the tournament doesn't change your casual Elo rating, and vice versa.
- If a player's clock runs out mid-game, the loss is recorded automatically (checked once
  per second in the background) even if nobody makes another move — no manual step needed.

## Free hosting options

This app uses WebSockets (Flask-SocketIO), so pick a host that supports long-lived
connections. All three below have a free tier.

### Option A — Render (recommended, simplest)

1. Push this folder to a GitHub repo.
2. Go to [render.com](https://render.com) → **New +** → **Web Service** → connect the repo.
3. Settings:
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `gunicorn --worker-class eventlet -w 1 app:app`
   - **Instance type:** Free
4. Add an environment variable `SECRET_KEY` with a random value.
5. Deploy. Render gives you a URL like `https://your-app.onrender.com` — share that with
   your company.

Note: the SQLite file lives on the container's local disk. Render's free tier disk is
*not* persistent across deploys/restarts, so ratings reset if the service redeploys. For
something that needs to survive restarts long-term, upgrade to a paid instance with a
persistent disk, or swap SQLite for a managed Postgres (Render has a free Postgres tier
too — ask me and I can wire that up).

### Option B — Railway

1. Push to GitHub, then [railway.app](https://railway.app) → **New Project** → **Deploy
   from GitHub repo**.
2. Railway auto-detects Python; it will use the `Procfile` automatically.
3. Add `SECRET_KEY` under Variables.
4. Railway gives you a public URL under the project's **Settings → Networking**.

### Option C — PythonAnywhere (no websockets, but works with a small tweak)

PythonAnywhere's free tier doesn't support raw WebSockets, so Socket.IO would need to fall
back to long-polling, which does work fine for a casual internal app. If you go this
route, just deploy normally and Flask-SocketIO will automatically negotiate polling —
no code changes needed, moves just arrive a little less instantly.

## Sharing it with your company

Once deployed, just send the URL. Anyone at the company can:
1. Open the link.
2. Enter their Gmail address (or a name) → they're registered.
3. Click "Find a match" → get paired with whoever else is looking to play.
4. Play → rating updates automatically → check `/leaderboard` for standings.

## Optional: real Google login

If you'd rather require an actual Google sign-in instead of a typed email/name, swap the
`/` route for an OAuth flow using `Authlib` (`pip install Authlib`) and a Google Cloud
OAuth client ID/secret restricted to your company's Workspace domain. Happy to wire this
up if you want — just ask and share whether you already have a Google Cloud project for
this.

## Notes / limitations (by design, to keep this simple)

- Matchmaking and live game state live in memory, so all players should be hitting the
  same running instance (fine for a single free-tier web service; don't scale to multiple
  server processes without adding shared state like Redis).
- No spectating/rejoin-after-refresh yet for in-progress games beyond what the browser
  session remembers — refreshing re-fetches the current board state via `/game/<room>`,
  but a hard restart of the server clears in-progress games (finished games and ratings
  persist in `chess.db`).
- Draw offers, resignation, checkmate, stalemate, and insufficient material are all handled.
  Threefold repetition / 50-move draws are detected by `python-chess` automatically.
