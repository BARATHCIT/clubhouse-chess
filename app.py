"""
Internal Company Chess — Flask + Flask-SocketIO application.

Features
--------
- Simple login with a Gmail address or a display name (no OAuth secrets needed;
  good enough for an internal tool). Identity is remembered in the session.
- Random matchmaking: click "Find a match" and you're paired with the next
  person in the queue.
- Server-authoritative chess using python-chess (no cheating from the client).
- Elo-style rating system + a leaderboard.

Run locally:
    pip install -r requirements.txt
    python app.py

Then open http://localhost:5000
"""

import os
import random
import sqlite3
import time
import uuid
from datetime import datetime
from functools import wraps

import chess
from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from flask_socketio import SocketIO, emit, join_room

# --------------------------------------------------------------------------
# App setup
# --------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Vercel serverless functions have a read-only project directory. Keep the
# existing SQLite behavior locally while using the writable temp directory in
# production; the UI and route behavior remain unchanged.
DB_PATH = os.path.join("/tmp" if os.environ.get("VERCEL") else BASE_DIR, "chess.db")

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

STARTING_RATING = 1200
K_FACTOR = 32

# Admin credentials — set these as environment variables when you deploy.
# Defaults below are only for local testing; change them in production.
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "change-me")

# Time control (seconds per side) for tournament boards, by round.
# Group stage: 10 minutes each. Grand Final: 30 minutes each.
TIME_CONTROLS = {"1": 600, "2": 600, "3": 600, "final": 1800}

# --------------------------------------------------------------------------
# Tournament structure (from the Orisenc Inter-Regional Championship fixtures)
# --------------------------------------------------------------------------

TEAMS = [
    {"code": "A", "group": 1}, {"code": "B", "group": 1},
    {"code": "C", "group": 1}, {"code": "D", "group": 1},
    {"code": "E", "group": 2}, {"code": "F", "group": 2},
    {"code": "G", "group": 2}, {"code": "H", "group": 2},
]

# Each entry: (round, team_home, team_away, board, home_slot, away_slot)
GROUP_STAGE_FIXTURES = []

_ROUND_PAIRINGS = {
    "1": {
        ("A", "B"): [(1, 5), (2, 1), (3, 2), (4, 3), (5, 4)],
        ("C", "D"): [(1, 5), (2, 1), (3, 2), (4, 3), (5, 4)],
        ("E", "F"): [(1, 5), (2, 1), (3, 2), (4, 3), (5, 4)],
        ("G", "H"): [(1, 5), (2, 1), (3, 2), (4, 3), (5, 4)],
    },
    "2": {
        ("A", "C"): [(1, 4), (2, 5), (3, 1), (4, 2), (5, 3)],
        ("B", "D"): [(1, 4), (2, 5), (3, 1), (4, 2), (5, 3)],
        ("E", "G"): [(1, 4), (2, 5), (3, 1), (4, 2), (5, 3)],
        ("F", "H"): [(1, 4), (2, 5), (3, 1), (4, 2), (5, 3)],
    },
    "3": {
        ("A", "D"): [(1, 3), (2, 4), (3, 5), (4, 1), (5, 2)],
        ("B", "C"): [(1, 3), (2, 4), (3, 5), (4, 1), (5, 2)],
        ("E", "H"): [(1, 3), (2, 4), (3, 5), (4, 1), (5, 2)],
        ("F", "G"): [(1, 3), (2, 4), (3, 5), (4, 1), (5, 2)],
    },
}

for _round, _matchups in _ROUND_PAIRINGS.items():
    for (_home, _away), _boards in _matchups.items():
        for _board_num, (_home_slot, _away_slot) in enumerate(_boards, start=1):
            GROUP_STAGE_FIXTURES.append(
                (_round, _home, _away, _board_num, _home_slot, _away_slot)
            )


