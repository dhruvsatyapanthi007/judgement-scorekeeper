#!/usr/bin/env python3
"""Judgement, Kaadi Tiri & Cambo scorekeeper: a tiny local server backed by SQLite.

Run:  python3 server.py            -> http://127.0.0.1:8765
      python3 server.py --host 0.0.0.0   (open it from a tablet/phone on the same Wi-Fi)

No third-party packages needed. Scores live in
~/Library/Application Support/Judgement/judgement.db (shared with the desktop app).
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# When packaged by PyInstaller, bundled files live under sys._MEIPASS
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA_DIR = Path(os.environ.get("JUDGEMENT_DATA_DIR") or Path.home() / "Library" / "Application Support" / "Judgement")
DB_PATH = DATA_DIR / "judgement.db"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/chart.umd.min.js": ("chart.umd.min.js", "application/javascript"),
}
TRUMPS = ["spades", "diamonds", "clubs", "hearts"]  # no no-trump round
RANKS = ["A", "K", "Q", "J", "10", "9", "8", "7", "6", "5", "4", "3", "2"]
DEFAULT_EMOJIS = ["🦁", "🐯", "🐼", "🦊", "🐸", "🐵", "🦄", "🐙", "🐧", "🐨"]

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS games (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  max_cards INTEGER NOT NULL,
  repeat_peak INTEGER NOT NULL DEFAULT 1,
  miss_rule TEXT NOT NULL DEFAULT 'zero',
  kind TEXT NOT NULL DEFAULT 'judgement',     -- 'judgement', 'kaadi_tiri' or 'cambo' (Cambo keeps its target score in max_cards,
                                              -- Kaadi Tiri its number of hands, 0 = no limit)
  ended INTEGER NOT NULL DEFAULT 0            -- Judgement: ended early by hand (the rounds left aren't played)
);
CREATE TABLE IF NOT EXISTS players (
  id INTEGER PRIMARY KEY,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  seat INTEGER NOT NULL,
  name TEXT NOT NULL,
  emoji TEXT,
  profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL   -- which saved player this is
);
CREATE TABLE IF NOT EXISTS rounds (
  id INTEGER PRIMARY KEY,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  round_no INTEGER NOT NULL,
  cards INTEGER NOT NULL,
  trump TEXT NOT NULL,
  dealer_seat INTEGER NOT NULL,
  first_seat INTEGER NOT NULL,
  UNIQUE (game_id, round_no)
);
CREATE TABLE IF NOT EXISTS entries (
  round_id INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
  player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  bid INTEGER,
  tricks INTEGER,
  score INTEGER,
  PRIMARY KEY (round_id, player_id)
);
-- Kaadi Tiri: one row per hand played
CREATE TABLE IF NOT EXISTS kt_rounds (
  id INTEGER PRIMARY KEY,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  bidder_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  bid INTEGER NOT NULL,
  won INTEGER NOT NULL,
  trump TEXT,
  called TEXT NOT NULL DEFAULT '[]',  -- partner cards called: [{"rank","suit","nth"}], nth 1/2 for two decks
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS kt_partners (
  round_id INTEGER NOT NULL REFERENCES kt_rounds(id) ON DELETE CASCADE,
  player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  PRIMARY KEY (round_id, player_id)
);
-- Saved players: one per person; players in each game point here (players.profile_id)
CREATE TABLE IF NOT EXISTS profiles (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- @handle: tells apart people with the same name
  name TEXT NOT NULL COLLATE NOCASE,
  emoji TEXT,
  nickname TEXT,                                  -- optional: what everyone calls them
  note TEXT,                                      -- optional: e.g. "cousin from Surat"
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  favorite INTEGER NOT NULL DEFAULT 0               -- starred: shown as a quick pick when setting up a game
);
-- Cambo: one row per round; totals = {"player_id": card total}, caller = who called Cambo (NULL if nobody did)
CREATE TABLE IF NOT EXISTS cb_rounds (
  id INTEGER PRIMARY KEY,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  caller_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
  totals TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

# The saved-players table on its own, for rebuilding it in older databases
_i = SCHEMA.index("CREATE TABLE IF NOT EXISTS profiles")
PROFILES_SQL = SCHEMA[_i:SCHEMA.index(");", _i) + 2]


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def schedule(max_cards, repeat_peak):
    up = list(range(1, max_cards + 1))
    down = list(range(max_cards if repeat_peak else max_cards - 1, 0, -1))
    return up + down


def score_for(bid, tricks, miss_rule):
    """Hit = bid with a 5 appended (0 -> 05, 3 -> 35, 12 -> 125). Miss = 0 or negative."""
    if bid is None or tricks is None:
        return None
    hit = bid * 10 + 5
    if bid == tricks:
        return hit
    return -hit if miss_rule == "negative" else 0


def kt_scores(player_ids, bidder_id, partner_ids, bid, won):
    """Kaadi Tiri: bidder wins -> bidder +2x, each partner +x. Bidder loses -> bidder -x. Everyone else 0."""
    scores = {pid: 0 for pid in player_ids}
    if won:
        scores[bidder_id] = 2 * bid
        for pid in partner_ids:
            scores[pid] = bid
    else:
        scores[bidder_id] = -bid
    return scores


def kt_rounds(conn, gid, player_ids):
    out = []
    for i, r in enumerate(conn.execute("SELECT * FROM kt_rounds WHERE game_id=? ORDER BY id", (gid,)).fetchall()):
        partners = [x[0] for x in conn.execute("SELECT player_id FROM kt_partners WHERE round_id=?", (r["id"],))]
        sc = kt_scores(player_ids, r["bidder_id"], partners, r["bid"], r["won"])
        out.append({"id": r["id"], "round_no": i + 1, "bidder_id": r["bidder_id"], "bid": r["bid"],
                    "won": bool(r["won"]), "trump": r["trump"], "partners": partners,
                    "called": json.loads(r["called"] or "[]"),
                    "scores": {str(k): v for k, v in sc.items()}})
    return out


KT_DEFAULT_HANDS = 10


def kt_hands_limit(v):
    try:
        v = int(v or 0)
    except (TypeError, ValueError):
        raise ApiError("Enter the number of hands")
    if not 0 <= v <= 200:
        raise ApiError("Play between 1 and 200 hands")
    return v


def kt_game(conn, gid):
    g = conn.execute("SELECT * FROM games WHERE id=? AND kind='kaadi_tiri'", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    return g


def kt_played(conn, gid):
    return conn.execute("SELECT COUNT(*) FROM kt_rounds WHERE game_id=?", (gid,)).fetchone()[0]


def set_kt_hands(conn, gid, body):
    """Change how many hands a Kaadi Tiri game lasts (0 = no limit). Can't go below the hands already played."""
    kt_game(conn, gid)
    hands, played = kt_hands_limit(body.get("hands")), kt_played(conn, gid)
    if hands and hands < played:
        raise ApiError(f"{played} hands are already played")
    conn.execute("UPDATE games SET max_cards=?, ended=0 WHERE id=?", (hands, gid))   # more hands picks a stopped game back up
    conn.commit()
    return load_game(conn, gid)


