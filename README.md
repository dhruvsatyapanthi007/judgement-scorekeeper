# ♠ Judgement, Kaadi Tiri & Cambo Scorekeeper

A scorekeeper's dashboard for card games we play at home:
**Judgement** (also called Kachuful / Oh Hell), **Kaadi Tiri** (Kali Teeri, "black three") and **Cambo** (Cambio).
The games are played with real cards at the table; this app is the score sheet. Pick the game when you start a new one.

> **Also try [Mindi Coat](https://dhruvsatyapanthi007.github.io/mindicoat/)** ([code](https://github.com/dhruvsatyapanthi007/mindicoat)): play Mindi Coat online with friends on your phones, or against computer players. It installs as an app from the browser.

## Judgement

- **Round setup** — cards go 1 → n → n → 1 (the peak round twice, optional). Trump rotates ♠ ♦ ♣ ♥, no no-trump round.
- **Stop / Resume** — every saved game has a round ■ button to stop it (the standings so far are final) and a ▶ button to pick it back up. Works for Judgement, Kaadi Tiri and Cambo; Judgement also has **■ End game** inside the game.
- **More rounds** — add another full 1 → n → 1 set to the same game, during it or after it ends. Scores, trump and dealer order carry on; an added set can be removed until something is entered in it.
- **Who goes first** — each round shows the dealer, the first player to call (left of the dealer), and the calling order.
- **Hands asked** — every call starts at 0, so you only raise the players who asked for hands. The dealer is warned and blocked from the one call that would make the total equal the cards dealt.
- **Hands won** — enter tricks after the round; the total must match the cards dealt. Once the players filled in add up to the cards dealt, everyone left blank is set to 0 (shown in grey).
- **Scoring** — hit your call exactly and you score your call with a 5 appended (0 → 5, 3 → 35, 10 → 105). A miss scores 0 (or, optionally, minus that amount).
- **Score sheet** — every round shows asked / won, the round score, and the running total beside it. Click a round to edit it.
- **Leaderboard and trend chart** — ranked totals with the last round's change, and a line chart of running totals per round.
- **Form and streaks** — each player's last five rounds as ✓ (hit) / ✗ (miss), and a 🔥 count while they're on a hit streak.

## Kaadi Tiri

- **Number of hands** — set when starting (10 by default). The game ends after that many hands and shows the winner; add 5 more hands or change the number from the game header any time (leave it empty for no limit).
- **Each hand** — pick who bid, the points they asked (x), the cards they call, and (optionally) the trump suit. Then the app asks: did the bidder win?
- **Called cards and partners** — call up to ceil(n/2) cards (A ♦, K ♠, …), each marked *1st* or *2nd* copy for two-deck games. When a called card shows up, tap who had it: that player becomes a partner (the bidder holding their own card doesn't count).
- **Scoring** — bidder wins (*Jitya*): bidder **+2x**, each partner **+x**. Bidder loses (*Harya*): bidder **−x**, partners 0. Everyone else always gets 0.
- **Hands table** — every hand with bidder, bid, called cards and who held them, trump, result, each player's points and running total. Click a hand to edit or delete it.

## Cambo

- **Each round** — enter every player's card total (A 1, 2–10 as marked, J 11, Q 12, black K 20, red K 0) and who called Cambo, or *No one* if the deck ran out. The scores preview as you type.
- **Scoring** — if the caller has the lowest total (a tie counts), they score **0** and everyone else scores their card total. If the caller isn't lowest, they score their total **+10** and everyone else scores **0**. If nobody called (the deck ran out), everyone scores their total.
- **Winning** — set the target when you start (default 100). When someone reaches it, the game ends and the **lowest** score wins.
- **Rounds table** — every round with who called, each player's points and running total. Click a round to edit or delete it.

## All games

- **Copy a game** — the ⧉ button on a saved game (or "Copy game" inside one) fills the new-game form with the same game type, players, seat order, emojis and settings. Change anything, then start.
- **Chart emojis** — pick an emoji for each player from ~190 (search by name, e.g. "chai" or "patang"), paste any emoji, or type initials. It marks their line on the score trend chart, and the leader gets a 👑. Change them mid-game from the buttons under the chart.
- **Focus the chart** — click a name above the chart to show only that player, click again to show everyone; Ctrl-click (⌘-click) hides a player, and clicking a crossed-out name brings them back.
- **Gujarati touch** — suit names Kali ♠, Charkat ♦, Fallai ♣, Laal ♥; Raja / Rani / Gulam on the leaderboard; Gujarati labels and Gujarati-English cheers; a marigold toran and petal shower for the winner.
- **Back where you were** — the back button at the top returns to the page you came from (e.g. "← Dhruv" after opening a game from Dhruv's best streak), scrolled to the same spot.
- **Saved in SQLite** — games persist in `~/Library/Application Support/Judgement/judgement.db`; quit any time and resume.

## Players

- **Profiles** — everyone who has played is saved on the Players page. Each has a name, a unique **@username**, an emoji, and optionally a nickname and a note (e.g. "cousin from Surat"). Add someone with **+ New player**, or edit them from their page (a player with no games can be deleted).
- **Player search** — click a name box to list every saved player (favorites first); type to search by name or @username, then pick with a click or ↑ ↓ Enter. Star ☆ players in that list or on their page to keep them as quick picks under **★ Favorites**.
- **Same name, same game** — two people with the same name can play together if each is picked from the player list. Their @username then shows next to their name in that game (leaderboard, score sheet, chart); otherwise it only appears when you hover a name.
- **One emoji per player** — a player's emoji comes from their profile and is the same in every game, old and new (and when copying a game). Change it on their page, in a game, or when setting up a game, and it changes everywhere.
- **Same name, different person** — two players can share a name; the username tells them apart. On a player's page, click **Not this <name>?** beside a game to move it to the right person or to a new player.
- **Records** — open a player to see their record in each game: games, wins, Judgement calls made and best streak, Kaadi Tiri bids won and times a partner, Cambo calls, and every game they played with their finishing place. Best streak, best game, best round and biggest bid won link to the game they came from.
- **Filter by game** — All games / Judgement / Kaadi Tiri / Cambo, on the Players page and on each player's page.
- **Cards or list** — view players as cards or as a table. Pick which stats to show under **Fields**, and sort by any of them (click a column heading in the list to sort, click again to flip). Your choices are remembered.
- **Quick setup** — when starting a game, tap saved players to fill the seats (with their emoji, and their @username shown when names repeat). A typed-in name is matched to the saved player with that name; if several share it, you're asked to tap the right one.

## Run it

**Desktop app (macOS)**

```bash
./build.sh                 # creates dist/Judgement.app (installs pywebview + PyInstaller into .venv)
open dist/Judgement.app
```

**In a browser** (needs only Python 3, no packages)

```bash
python3 server.py                  # http://127.0.0.1:8765
python3 server.py --host 0.0.0.0   # reachable from a phone/tablet on the same Wi-Fi
```

Both use the same database, so games show up in either.

## Files

| File | What it is |
| --- | --- |
| `server.py` | Small HTTP server + SQLite storage and the scoring / rule checks |
| `index.html` | The dashboard (vanilla JS) |
| `app.py` | Opens the dashboard in a native window via pywebview |
| `chart.umd.min.js` | Chart.js 4.4.1, bundled so the app works offline (MIT license) |
| `fonts/` | Rozha One, Mukta and Mukta Vaani (Gujarati), bundled for offline use (SIL Open Font License) |
| `build.sh`, `icon.icns` | Builds the macOS `.app` |