# --------------------------------------------------------------------------
# Database helpers
# --------------------------------------------------------------------------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            identifier TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL,
            rating INTEGER NOT NULL DEFAULT 1200,
            wins INTEGER NOT NULL DEFAULT 0,
            losses INTEGER NOT NULL DEFAULT 0,
            draws INTEGER NOT NULL DEFAULT 0,
            games_played INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS games (
            id TEXT PRIMARY KEY,
            white_id TEXT NOT NULL,
            black_id TEXT NOT NULL,
            result TEXT,
            pgn TEXT,
            started_at TEXT NOT NULL,
            ended_at TEXT
        )
        """
    )

    # --- tournament additions -------------------------------------------
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS teams (
            code TEXT PRIMARY KEY,
            group_no INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fixtures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round TEXT NOT NULL,
            team_home TEXT NOT NULL,
            team_away TEXT NOT NULL,
            board INTEGER NOT NULL,
            home_slot INTEGER NOT NULL,
            away_slot INTEGER NOT NULL,
            room_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            result TEXT
        )
        """
    )

    # Add team_code / board_slot columns to users if they don't exist yet
    existing_cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
    if "team_code" not in existing_cols:
        conn.execute("ALTER TABLE users ADD COLUMN team_code TEXT")
    if "board_slot" not in existing_cols:
        conn.execute("ALTER TABLE users ADD COLUMN board_slot INTEGER")

    # Persistent casual matchmaking is team-vs-team, not socket-vs-socket.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS matchmaking_queue (
            team_code TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            queued_at TEXT NOT NULL,
            FOREIGN KEY (team_code) REFERENCES teams(code),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS casual_matches (
            id TEXT PRIMARY KEY,
            white_team TEXT NOT NULL,
            black_team TEXT NOT NULL,
            white_id TEXT NOT NULL,
            black_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            winner TEXT,
            room_id TEXT UNIQUE,
            created_at TEXT NOT NULL,
            ended_at TEXT,
            FOREIGN KEY (white_team) REFERENCES teams(code),
            FOREIGN KEY (black_team) REFERENCES teams(code),
            FOREIGN KEY (white_id) REFERENCES users(id),
            FOREIGN KEY (black_id) REFERENCES users(id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_time ON matchmaking_queue(queued_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_matches_team_status ON casual_matches(white_team, black_team, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_matches_players_status ON casual_matches(white_id, black_id, status)")

    # Seed teams
    for t in TEAMS:
        conn.execute(
            "INSERT OR IGNORE INTO teams (code, group_no) VALUES (?, ?)",
            (t["code"], t["group"]),
        )

    # Seed group-stage fixtures (only once)
    existing = conn.execute("SELECT COUNT(*) c FROM fixtures").fetchone()["c"]
    if existing == 0:
        for (rnd, home, away, board, hslot, aslot) in GROUP_STAGE_FIXTURES:
            conn.execute(
                """INSERT INTO fixtures (round, team_home, team_away, board, home_slot, away_slot, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending')""",
                (rnd, home, away, board, hslot, aslot),
            )

    conn.commit()
    conn.close()


def get_or_create_user(identifier, display_name):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE identifier = ?", (identifier,)).fetchone()
    if row:
        return row
    user_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users (id, identifier, display_name, rating, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, identifier, display_name, STARTING_RATING, datetime.utcnow().isoformat()),
    )
    db.commit()
    return db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_id(user_id):
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def update_ratings(white_id, black_id, result):
    """result: 'white', 'black', or 'draw'"""
    db = get_db()
    white = db.execute("SELECT * FROM users WHERE id = ?", (white_id,)).fetchone()
    black = db.execute("SELECT * FROM users WHERE id = ?", (black_id,)).fetchone()

    r_white, r_black = white["rating"], black["rating"]
    expected_white = 1 / (1 + 10 ** ((r_black - r_white) / 400))
    expected_black = 1 - expected_white

    if result == "white":
        score_white, score_black = 1, 0
    elif result == "black":
        score_white, score_black = 0, 1
    else:
        score_white, score_black = 0.5, 0.5

    new_white_rating = round(r_white + K_FACTOR * (score_white - expected_white))
    new_black_rating = round(r_black + K_FACTOR * (score_black - expected_black))

    def bump(user_row, new_rating, score):
        win = 1 if score == 1 else 0
        loss = 1 if score == 0 else 0
        draw = 1 if score == 0.5 else 0
        db.execute(
            """UPDATE users SET rating = ?, wins = wins + ?, losses = losses + ?,
               draws = draws + ?, games_played = games_played + 1 WHERE id = ?""",
            (new_rating, win, loss, draw, user_row["id"]),
        )

    bump(white, new_white_rating, score_white)
    bump(black, new_black_rating, score_black)
    db.commit()

    return {
        "white_delta": new_white_rating - r_white,
        "black_delta": new_black_rating - r_black,
        "white_new": new_white_rating,
        "black_new": new_black_rating,
    }


# --------------------------------------------------------------------------
# In-memory live state (fine for a single-process internal tool)
# --------------------------------------------------------------------------

waiting_queue = []          # list of user_id waiting for a match
sid_to_user = {}            # socket id -> user_id
user_to_sid = {}            # user_id -> socket id
rooms = {}                  # room_id -> game state dict


def new_room(white_id, black_id, time_control=None):
    room_id = str(uuid.uuid4())[:8]
    rooms[room_id] = {
        "board": chess.Board(),
        "white": white_id,
        "black": black_id,
        "created_at": datetime.utcnow().isoformat(),
    }
    if time_control:
        rooms[room_id].update({
            "time_control": time_control,
            "white_clock": float(time_control),
            "black_clock": float(time_control),
            "turn_started_at": time.time(),
            "clock_active": True,
        })
    return room_id


def room_state(room_id):
    st = rooms[room_id]
    board = st["board"]
    data = {
        "room": room_id,
        "fen": board.fen(),
        "turn": "white" if board.turn == chess.WHITE else "black",
        "is_check": board.is_check(),
        "is_game_over": board.is_game_over(),
        "move_stack": [m.uci() for m in board.move_stack],
    }
    if "time_control" in st:
        now = time.time()
        is_white_turn = board.turn == chess.WHITE
        white_clock = st["white_clock"]
        black_clock = st["black_clock"]
        if st.get("clock_active"):
            elapsed = now - st["turn_started_at"]
            if is_white_turn:
                white_clock = max(0, white_clock - elapsed)
            else:
                black_clock = max(0, black_clock - elapsed)
        data["white_clock"] = round(white_clock)
        data["black_clock"] = round(black_clock)
        data["clock_active"] = st.get("clock_active", False)
    return data


def public_user(row):
    return {"id": row["id"], "name": row["display_name"], "rating": row["rating"]}


def player_team(user_id):
    """Resolve the player's assigned team only from the authenticated DB user."""
    return get_db().execute(
        "SELECT team_code FROM users WHERE id = ? AND team_code IS NOT NULL", (user_id,)
    ).fetchone()


def active_match_for_team(team_code):
    return get_db().execute(
        """SELECT * FROM casual_matches
           WHERE status = 'active' AND (white_team = ? OR black_team = ?)
           ORDER BY created_at DESC LIMIT 1""",
        (team_code, team_code),
    ).fetchone()


def match_payload(match, user_id):
    white = get_user_by_id(match["white_id"])
    black = get_user_by_id(match["black_id"])
    return {
        "match_id": match["id"], "room": match["room_id"],
        "white": public_user(white), "black": public_user(black),
        "white_team": match["white_team"], "black_team": match["black_team"],
        "your_color": "white" if match["white_id"] == user_id else "black",
    }


# --------------------------------------------------------------------------
# Tournament helpers
# --------------------------------------------------------------------------

room_to_fixture = {}  # room_id -> fixture_id, for tournament games only


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


def get_roster():
    """All users, with their team/board assignment if any."""
    db = get_db()
    return db.execute(
        "SELECT * FROM users ORDER BY team_code IS NULL, team_code, board_slot, display_name"
    ).fetchall()


def get_player_for_slot(team_code, slot):
    db = get_db()
    return db.execute(
        "SELECT * FROM users WHERE team_code = ? AND board_slot = ?", (team_code, slot)
    ).fetchone()


def get_fixtures_for_round(round_code):
    db = get_db()
    rows = db.execute(
        """SELECT * FROM fixtures WHERE round = ?
           ORDER BY team_home, team_away, board""",
        (round_code,),
    ).fetchall()
    fixtures = []
    for row in rows:
        home_player = get_player_for_slot(row["team_home"], row["home_slot"])
        away_player = get_player_for_slot(row["team_away"], row["away_slot"])
        fixtures.append({
            "id": row["id"],
            "round": row["round"],
            "team_home": row["team_home"],
            "team_away": row["team_away"],
            "board": row["board"],
            "home_slot": row["home_slot"],
            "away_slot": row["away_slot"],
            "home_player": home_player,
            "away_player": away_player,
            "room_id": row["room_id"],
            "status": row["status"],
            "result": row["result"],
        })
    return fixtures


def compute_standings(group_no):
    """Returns list of dicts per team: league_points, board_points, matches info."""
    db = get_db()
    team_codes = [t["code"] for t in TEAMS if t["group"] == group_no]
    stats = {c: {"code": c, "league_points": 0, "board_points": 0.0, "played": 0} for c in team_codes}

    # Group fixtures by (round, team_home, team_away) to evaluate each team match
    all_fixtures = db.execute(
        "SELECT * FROM fixtures WHERE team_home IN ({}) ".format(
            ",".join("?" * len(team_codes))
        ) + "ORDER BY round, team_home, team_away, board",
        team_codes,
    ).fetchall()

    matchups = {}
    for row in all_fixtures:
        key = (row["round"], row["team_home"], row["team_away"])
        matchups.setdefault(key, []).append(row)

    for (rnd, home, away), boards in matchups.items():
        if home not in stats or away not in stats:
            continue
        finished_boards = [b for b in boards if b["status"] == "finished"]
        home_board_pts = 0.0
        away_board_pts = 0.0
        for b in finished_boards:
            if b["result"] == "home":
                home_board_pts += 1
            elif b["result"] == "away":
                away_board_pts += 1
            else:
                home_board_pts += 0.5
                away_board_pts += 0.5

        stats[home]["board_points"] += home_board_pts
        stats[away]["board_points"] += away_board_pts

        if len(finished_boards) == len(boards) and boards:
            # whole match decided
            stats[home]["played"] += 1
            stats[away]["played"] += 1
            if home_board_pts > away_board_pts:
                stats[home]["league_points"] += 2
            elif away_board_pts > home_board_pts:
                stats[away]["league_points"] += 2
            else:
                stats[home]["league_points"] += 1
                stats[away]["league_points"] += 1

    ranked = sorted(
        stats.values(),
        key=lambda s: (-s["league_points"], -s["board_points"], s["code"]),
    )
    return ranked


# --------------------------------------------------------------------------
# HTTP routes
# --------------------------------------------------------------------------

@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        raw = request.form.get("identifier", "").strip()
        name = request.form.get("display_name", "").strip()
        if not raw:
            return render_template("login.html", error="Enter your Gmail address or a name.")
        identifier = raw.lower()
        display_name = name or raw.split("@")[0]
        user = get_or_create_user(identifier, display_name)
        session["user_id"] = user["id"]
        return redirect(url_for("lobby"))
    if session.get("user_id"):
        return redirect(url_for("lobby"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/lobby")
def lobby():
    if not session.get("user_id"):
        return redirect(url_for("login"))
    user = get_user_by_id(session["user_id"])
    if not user:
        session.clear()
        return redirect(url_for("login"))
    return render_template("lobby.html", user=user)


@app.route("/game/<room_id>")
def game(room_id):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if room_id not in rooms:
        return redirect(url_for("lobby"))
    user = get_user_by_id(session["user_id"])
    st = rooms[room_id]
    if not session.get("is_admin") and user["id"] not in (st["white"], st["black"]):
        return redirect(url_for("lobby"))
    white = get_user_by_id(st["white"])
    black = get_user_by_id(st["black"])
    color = "white" if st["white"] == user["id"] else "black"
    return render_template(
        "game.html", user=user, room_id=room_id, color=color,
        white=white, black=black,
    )


@app.route("/leaderboard")
def leaderboard():
    if not session.get("user_id"):
        return redirect(url_for("login"))
    db = get_db()
    rows = db.execute(
        "SELECT * FROM users WHERE games_played > 0 ORDER BY rating DESC, wins DESC LIMIT 100"
    ).fetchall()
    everyone = db.execute(
        "SELECT * FROM users ORDER BY rating DESC LIMIT 100"
    ).fetchall()
    return render_template("leaderboard.html", ranked=rows, everyone=everyone, user=get_user_by_id(session["user_id"]))


@app.route("/api/matchmaking/status")
def matchmaking_status():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "login required"}), 401
    team = player_team(user_id)
    if not team:
        return jsonify({"status": "unassigned"})
    match = active_match_for_team(team["team_code"])
    queued = get_db().execute("SELECT 1 FROM matchmaking_queue WHERE team_code = ?", (team["team_code"],)).fetchone()
    return jsonify({"status": "matched" if match else "searching" if queued else "idle", "team": team["team_code"], "match": match_payload(match, user_id) if match else None})


@app.route("/api/matchmaking/history")
def matchmaking_history():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "login required"}), 401
    rows = get_db().execute(
        """SELECT * FROM casual_matches WHERE white_id = ? OR black_id = ?
           ORDER BY created_at DESC LIMIT 50""", (user_id, user_id)
    ).fetchall()
    return jsonify({"matches": [dict(row) for row in rows]})


@app.route("/tournament")
def tournament_public():
    """Read-only standings + fixtures page, visible to any signed-in player."""
    if not session.get("user_id"):
        return redirect(url_for("login"))
    group1 = compute_standings(1)
    group2 = compute_standings(2)
    rounds = {
        "1": get_fixtures_for_round("1"),
        "2": get_fixtures_for_round("2"),
        "3": get_fixtures_for_round("3"),
        "final": get_fixtures_for_round("final"),
    }
    return render_template(
        "tournament.html", user=get_user_by_id(session["user_id"]),
        group1=group1, group2=group2, rounds=rounds,
    )


# --------------------------------------------------------------------------
# Admin routes
# --------------------------------------------------------------------------

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        return render_template("admin_login.html", error="Incorrect username or password.")
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    group1 = compute_standings(1)
    group2 = compute_standings(2)
    roster = get_roster()
    assigned = len([r for r in roster if r["team_code"]])
    return render_template(
        "admin_dashboard.html", group1=group1, group2=group2,
        assigned_count=assigned, total_count=len(roster),
    )


@app.route("/admin/roster", methods=["GET", "POST"])
@admin_required
def admin_roster():
    db = get_db()
    if request.method == "POST":
        user_id = request.form.get("user_id")
        team_code = request.form.get("team_code") or None
        raw_slot = request.form.get("board_slot") or None
        board_slot = int(raw_slot) if raw_slot and raw_slot.isdigit() else None
        valid_team = team_code in {team["code"] for team in TEAMS} if team_code else True
        valid_slot = board_slot is None or 1 <= board_slot <= 5
        duplicate = db.execute(
            "SELECT 1 FROM users WHERE team_code = ? AND board_slot = ? AND id <> ?",
            (team_code, board_slot, user_id),
        ).fetchone() if team_code and board_slot else None
        if valid_team and valid_slot and not duplicate:
            db.execute(
                "UPDATE users SET team_code = ?, board_slot = ? WHERE id = ?",
                (team_code, board_slot, user_id),
            )
            db.commit()
        return redirect(url_for("admin_roster"))
    roster = get_roster()
    return render_template("admin_roster.html", roster=roster, teams=TEAMS)


@app.route("/admin/fixtures/<round_code>")
@admin_required
def admin_fixtures(round_code):
    fixtures = get_fixtures_for_round(round_code)
    return render_template("admin_fixtures.html", fixtures=fixtures, round_code=round_code)


@app.route("/admin/fixtures/<int:fixture_id>/start", methods=["POST"])
@admin_required
def admin_start_fixture(fixture_id):
    db = get_db()
    fixture = db.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
    if not fixture:
        return redirect(url_for("admin_dashboard"))

    home_player = get_player_for_slot(fixture["team_home"], fixture["home_slot"])
    away_player = get_player_for_slot(fixture["team_away"], fixture["away_slot"])
    if not home_player or not away_player:
        return redirect(url_for("admin_fixtures", round_code=fixture["round"]))

    # Home team plays White, away team plays Black (fixed, not randomized,
    # since this is an organized team match rather than casual matchmaking).
    time_control = TIME_CONTROLS.get(fixture["round"], 600)
    room_id = new_room(home_player["id"], away_player["id"], time_control=time_control)
    room_to_fixture[room_id] = fixture_id

    db.execute(
        "UPDATE fixtures SET room_id = ?, status = 'live' WHERE id = ?",
        (room_id, fixture_id),
    )
    db.commit()
    return redirect(url_for("admin_watch", room_id=room_id))


@app.route("/admin/watch/<room_id>")
@admin_required
def admin_watch(room_id):
    if room_id not in rooms:
        return redirect(url_for("admin_dashboard"))
    st = rooms[room_id]
    white = get_user_by_id(st["white"])
    black = get_user_by_id(st["black"])
    fixture_id = room_to_fixture.get(room_id)
    fixture = None
    if fixture_id:
        fixture = get_db().execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
    return render_template("admin_watch.html", room_id=room_id, white=white, black=black, fixture=fixture)


@app.route("/admin/final/setup", methods=["POST"])
@admin_required
def admin_setup_final():
    """Create the 5-board Grand Final fixture set between the two group winners."""
    home_team = request.form.get("team_home")
    away_team = request.form.get("team_away")
    db = get_db()
    existing = db.execute("SELECT COUNT(*) c FROM fixtures WHERE round = 'final'").fetchone()["c"]
    if existing == 0 and home_team and away_team:
        for board in range(1, 6):
            db.execute(
                """INSERT INTO fixtures (round, team_home, team_away, board, home_slot, away_slot, status)
                   VALUES ('final', ?, ?, ?, ?, ?, 'pending')""",
                (home_team, away_team, board, board, board),
            )
        db.commit()
    return redirect(url_for("admin_fixtures", round_code="final"))


# --------------------------------------------------------------------------
# Socket.IO events
# --------------------------------------------------------------------------

@socketio.on("connect")
def on_connect():
    user_id = session.get("user_id")
    if not user_id and not session.get("is_admin"):
        return False
    if user_id:
        print(f"[connect] user={user_id} pid={os.getpid()}", flush=True)
        sid_to_user[request.sid] = user_id
        user_to_sid[user_id] = request.sid


@socketio.on("disconnect")
def on_disconnect():
    user_id = sid_to_user.pop(request.sid, None)
    # Note: we deliberately do NOT remove the user from waiting_queue here.
    # Render's free tier (and some proxies) cycle long-polling connections
    # every 30-100+ seconds, which looks like a disconnect even though the
    # client immediately reconnects. Evicting on every disconnect meant two
    # people searching around the same time could miss each other if either
    # connection happened to cycle in between. Stale queue entries (someone
    # who left for good) are cleaned up lazily in find_match instead.
    if user_id and user_to_sid.get(user_id) == request.sid:
        user_to_sid.pop(user_id, None)


@socketio.on("find_match")
def on_find_match():
    user_id = session.get("user_id")
    if not user_id:
        return
    team = player_team(user_id)
    if not team:
        emit("matchmaking_error", {"reason": "An admin must assign you to a team before matchmaking."})
        return
    team_code = team["team_code"]
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        active = active_match_for_team(team_code)
        if active:
            db.commit()
            room_id = active["room_id"]
            join_room(room_id)
            emit("match_found", match_payload(active, user_id))
            return
        queued = db.execute("SELECT * FROM matchmaking_queue WHERE team_code = ?", (team_code,)).fetchone()
        if queued and queued["user_id"] == user_id:
            db.commit()
            emit("searching", {"status": "searching", "team": team_code})
            return
        opponent = db.execute(
            """SELECT q.*, u.team_code FROM matchmaking_queue q JOIN users u ON u.id = q.user_id
               WHERE q.team_code <> ? ORDER BY q.queued_at LIMIT 1""", (team_code,)
        ).fetchone()
        if opponent:
            pair = [(user_id, team_code), (opponent["user_id"], opponent["team_code"])]
            random.shuffle(pair)
            (white_id, white_team), (black_id, black_team) = pair
            room_id = new_room(white_id, black_id)
            match_id = str(uuid.uuid4())
            db.execute("DELETE FROM matchmaking_queue WHERE team_code IN (?, ?)", (team_code, opponent["team_code"]))
            db.execute(
                """INSERT INTO casual_matches
                   (id, white_team, black_team, white_id, black_id, room_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (match_id, white_team, black_team, white_id, black_id, room_id, datetime.utcnow().isoformat()),
            )
            db.commit()
            join_room(room_id)
            match = db.execute("SELECT * FROM casual_matches WHERE id = ?", (match_id,)).fetchone()
            for uid in (white_id, black_id):
                sid = user_to_sid.get(uid)
                if sid:
                    socketio.emit("match_found", match_payload(match, uid), to=sid)
        else:
            db.execute(
                "INSERT OR REPLACE INTO matchmaking_queue (team_code, user_id, queued_at) VALUES (?, ?, ?)",
                (team_code, user_id, datetime.utcnow().isoformat()),
            )
            db.commit()
            emit("searching", {"status": "searching", "team": team_code})
    except sqlite3.Error:
        db.rollback()
        emit("matchmaking_error", {"reason": "Matchmaking is temporarily unavailable. Please try again."})


@socketio.on("cancel_search")
def on_cancel_search():
    user_id = session.get("user_id")
    team = player_team(user_id) if user_id else None
    if team:
        db = get_db()
        db.execute("DELETE FROM matchmaking_queue WHERE team_code = ? AND user_id = ?", (team["team_code"], user_id))
        db.commit()
    emit("search_cancelled", {})


@socketio.on("match_status")
def on_match_status():
    user_id = session.get("user_id")
    team = player_team(user_id) if user_id else None
    match = active_match_for_team(team["team_code"]) if team else None
    emit("match_status", match_payload(match, user_id) if match else {"status": "idle"})


@socketio.on("join_game")
def on_join_game(data):
    user_id = session.get("user_id")
    room_id = data.get("room")
    if room_id in rooms and user_id:
        st = rooms[room_id]
        if session.get("is_admin") or user_id in (st["white"], st["black"]):
            join_room(room_id)
            emit("state_update", room_state(room_id), room=room_id)
        else:
            emit("move_rejected", {"reason": "not a player in this game"}, room=request.sid)


@socketio.on("move")
def on_move(data):
    user_id = session.get("user_id")
    room_id = data.get("room")
    uci = data.get("uci")
    if room_id not in rooms or not user_id:
        return
    st = rooms[room_id]
    board = st["board"]

    is_white_turn = board.turn == chess.WHITE
    mover_expected = st["white"] if is_white_turn else st["black"]
    if user_id != mover_expected:
        emit("move_rejected", {"reason": "not your turn"}, room=request.sid)
        return

    # Clock check: has this player already run out of time?
    mover_key = "white_clock" if is_white_turn else "black_clock"
    remaining = None
    now = time.time()
    if st.get("clock_active") and "time_control" in st:
        elapsed = now - st["turn_started_at"]
        remaining = st[mover_key] - elapsed
        if remaining <= 0:
            st[mover_key] = 0
            st["clock_active"] = False
            finish_game(room_id, forced_result="black" if is_white_turn else "white", reason="timeout")
            return

    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        emit("move_rejected", {"reason": "malformed move"}, room=request.sid)
        return

    if move not in board.legal_moves:
        emit("move_rejected", {"reason": "illegal move"}, room=request.sid)
        return

    # Deduct the time this player just used, then hand the clock to the opponent
    if "time_control" in st and remaining is not None:
        st[mover_key] = remaining
        st["turn_started_at"] = now

    board.push(move)
    emit("state_update", room_state(room_id), room=room_id)

    if board.is_game_over():
        finish_game(room_id)


def finish_game(room_id, forced_result=None, reason="checkmate"):
    st = rooms.get(room_id)
    if not st:
        return
    st["clock_active"] = False  # stop the clock regardless of why the game ended
    board = st["board"]

    if forced_result:
        result = forced_result
    elif board.is_checkmate():
        result = "white" if board.turn == chess.BLACK else "black"
    else:
        result = "draw"  # stalemate, insufficient material, repetition, 50-move

    fixture_id = room_to_fixture.get(room_id)

    if fixture_id:
        # Tournament board — record into the fixtures table instead of the
        # casual Elo ladder. Home team = white, away team = black (see
        # admin_start_fixture), so map white/black -> home/away directly.
        fixture_result = {"white": "home", "black": "away", "draw": "draw"}[result]
        db = get_db()
        db.execute(
            "UPDATE fixtures SET status = 'finished', result = ? WHERE id = ?",
            (fixture_result, fixture_id),
        )
        db.commit()
        room_to_fixture.pop(room_id, None)

        socketio.emit(
            "game_over",
            {"result": result, "reason": reason, "tournament": True},
            room=room_id,
        )
        return

    deltas = update_ratings(st["white"], st["black"], result)

    db = get_db()
    match = db.execute("SELECT * FROM casual_matches WHERE room_id = ? AND status = 'active'", (room_id,)).fetchone()
    if match:
        winner = result if result in ("white", "black") else "draw"
        db.execute(
            "UPDATE casual_matches SET status = 'finished', winner = ?, ended_at = ? WHERE id = ?",
            (winner, datetime.utcnow().isoformat(), match["id"]),
        )
    db.execute(
        "INSERT INTO games (id, white_id, black_id, result, pgn, started_at, ended_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            room_id,
            st["white"],
            st["black"],
            result,
            " ".join(m.uci() for m in board.move_stack),
            st["created_at"],
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()

    socketio.emit(
        "game_over",
        {
            "result": result,
            "reason": reason,
            "white_delta": deltas["white_delta"],
            "black_delta": deltas["black_delta"],
            "white_new": deltas["white_new"],
            "black_new": deltas["black_new"],
        },
        room=room_id,
    )


@socketio.on("resign")
def on_resign(data):
    user_id = session.get("user_id")
    room_id = data.get("room")
    if room_id not in rooms or not user_id:
        return
    st = rooms[room_id]
    if user_id == st["white"]:
        finish_game(room_id, forced_result="black", reason="resignation")
    elif user_id == st["black"]:
        finish_game(room_id, forced_result="white", reason="resignation")


@socketio.on("offer_draw")
def on_offer_draw(data):
    room_id = data.get("room")
    user_id = session.get("user_id")
    if room_id not in rooms:
        return
    emit("draw_offered", {"from": user_id}, room=room_id, include_self=False)


@socketio.on("accept_draw")
def on_accept_draw(data):
    room_id = data.get("room")
    if room_id not in rooms:
        return
    finish_game(room_id, forced_result="draw", reason="agreement")


# --------------------------------------------------------------------------
# Entrypoint
# --------------------------------------------------------------------------

def clock_watchdog():
    """Runs continuously in the background. Catches the case where a player's
    clock runs out but nobody makes a move afterward (so on_move never fires
    to notice it) — e.g. they simply stop responding."""
    while True:
        socketio.sleep(1)
        with app.app_context():
            now = time.time()
            for room_id, st in list(rooms.items()):
                if not st.get("clock_active"):
                    continue
                board = st["board"]
                if board.is_game_over():
                    continue
                is_white_turn = board.turn == chess.WHITE
                mover_key = "white_clock" if is_white_turn else "black_clock"
                remaining = st[mover_key] - (now - st["turn_started_at"])
                if remaining <= 0:
                    st[mover_key] = 0
                    st["clock_active"] = False
                    winner = "black" if is_white_turn else "white"
                    finish_game(room_id, forced_result=winner, reason="timeout")


init_db()
socketio.start_background_task(clock_watchdog)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    socketio.run(app, host="0.0.0.0", port=port, debug=debug, use_reloader=False, allow_unsafe_werkzeug=True)