def save_kt_round(conn, gid, body, rid=None):
    g = kt_game(conn, gid)
    if rid is None and g["ended"]:
        raise ApiError("This game was stopped. Resume it to keep playing.")
    if rid is None and g["max_cards"] and kt_played(conn, gid) >= g["max_cards"]:
        raise ApiError(f"All {g['max_cards']} hands are played. Add more hands to keep going.")
    players = {r[0] for r in conn.execute("SELECT id FROM players WHERE game_id=?", (gid,))}
    bidder = int(body["bidder_id"])
    bid = int(body["bid"])
    partners = sorted({int(x) for x in body.get("partner_ids", [])})
    won = body.get("won")
    trump = body.get("trump") or None
    if bidder not in players:
        raise ApiError("Pick who made the bid")
    if not 1 <= bid <= 10000:
        raise ApiError("Enter the points asked")
    if any(p not in players for p in partners) or bidder in partners:
        raise ApiError("Partners must be other players in this game")
    if won not in (True, False):
        raise ApiError("Say whether the bidder won")
    if trump is not None and trump not in TRUMPS:
        raise ApiError("Unknown trump suit")
    max_partners = -(-len(players) // 2)  # ceil(n/2)
    called = []
    for c in body.get("called") or []:
        card = {"rank": str(c.get("rank")), "suit": c.get("suit"), "nth": int(c.get("nth") or 1)}
        if card["rank"] not in RANKS or card["suit"] not in TRUMPS or card["nth"] not in (1, 2):
            raise ApiError("Unknown called card")
        if any(card == {k: d[k] for k in ("rank", "suit", "nth")} for d in called):
            raise ApiError("That card is already called")
        holder = c.get("player_id")
        if holder is not None:
            holder = int(holder)
            if holder not in players:
                raise ApiError("The card's holder must be a player in this game")
        card["player_id"] = holder
        called.append(card)
    # Partners are whoever turned up holding a called card (the bidder holding one doesn't count)
    partners = sorted(set(partners) | {c["player_id"] for c in called if c["player_id"] is not None} - {bidder})
    if len(partners) > max_partners:
        raise ApiError(f"At most {max_partners} partners with {len(players)} players")
    if len(called) > max_partners:
        raise ApiError(f"At most {max_partners} cards can be called with {len(players)} players")
    called_json = json.dumps(called)
    if rid is None:
        rid = conn.execute("INSERT INTO kt_rounds(game_id, bidder_id, bid, won, trump, called) VALUES (?,?,?,?,?,?)",
                           (gid, bidder, bid, int(won), trump, called_json)).lastrowid
    else:
        cur = conn.execute("UPDATE kt_rounds SET bidder_id=?, bid=?, won=?, trump=?, called=? WHERE id=? AND game_id=?",
                           (bidder, bid, int(won), trump, called_json, rid, gid))
        if not cur.rowcount:
            raise ApiError("Round not found", 404)
        conn.execute("DELETE FROM kt_partners WHERE round_id=?", (rid,))
    for pid in partners:
        conn.execute("INSERT INTO kt_partners(round_id, player_id) VALUES (?,?)", (rid, pid))
    conn.commit()
    return load_game(conn, gid)


CB_PENALTY = 10      # a Cambo caller who isn't lowest adds this to their total
CB_DEFAULT_TARGET = 100


def cb_points(totals, caller):
    """Cambo: if the caller is lowest (a tie counts) they score 0 and everyone else their card total.
    If the caller isn't lowest they score their total + 10 and everyone else 0. Nobody called: everyone
    scores their total. Returns (points, caller_ok, lowest players)."""
    low = min(totals.values())
    lowest = sorted(pid for pid, t in totals.items() if t == low)
    caller_ok = caller is not None and totals.get(caller) == low
    if caller is None:
        points = dict(totals)
    elif caller_ok:
        points = {pid: 0 if pid == caller else t for pid, t in totals.items()}
    else:
        points = {pid: t + CB_PENALTY if pid == caller else 0 for pid, t in totals.items()}
    return points, caller_ok, lowest


def cb_rounds(conn, gid, player_ids):
    out = []
    for i, r in enumerate(conn.execute("SELECT * FROM cb_rounds WHERE game_id=? ORDER BY id", (gid,)).fetchall()):
        raw = {int(k): v for k, v in json.loads(r["totals"]).items()}
        totals = {pid: raw.get(pid, 0) for pid in player_ids}
        points, ok, lowest = cb_points(totals, r["caller_id"])
        out.append({"id": r["id"], "round_no": i + 1, "caller_id": r["caller_id"], "caller_ok": ok, "lowest": lowest,
                    "totals": {str(k): v for k, v in totals.items()}, "points": {str(k): v for k, v in points.items()}})
    return out


def cb_standing(conn, g, player_ids):
    """Running points per player and whether the game is over (someone reached the target)."""
    rounds = cb_rounds(conn, g["id"], player_ids)
    run = {pid: sum(r["points"][str(pid)] for r in rounds) for pid in player_ids}
    target = g["max_cards"] or CB_DEFAULT_TARGET
    return rounds, run, bool(rounds) and max(run.values()) >= target


def save_cb_round(conn, gid, body, rid=None):
    g = conn.execute("SELECT * FROM games WHERE id=? AND kind='cambo'", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    if rid is None and g["ended"]:
        raise ApiError("This game was stopped. Resume it to keep playing.")
    players = [r[0] for r in conn.execute("SELECT id FROM players WHERE game_id=? ORDER BY seat", (gid,))]
    raw = body.get("totals") or {}
    totals = {}
    for pid in players:
        v = raw.get(str(pid), raw.get(pid))
        if v is None or v == "":
            raise ApiError("Enter every player's card total")
        v = int(v)
        if not 0 <= v <= 200:
            raise ApiError("Card totals must be between 0 and 200")
        totals[pid] = v
    caller = body.get("caller_id")
    caller = None if caller in (None, "") else int(caller)
    if caller is not None and caller not in players:
        raise ApiError("The caller must be a player in this game")
    if rid is None:
        _, _, over = cb_standing(conn, g, players)
        if over:
            raise ApiError("This game is over: someone reached the target")
        conn.execute("INSERT INTO cb_rounds(game_id, caller_id, totals) VALUES (?,?,?)", (gid, caller, json.dumps(totals)))
    else:
        cur = conn.execute("UPDATE cb_rounds SET caller_id=?, totals=? WHERE id=? AND game_id=?",
                           (caller, json.dumps(totals), rid, gid))
        if not cur.rowcount:
            raise ApiError("Round not found", 404)
    conn.commit()
    return load_game(conn, gid)


def clean_emoji(v):
    v = str(v or "").strip()
    return v[:8] if v else None


def sync_emojis(conn, where="1", args=()):
    """A player's emoji belongs to their saved player: copy it onto every game they're in."""
    conn.execute(f"""UPDATE players SET emoji=(SELECT emoji FROM profiles WHERE profiles.id=players.profile_id)
                     WHERE profile_id IS NOT NULL AND ({where})
                       AND (SELECT emoji FROM profiles WHERE profiles.id=players.profile_id) IS NOT NULL""", args)


def set_emoji(conn, gid, pid, body):
    """Changing an emoji inside a game changes it for that player everywhere (their saved player and all games)."""
    emoji = clean_emoji(body.get("emoji"))
    if not emoji:
        raise ApiError("Pick an emoji")
    pl = conn.execute("SELECT * FROM players WHERE id=? AND game_id=?", (pid, gid)).fetchone()
    if not pl:
        raise ApiError("Player not found", 404)
    if pl["profile_id"]:
        conn.execute("UPDATE profiles SET emoji=? WHERE id=?", (emoji, pl["profile_id"]))
        sync_emojis(conn, "profile_id=?", (pl["profile_id"],))
    else:
        conn.execute("UPDATE players SET emoji=? WHERE id=?", (emoji, pid))
    conn.commit()
    return load_game(conn, gid)


class ApiError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def load_game(conn, gid):
    g = conn.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    players = [dict(r) for r in conn.execute(
        """SELECT p.id, p.seat, p.name, p.emoji, p.profile_id, pr.username FROM players p
           LEFT JOIN profiles pr ON pr.id=p.profile_id WHERE p.game_id=? ORDER BY p.seat""", (gid,))]
    if g["kind"] == "kaadi_tiri":
        return {"game": {**dict(g), "hands": g["max_cards"]}, "players": players,
                "rounds": kt_rounds(conn, gid, [p["id"] for p in players])}
    if g["kind"] == "cambo":
        return {"game": {**dict(g), "target": g["max_cards"] or CB_DEFAULT_TARGET, "penalty": CB_PENALTY}, "players": players,
                "rounds": cb_rounds(conn, gid, [p["id"] for p in players])}
    rounds = []
    for r in conn.execute("SELECT * FROM rounds WHERE game_id=? ORDER BY round_no", (gid,)):
        rd = dict(r)
        rd["entries"] = {
            str(e["player_id"]): {"bid": e["bid"], "tricks": e["tricks"], "score": e["score"]}
            for e in conn.execute("SELECT * FROM entries WHERE round_id=?", (r["id"],))
        }
        rounds.append(rd)
    return {"game": dict(g), "players": players, "rounds": rounds}


def list_games(conn):
    out = []
    for g in conn.execute("SELECT * FROM games ORDER BY id DESC").fetchall():
        if g["kind"] == "kaadi_tiri":
            plist = [dict(p) for p in conn.execute(
                "SELECT id, name, emoji, seat FROM players WHERE game_id=? ORDER BY seat", (g["id"],))]
            rounds = kt_rounds(conn, g["id"], [p["id"] for p in plist])
            for p in plist:
                p["total"] = sum(r["scores"][str(p["id"])] for r in rounds)
            plist.sort(key=lambda p: (-p["total"], p["seat"]))
            out.append({**dict(g), "players": [{"name": p["name"], "emoji": p["emoji"], "total": p["total"]} for p in plist],
                        "rounds_total": g["max_cards"] or None, "rounds_done": len(rounds),
                        "finished": (bool(g["max_cards"]) and len(rounds) >= g["max_cards"]) or bool(g["ended"] and rounds)})
            continue
        if g["kind"] == "cambo":
            plist = [dict(p) for p in conn.execute(
                "SELECT id, name, emoji, seat FROM players WHERE game_id=? ORDER BY seat", (g["id"],))]
            rounds, run, over = cb_standing(conn, g, [p["id"] for p in plist])
            plist.sort(key=lambda p: (run[p["id"]], p["seat"]))   # lowest score leads
            out.append({**dict(g), "players": [{"name": p["name"], "emoji": p["emoji"], "total": run[p["id"]]} for p in plist],
                        "rounds_total": None, "rounds_done": len(rounds), "finished": over or bool(g["ended"] and rounds)})
            continue
        players = conn.execute(
            """SELECT p.name, p.emoji, COALESCE(SUM(e.score),0) AS total FROM players p
               LEFT JOIN entries e ON e.player_id = p.id
               WHERE p.game_id=? GROUP BY p.id ORDER BY total DESC, p.seat""", (g["id"],)).fetchall()
        total_rounds = conn.execute("SELECT COUNT(*) FROM rounds WHERE game_id=?", (g["id"],)).fetchone()[0]
        done = conn.execute(
            """SELECT COUNT(*) FROM rounds r WHERE r.game_id=? AND NOT EXISTS (
                 SELECT 1 FROM players p LEFT JOIN entries e ON e.player_id=p.id AND e.round_id=r.id
                 WHERE p.game_id=r.game_id AND e.tricks IS NULL)""", (g["id"],)).fetchone()[0]
        out.append({**dict(g), "players": [dict(p) for p in players],
                    "rounds_total": total_rounds, "rounds_done": done,
                    "finished": (total_rounds > 0 and done == total_rounds) or bool(g["ended"] and done)})
    return out


def create_game(conn, body):
    raw = [p if isinstance(p, dict) else {"name": p} for p in body.get("players", [])]
    raw = [p for p in raw if str(p.get("name") or "").strip()]
    names = [str(p["name"]).strip() for p in raw]
    emojis = [clean_emoji(p.get("emoji")) or DEFAULT_EMOJIS[i % len(DEFAULT_EMOJIS)] for i, p in enumerate(raw)]
    kind = body.get("kind") if body.get("kind") in ("kaadi_tiri", "cambo") else "judgement"
    if not (3 if kind == "kaadi_tiri" else 2) <= len(names) <= 10:
        raise ApiError(f"Add between {3 if kind == 'kaadi_tiri' else 2} and 10 players")
    # Two people may share a name only if each was picked as a different saved player (their usernames tell them apart)
    for n in {x.lower() for x in names}:
        same = [p for p in raw if str(p["name"]).strip().lower() == n]
        if len(same) > 1 and any(p.get("profile_id") is None for p in same):
            raise ApiError(f"More than one player is called {same[0]['name'].strip()}. Pick each of them from the player list so it's clear who's who.")
    if kind == "kaadi_tiri":
        name = str(body.get("name") or "").strip() or "Kaadi Tiri night"
        hands = kt_hands_limit(body.get("hands", KT_DEFAULT_HANDS))
        gid = conn.execute("INSERT INTO games(name, max_cards, kind) VALUES (?,?,'kaadi_tiri')", (name, hands)).lastrowid
        for seat, pname in enumerate(names):
            conn.execute("INSERT INTO players(game_id, seat, name, emoji) VALUES (?,?,?,?)",
                         (gid, seat, pname, emojis[seat]))
        link_profiles(conn, gid, raw)
        conn.commit()
        return load_game(conn, gid)
    if kind == "cambo":
        name = str(body.get("name") or "").strip() or "Cambo night"
        target = int(body.get("target") or CB_DEFAULT_TARGET)
        if not 10 <= target <= 1000:
            raise ApiError("Play to between 10 and 1000 points")
        gid = conn.execute("INSERT INTO games(name, max_cards, kind) VALUES (?,?,'cambo')", (name, target)).lastrowid
        for seat, pname in enumerate(names):
            conn.execute("INSERT INTO players(game_id, seat, name, emoji) VALUES (?,?,?,?)",
                         (gid, seat, pname, emojis[seat]))
        link_profiles(conn, gid, raw)
        conn.commit()
        return load_game(conn, gid)
    n = len(names)
    limit = 52 // n
    max_cards = int(body.get("max_cards") or limit)
    if not 1 <= max_cards <= limit:
        raise ApiError(f"Max cards must be between 1 and {limit} for {n} players")
    repeat_peak = 1 if body.get("repeat_peak", True) else 0
    miss_rule = "negative" if body.get("miss_rule") == "negative" else "zero"
    first_dealer = int(body.get("first_dealer", 0)) % n
    name = str(body.get("name") or "").strip() or "Judgement night"

    cur = conn.execute("INSERT INTO games(name, max_cards, repeat_peak, miss_rule) VALUES (?,?,?,?)",
                       (name, max_cards, repeat_peak, miss_rule))
    gid = cur.lastrowid
    for seat, pname in enumerate(names):
        conn.execute("INSERT INTO players(game_id, seat, name, emoji) VALUES (?,?,?,?)",
                     (gid, seat, pname, emojis[seat]))
    link_profiles(conn, gid, raw)
    for i, cards in enumerate(schedule(max_cards, repeat_peak)):
        dealer = (first_dealer + i) % n
        conn.execute(
            "INSERT INTO rounds(game_id, round_no, cards, trump, dealer_seat, first_seat) VALUES (?,?,?,?,?,?)",
            (gid, i + 1, cards, TRUMPS[i % 4], dealer, (dealer + 1) % n))
    conn.commit()
    return load_game(conn, gid)


USERNAME_RE = re.compile(r"[a-z0-9_.]{3,20}")


def clean_username(v):
    v = str(v or "").strip().lstrip("@").lower()
    if not USERNAME_RE.fullmatch(v):
        raise ApiError("Usernames are 3 to 20 characters: letters, numbers, _ or .")
    return v


def make_username(conn, name):
    """A free username from a name: "Yash K" -> yashk, then yashk2, yashk3 …"""
    base = re.sub(r"[^a-z0-9]", "", name.lower())[:16] or "player"
    base = base.ljust(3, "0")
    cand, n = base, 2
    while conn.execute("SELECT 1 FROM profiles WHERE username=?", (cand,)).fetchone():
        cand, n = f"{base}{n}", n + 1
    return cand


def check_username_free(conn, username, pid=None):
    if conn.execute("SELECT 1 FROM profiles WHERE username=? AND id IS NOT ?", (username, pid)).fetchone():
        raise ApiError(f"@{username} is taken. Try another username.")


def new_profile(conn, name, emoji, username=None, nickname=None, note=None):
    name = str(name or "").strip()
    if not name:
        raise ApiError("Enter a name")
    username = clean_username(username) if username else make_username(conn, name)
    check_username_free(conn, username)
    return conn.execute("INSERT INTO profiles(username, name, emoji, nickname, note) VALUES (?,?,?,?,?)",
                        (username, name, emoji, clean_text(nickname, 30), clean_text(note, 200))).lastrowid


def clean_text(v, n):
    v = str(v or "").strip()
    return v[:n] or None


def link_by_name(conn, where="profile_id IS NULL", args=()):
    """Link players with no saved player to the one with that name, making a new one if nobody has it.
    Newest games first, so a new profile takes the emoji from the latest game."""
    for pid, name, emoji in conn.execute(f"SELECT id, name, emoji FROM players WHERE {where} ORDER BY id DESC", args).fetchall():
        same = conn.execute("SELECT id FROM profiles WHERE name=?", (name.strip(),)).fetchall()
        if len(same) > 1:
            raise ApiError(f"There are {len(same)} players called {name.strip()}. Tap the right one under Saved players.")
        prof = same[0][0] if same else new_profile(conn, name, emoji)
        conn.execute("UPDATE players SET profile_id=? WHERE id=?", (prof, pid))


def migrate_profiles(conn):
    """Older databases: names were unique and there were no usernames. Rebuild the table with a
    username for everyone (made from their name), keeping every id so games stay linked."""
    if "username" in [c[1] for c in conn.execute("PRAGMA table_info(profiles)")]:
        return
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")   # dropping the old table mustn't unlink any players
    old = conn.execute("SELECT * FROM profiles ORDER BY id").fetchall()
    conn.execute(PROFILES_SQL.replace("IF NOT EXISTS profiles", "profiles_new"))
    for p in old:
        base = re.sub(r"[^a-z0-9]", "", p["name"].lower())[:16] or "player"
        base, n, cand = base.ljust(3, "0"), 2, None
        cand = base
        while conn.execute("SELECT 1 FROM profiles_new WHERE username=?", (cand,)).fetchone():
            cand, n = f"{base}{n}", n + 1
        conn.execute("INSERT INTO profiles_new(id, username, name, emoji, created_at) VALUES (?,?,?,?,?)",
                     (p["id"], cand, p["name"], p["emoji"], p["created_at"]))
    conn.execute("DROP TABLE profiles")
    conn.execute("ALTER TABLE profiles_new RENAME TO profiles")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def create_profile(conn, body):
    pid = new_profile(conn, body.get("name"), clean_emoji(body.get("emoji")) or "🙂", body.get("username"),
                      body.get("nickname"), body.get("note"))
    conn.commit()
    return next(s for s in profile_stats(conn) if s["id"] == pid)


def delete_profile(conn, pid):
    if conn.execute("SELECT 1 FROM players WHERE profile_id=?", (pid,)).fetchone():
        raise ApiError("Only players with no games can be deleted")
    if not conn.execute("DELETE FROM profiles WHERE id=?", (pid,)).rowcount:
        raise ApiError("Player not found", 404)
    conn.commit()
    return {"ok": True}


def link_profiles(conn, gid, raw):
    """New game: seats picked from saved players carry their profile_id; anyone typed in is matched by name."""
    used = set()
    for seat, p in enumerate(raw):
        prof = p.get("profile_id")
        if prof is None:
            continue
        row = conn.execute("SELECT id, name FROM profiles WHERE id=?", (int(prof),)).fetchone()
        if not row:
            continue
        if row["id"] in used:
            raise ApiError(f"{row['name']} is in this game twice")
        used.add(row["id"])
        conn.execute("UPDATE players SET profile_id=? WHERE game_id=? AND seat=?", (row["id"], gid, seat))
    link_by_name(conn, "game_id=? AND profile_id IS NULL", (gid,))
    sync_emojis(conn, "game_id=?", (gid,))   # saved players keep their own emoji
    dup = conn.execute("""SELECT pr.name FROM players p JOIN profiles pr ON pr.id=p.profile_id
                          WHERE p.game_id=? GROUP BY p.profile_id HAVING COUNT(*)>1""", (gid,)).fetchone()
    if dup:
        raise ApiError(f"{dup[0]} is in this game twice")


def relink_player(conn, gid, pid, body):
    """This player in this game is someone else: move them to another saved player, or a new one.
    Their name in that game becomes the saved player's name."""
    pl = conn.execute("SELECT * FROM players WHERE id=? AND game_id=?", (pid, gid)).fetchone()
    if not pl:
        raise ApiError("Player not found", 404)
    if body.get("profile_id") is not None:
        prof = conn.execute("SELECT * FROM profiles WHERE id=?", (int(body["profile_id"]),)).fetchone()
        if not prof:
            raise ApiError("Player not found", 404)
    else:
        new_id = new_profile(conn, body.get("new_name"), pl["emoji"], body.get("new_username"))
        prof = conn.execute("SELECT * FROM profiles WHERE id=?", (new_id,)).fetchone()
    clash = conn.execute("SELECT 1 FROM players WHERE game_id=? AND id<>? AND (profile_id=? OR lower(trim(name))=lower(?))",
                         (gid, pid, prof["id"], prof["name"])).fetchone()
    if clash:
        raise ApiError(f"{prof['name']} is already in this game")
    old = pl["profile_id"]
    conn.execute("UPDATE players SET profile_id=?, name=? WHERE id=?", (prof["id"], prof["name"], pid))
    sync_emojis(conn, "id=?", (pid,))
    # Drop the old saved player if that was their only game
    if old and not conn.execute("SELECT 1 FROM players WHERE profile_id=?", (old,)).fetchone():
        conn.execute("DELETE FROM profiles WHERE id=?", (old,))
    conn.commit()
    return {"profile_id": prof["id"], "name": prof["name"]}


def place_of(totals, pid, low_wins=False):
    """1 + how many players finished strictly ahead."""
    mine = totals[pid]
    return 1 + sum((t < mine) if low_wins else (t > mine) for t in totals.values())


def best_run(flags):
    best = run = 0
    for f in flags:
        run = run + 1 if f else 0
        best = max(best, run)
    return best


def profile_stats(conn):
    """Every profile with their record across all saved games, worked out from the score sheets."""
    stats = {}
    for p in conn.execute("SELECT * FROM profiles ORDER BY name"):
        stats[p["id"]] = {
            "id": p["id"], "name": p["name"], "username": p["username"], "nickname": p["nickname"], "note": p["note"],
            "joined": p["created_at"], "emoji": p["emoji"], "favorite": bool(p["favorite"]), "games": 0, "wins": 0, "finished": 0, "last_played": None,
            "judgement": {"games": 0, "wins": 0, "rounds": 0, "hits": 0, "points": 0, "best_streak": 0, "best_game": None, "best_round": None},
            "kaadi_tiri": {"games": 0, "wins": 0, "hands": 0, "bids": 0, "bids_won": 0, "partner": 0, "points": 0, "best_bid": None},
            "cambo": {"games": 0, "wins": 0, "rounds": 0, "calls": 0, "calls_won": 0, "points": 0},
            "history": []}
    for gid, in conn.execute("SELECT id FROM games ORDER BY id DESC").fetchall():
        G = load_game(conn, gid)
        g, players, rounds, kind = G["game"], G["players"], G["rounds"], G["game"]["kind"]
        ids = [p["id"] for p in players]
        low_wins = kind == "cambo"
        if kind == "judgement":
            done = [r for r in rounds if all((r["entries"].get(str(i)) or {}).get("tricks") is not None for i in ids)]
            totals = {i: sum(r["entries"][str(i)]["score"] or 0 for r in done) for i in ids}
            finished = (bool(rounds) and len(done) == len(rounds)) or bool(g["ended"] and done)
            played = len(done)
        elif kind == "kaadi_tiri":
            totals = {i: sum(r["scores"][str(i)] for r in rounds) for i in ids}
            finished = (bool(g["hands"]) and len(rounds) >= g["hands"]) or bool(g["ended"] and rounds)
            played = len(rounds)
        else:
            totals = {i: sum(r["points"][str(i)] for r in rounds) for i in ids}
            finished = bool(rounds) and (max(totals.values()) >= g["target"] or bool(g["ended"]))
            played = len(rounds)
        for p in players:
            s = stats.get(p["profile_id"])
            if not s:
                continue
            pid, k = p["id"], s[kind]
            here = {"id": gid, "name": g["name"], "date": g["created_at"]}   # where a best happened
            place = place_of(totals, pid, low_wins) if played else None
            won = finished and place == 1
            s["games"] += 1; k["games"] += 1
            s["finished"] += finished; s["wins"] += won
            s["last_played"] = max(filter(None, [s["last_played"], g["created_at"]]))
            k["finished"] = k.get("finished", 0) + finished
            k["last_played"] = max(filter(None, [k.get("last_played"), g["created_at"]]))
            if kind == "judgement":
                mine = [r["entries"][str(pid)] for r in done]
                hits = [e["bid"] == e["tricks"] for e in mine]
                k["wins"] += won; k["rounds"] += len(mine); k["hits"] += sum(hits); k["points"] += totals[pid]
                # Games are read newest first, so on a tie the most recent game is kept
                if best_run(hits) > k["best_streak"]:
                    k["best_streak"], k["best_streak_in"] = best_run(hits), here
                if finished and (k["best_game"] is None or totals[pid] > k["best_game"]):
                    k["best_game"], k["best_game_in"] = totals[pid], here
                for e in mine:
                    if k["best_round"] is None or e["score"] > k["best_round"]:
                        k["best_round"], k["best_round_in"] = e["score"], here
            elif kind == "kaadi_tiri":
                k["wins"] += won; k["hands"] += len(rounds); k["points"] += totals[pid]
                for r in rounds:
                    if r["bidder_id"] == pid:
                        k["bids"] += 1; k["bids_won"] += r["won"]
                        if r["won"] and (k["best_bid"] is None or r["bid"] > k["best_bid"]):
                            k["best_bid"], k["best_bid_in"] = r["bid"], here
                    k["partner"] += pid in r["partners"]
            else:
                k["wins"] += won; k["rounds"] += len(rounds); k["points"] += totals[pid]
                for r in rounds:
                    if r["caller_id"] == pid:
                        k["calls"] += 1; k["calls_won"] += r["caller_ok"]
            s["history"].append({"game_id": gid, "name": g["name"], "kind": kind, "date": g["created_at"],
                                 "total": totals[pid], "place": place, "of": len(players), "played": played,
                                 "finished": finished, "won": won, "emoji": p["emoji"],
                                 "player_id": pid, "as_name": p["name"]})
    return sorted(stats.values(), key=lambda s: (-s["games"], s["name"].lower()))


def update_profile(conn, pid, body):
    p = conn.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()
    if not p:
        raise ApiError("Player not found", 404)
    if "emoji" in body:
        emoji = clean_emoji(body.get("emoji"))
        if not emoji:
            raise ApiError("Pick an emoji")
        conn.execute("UPDATE profiles SET emoji=? WHERE id=?", (emoji, pid))
        sync_emojis(conn, "profile_id=?", (pid,))
    if "username" in body:
        username = clean_username(body.get("username"))
        check_username_free(conn, username, pid)
        conn.execute("UPDATE profiles SET username=? WHERE id=?", (username, pid))
    if "favorite" in body:
        conn.execute("UPDATE profiles SET favorite=? WHERE id=?", (int(bool(body.get("favorite"))), pid))
    for field, n in (("nickname", 30), ("note", 200)):
        if field in body:
            conn.execute(f"UPDATE profiles SET {field}=? WHERE id=?", (clean_text(body.get(field), n), pid))
    if "name" in body:
        name = str(body.get("name") or "").strip()
        if not name:
            raise ApiError("Enter a name")
        # Rename them in their saved games too, so their record follows the new name
        conn.execute("UPDATE players SET name=? WHERE profile_id=?", (name, pid))
        conn.execute("UPDATE profiles SET name=? WHERE id=?", (name, pid))
    conn.commit()
    return next(s for s in profile_stats(conn) if s["id"] == pid)


def judgement_game(conn, gid):
    g = conn.execute("SELECT * FROM games WHERE id=? AND kind='judgement'", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    return g


def rounds_done(conn, gid):
    return conn.execute(
        """SELECT COUNT(*) FROM rounds r WHERE r.game_id=? AND NOT EXISTS (
             SELECT 1 FROM players p LEFT JOIN entries e ON e.player_id=p.id AND e.round_id=r.id
             WHERE p.game_id=r.game_id AND e.tricks IS NULL)""", (gid,)).fetchone()[0]


def end_game(conn, gid, ended):
    """Stop a game early (the standings so far are final), or resume it. Works for every kind of game."""
    g = conn.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    played = (kt_played(conn, gid) if g["kind"] == "kaadi_tiri"
              else conn.execute("SELECT COUNT(*) FROM cb_rounds WHERE game_id=?", (gid,)).fetchone()[0] if g["kind"] == "cambo"
              else rounds_done(conn, gid))
    if ended and not played:
        raise ApiError("Play at least one round before stopping the game")
    conn.execute("UPDATE games SET ended=? WHERE id=?", (int(bool(ended)), gid))
    conn.commit()
    return load_game(conn, gid)


def add_set(conn, gid):
    """Append another full set of rounds (1 -> n -> 1). Trump and dealer carry on from the last round."""
    g = judgement_game(conn, gid)
    n = conn.execute("SELECT COUNT(*) FROM players WHERE game_id=?", (gid,)).fetchone()[0]
    last = conn.execute("SELECT * FROM rounds WHERE game_id=? ORDER BY round_no DESC LIMIT 1", (gid,)).fetchone()
    trump = TRUMPS.index(last["trump"])
    for i, cards in enumerate(schedule(g["max_cards"], g["repeat_peak"]), 1):
        dealer = (last["dealer_seat"] + i) % n
        conn.execute(
            "INSERT INTO rounds(game_id, round_no, cards, trump, dealer_seat, first_seat) VALUES (?,?,?,?,?,?)",
            (gid, last["round_no"] + i, cards, TRUMPS[(trump + i) % 4], dealer, (dealer + 1) % n))
    conn.execute("UPDATE games SET ended=0 WHERE id=?", (gid,))   # adding rounds picks an ended game back up
    conn.commit()
    return load_game(conn, gid)


def remove_set(conn, gid):
    """Undo add_set: drop the last set, only while nothing has been entered in it."""
    g = judgement_game(conn, gid)
    size = len(schedule(g["max_cards"], g["repeat_peak"]))
    total = conn.execute("SELECT COUNT(*) FROM rounds WHERE game_id=?", (gid,)).fetchone()[0]
    if total <= size:
        raise ApiError("There are no extra rounds to remove")
    used = conn.execute(
        """SELECT COUNT(*) FROM entries e JOIN rounds r ON r.id = e.round_id
           WHERE r.game_id=? AND r.round_no>? AND (e.bid IS NOT NULL OR e.tricks IS NOT NULL)""",
        (gid, total - size)).fetchone()[0]
    if used:
        raise ApiError("Those rounds already have scores, so they can't be removed")
    conn.execute("DELETE FROM rounds WHERE game_id=? AND round_no>?", (gid, total - size))
    conn.commit()
    return load_game(conn, gid)


def save_round(conn, gid, round_no, body):
    g = conn.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
    if not g:
        raise ApiError("Game not found", 404)
    r = conn.execute("SELECT * FROM rounds WHERE game_id=? AND round_no=?", (gid, round_no)).fetchone()
    if not r:
        raise ApiError("Round not found", 404)
    players = {p["id"]: p for p in conn.execute("SELECT * FROM players WHERE game_id=?", (gid,))}
    cards = r["cards"]
    if g["ended"]:
        played = conn.execute("SELECT COUNT(*) FROM entries WHERE round_id=? AND tricks IS NOT NULL", (r["id"],)).fetchone()[0]
        if played < len(players):
            raise ApiError("This game has ended. Resume it to keep playing.")

    def clean(v):
        if v is None or v == "":
            return None
        v = int(v)
        if not 0 <= v <= cards:
            raise ApiError(f"Values must be between 0 and {cards}")
        return v

    rows = {}
    for e in body.get("entries", []):
        pid = int(e["player_id"])
        if pid not in players:
            raise ApiError("Unknown player")
        rows[pid] = (clean(e.get("bid")), clean(e.get("tricks")))

    bids = [rows.get(pid, (None, None))[0] for pid in players]
    tricks = [rows.get(pid, (None, None))[1] for pid in players]
    if all(b is not None for b in bids) and sum(bids) == cards:
        raise ApiError(f"Total hands asked can't equal {cards}: the dealer must change their call")
    if any(t is not None for t in tricks):
        if any(t is None for t in tricks):
            raise ApiError("Enter hands won for every player")
        if any(b is None for b in bids):
            raise ApiError("Enter hands asked for every player first")
        if sum(tricks) != cards:
            raise ApiError(f"Hands won add up to {sum(tricks)}, but {cards} were played")

    for pid, (bid, tr) in rows.items():
        conn.execute(
            """INSERT INTO entries(round_id, player_id, bid, tricks, score) VALUES (?,?,?,?,?)
               ON CONFLICT(round_id, player_id) DO UPDATE SET bid=excluded.bid, tricks=excluded.tricks, score=excluded.score""",
            (r["id"], pid, bid, tr, score_for(bid, tr, g["miss_rule"])))
    conn.commit()
    return load_game(conn, gid)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def dispatch(self, method):
        path = self.path.split("?")[0]
        m = re.fullmatch(r"/fonts/([A-Za-z0-9_-]+\.(woff2|css))", path)
        if method == "GET" and m and (ROOT / "fonts" / m[1]).is_file():
            body = (ROOT / "fonts" / m[1]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "font/woff2" if m[2] == "woff2" else "text/css")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if method == "GET" and path in STATIC:
            fname, ctype = STATIC[path]
            body = (ROOT / fname).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            with db() as conn:
                if path == "/api/games" and method == "GET":
                    return self.send_json(list_games(conn))
                if path == "/api/games" and method == "POST":
                    return self.send_json(create_game(conn, self.read_body()), 201)
                m = re.fullmatch(r"/api/games/(\d+)", path)
                if m and method == "GET":
                    return self.send_json(load_game(conn, int(m[1])))
                if m and method == "DELETE":
                    conn.execute("DELETE FROM games WHERE id=?", (int(m[1]),))
                    conn.commit()
                    return self.send_json({"ok": True})
                m = re.fullmatch(r"/api/games/(\d+)/players/(\d+)", path)
                if m and method == "PUT":
                    return self.send_json(set_emoji(conn, int(m[1]), int(m[2]), self.read_body()))
                m = re.fullmatch(r"/api/games/(\d+)/kt-rounds", path)
                if m and method == "POST":
                    return self.send_json(save_kt_round(conn, int(m[1]), self.read_body()), 201)
                m = re.fullmatch(r"/api/games/(\d+)/kt-rounds/(\d+)", path)
                if m and method == "PUT":
                    return self.send_json(save_kt_round(conn, int(m[1]), self.read_body(), int(m[2])))
                if m and method == "DELETE":
                    conn.execute("DELETE FROM kt_rounds WHERE id=? AND game_id=?", (int(m[2]), int(m[1])))
                    conn.commit()
                    return self.send_json(load_game(conn, int(m[1])))
                m = re.fullmatch(r"/api/games/(\d+)/cb-rounds", path)
                if m and method == "POST":
                    return self.send_json(save_cb_round(conn, int(m[1]), self.read_body()), 201)
                m = re.fullmatch(r"/api/games/(\d+)/cb-rounds/(\d+)", path)
                if m and method == "PUT":
                    return self.send_json(save_cb_round(conn, int(m[1]), self.read_body(), int(m[2])))
                if m and method == "DELETE":
                    conn.execute("DELETE FROM cb_rounds WHERE id=? AND game_id=?", (int(m[2]), int(m[1])))
                    conn.commit()
                    return self.send_json(load_game(conn, int(m[1])))
                if path == "/api/profiles" and method == "GET":
                    return self.send_json(profile_stats(conn))
                if path == "/api/profiles" and method == "POST":
                    return self.send_json(create_profile(conn, self.read_body()), 201)
                m = re.fullmatch(r"/api/profiles/(\d+)", path)
                if m and method == "PUT":
                    return self.send_json(update_profile(conn, int(m[1]), self.read_body()))
                if m and method == "DELETE":
                    return self.send_json(delete_profile(conn, int(m[1])))
                m = re.fullmatch(r"/api/games/(\d+)/players/(\d+)/profile", path)
                if m and method == "PUT":
                    return self.send_json(relink_player(conn, int(m[1]), int(m[2]), self.read_body()))
                m = re.fullmatch(r"/api/games/(\d+)/hands", path)
                if m and method == "PUT":
                    return self.send_json(set_kt_hands(conn, int(m[1]), self.read_body()))
                m = re.fullmatch(r"/api/games/(\d+)/end", path)
                if m and method in ("POST", "DELETE"):
                    return self.send_json(end_game(conn, int(m[1]), method == "POST"))
                m = re.fullmatch(r"/api/games/(\d+)/sets", path)
                if m and method == "POST":
                    return self.send_json(add_set(conn, int(m[1])), 201)
                if m and method == "DELETE":
                    return self.send_json(remove_set(conn, int(m[1])))
                m = re.fullmatch(r"/api/games/(\d+)/rounds/(\d+)", path)
                if m and method == "PUT":
                    return self.send_json(save_round(conn, int(m[1]), int(m[2]), self.read_body()))
            self.send_json({"error": "Not found"}, 404)
        except ApiError as e:
            self.send_json({"error": str(e)}, e.status)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            self.send_json({"error": "Invalid input"}, 400)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript(SCHEMA)
        # Older databases: add the game type column
        if "ended" not in [c[1] for c in conn.execute("PRAGMA table_info(games)")]:
            conn.execute("ALTER TABLE games ADD COLUMN ended INTEGER NOT NULL DEFAULT 0")
        if "kind" not in [c[1] for c in conn.execute("PRAGMA table_info(games)")]:
            conn.execute("ALTER TABLE games ADD COLUMN kind TEXT NOT NULL DEFAULT 'judgement'")
        # Older databases: add the called-cards column for Kaadi Tiri hands
        if "called" not in [c[1] for c in conn.execute("PRAGMA table_info(kt_rounds)")]:
            conn.execute("ALTER TABLE kt_rounds ADD COLUMN called TEXT NOT NULL DEFAULT '[]'")
        # Older databases: add the emoji column and give existing players one
        if "emoji" not in [c[1] for c in conn.execute("PRAGMA table_info(players)")]:
            conn.execute("ALTER TABLE players ADD COLUMN emoji TEXT")
        for pid, seat in conn.execute("SELECT id, seat FROM players WHERE emoji IS NULL").fetchall():
            conn.execute("UPDATE players SET emoji=? WHERE id=?", (DEFAULT_EMOJIS[seat % len(DEFAULT_EMOJIS)], pid))
        # Everyone who has played gets a profile, with the emoji from their latest game
        migrate_profiles(conn)
        if "favorite" not in [c[1] for c in conn.execute("PRAGMA table_info(profiles)")]:
            conn.execute("ALTER TABLE profiles ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
        if "profile_id" not in [c[1] for c in conn.execute("PRAGMA table_info(players)")]:
            conn.execute("ALTER TABLE players ADD COLUMN profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL")
        link_by_name(conn)
        sync_emojis(conn)   # every game shows each player's own emoji
        conn.commit()


def start_in_background(host="127.0.0.1", port=0):
    """Start the server on a thread; port 0 picks a free port. Returns the URL."""
    init_db()
    httpd = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://{host}:{httpd.server_address[1]}/"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    init_db()
    print(f"Judgement scorekeeper running at http://{args.host}:{args.port}  (data: {DB_PATH})", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
