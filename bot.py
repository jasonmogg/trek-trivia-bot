"""Daily Star Trek trivia for a Signal group. Talks to signal-cli-rest-api."""
import asyncio
import json
import logging
import os
import random
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp

log = logging.getLogger("trek")
LETTERS = "ABCD"
POINTS = {1: 1, 2: 2, 3: 3}
LEVELS = {1: "Cadet", 2: "Lieutenant", 3: "Captain"}
FIRST_BONUS = 1
EPISODE_SHARE = 0.25  # how many questions are about episodes; the rest are lore
EPISODE_TOPICS = {"episode", "guest star", "character", "director"}
SKIP_TOPICS = {"order", "odd one out", "season"}  # never asked; move one up to bring it back
CLOCK_SLACK = 60  # seconds a player's phone clock may run behind ours
MIN_OPEN = timedelta(hours=3)  # a bonus question later than this before results stays open until tomorrow
ANSWER = re.compile(r"^\s*!?(?:answer\s+)?([a-d])\s*[).!]?\s*$", re.I)

HELP = (
    "🖖 Star Trek trivia\n"
    "• Reply A, B, C or D to answer. Your first answer is final.\n"
    "• To keep it secret, message me your letter privately.\n"
    "• Cadet = 1 point, Lieutenant = 2, Captain = 3. "
    "First correct answer gets +1.\n"
    "• Once everyone has answered, I post the results and a new question.\n\n"
    "!scores – all-time leaderboard\n"
    "!month – this month's leaderboard\n"
    "!question – repeat the current question\n"
    "!help – this message"
)


def parse_time(value):
    hour, minute = value.strip().split(":")
    return time(int(hour), int(minute))


def key(question, options):
    """Identifies a question. Some share their wording and differ only in the options."""
    return question, frozenset(options)


class Game:
    """Rules and scores. Knows nothing about Signal."""

    def __init__(self, db_path, questions, tz, question_time, reveal_time):
        self.tz, self.question_time, self.reveal_time = tz, question_time, reveal_time
        self.questions = {key(q["q"], [q["answer"], *q["wrong"]]): q for q in questions}
        self.db = sqlite3.connect(db_path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS rounds (
                id INTEGER PRIMARY KEY, day TEXT, question TEXT, options TEXT,
                correct TEXT, level INTEGER, note TEXT,
                asked_at REAL, closes_at REAL, closed INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS players (id TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE IF NOT EXISTS answers (
                round_id INTEGER, player TEXT, letter TEXT, at REAL,
                points INTEGER DEFAULT 0, PRIMARY KEY (round_id, player));
            CREATE TABLE IF NOT EXISTS aliases (alias TEXT PRIMARY KEY, player TEXT);
            """
        )
        if "early" not in [c["name"] for c in self.db.execute("PRAGMA table_info(rounds)")]:
            self.db.execute("ALTER TABLE rounds ADD COLUMN early INTEGER DEFAULT 0")

    def last_round(self):
        return self.db.execute("SELECT * FROM rounds ORDER BY id DESC LIMIT 1").fetchone()

    def open_round(self):
        return self.db.execute(
            "SELECT * FROM rounds WHERE closed = 0 ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def question_due(self, now):
        last = self.last_round()
        if last and not last["closed"]:
            return False
        if last and last["early"]:  # everyone answered, so the next one follows straight away
            return True
        if now.time() < self.question_time:
            return False
        # Started late in the evening, after today's results time: wait for tomorrow.
        if self.reveal_time > self.question_time and now.time() >= self.reveal_time:
            return False
        day = now.date().isoformat()
        return not self.db.execute("SELECT 1 FROM rounds WHERE day = ?", (day,)).fetchone()

    def pick(self):
        """Mostly lore, now and then an episode question. Within each, no repeats until all are used."""
        used = Counter(key(r["question"], json.loads(r["options"]))
                       for r in self.db.execute("SELECT question, options FROM rounds"))
        lore, episodes = [], defaultdict(list)
        for k, q in self.questions.items():
            topic = q.get("topic", "lore")
            if topic in EPISODE_TOPICS:
                episodes[topic].append((used[k], q))
            elif topic not in SKIP_TOPICS:
                lore.append((used[k], q))
        if episodes and (not lore or random.random() < EPISODE_SHARE):
            pool = random.choice(list(episodes.values()))
        else:
            pool = lore
        fewest = min(n for n, _ in pool)
        question = random.choice([q for n, q in pool if n == fewest])
        options = [question["answer"], *question["wrong"]]
        random.shuffle(options)
        return {
            "question": question["q"],
            "options": json.dumps(options),
            "correct": LETTERS[options.index(question["answer"])],
            "level": question["level"],
            "note": question.get("note", ""),
        }

    def start(self, picked, now, extra=False):
        """`extra` questions come outside the daily schedule."""
        closes = datetime.combine(now.date(), self.reveal_time, self.tz)
        last = self.last_round()
        extra = extra or last and last["early"]
        if closes <= now or extra and closes - now < MIN_OPEN:
            closes = datetime.combine(
                now.date() + timedelta(days=1), self.reveal_time, self.tz
            )
        self.db.execute(
            "INSERT INTO rounds (day, question, options, correct, level, note, asked_at, closes_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (now.date().isoformat(), picked["question"], picked["options"], picked["correct"],
             picked["level"], picked["note"], now.timestamp(), closes.timestamp()),
        )

    def answer(self, player, name, letter, at, aliases=()):
        """Returns 'recorded', 'already', or None when there is nothing to answer."""
        rnd = self.open_round()
        if not rnd or not rnd["asked_at"] - CLOCK_SLACK <= at < rnd["closes_at"]:
            return None
        previous = self.db.execute(
            "SELECT closes_at, early, (SELECT MAX(at) FROM answers WHERE round_id = rounds.id)"
            " AS last_answer FROM rounds WHERE id < ? ORDER BY id DESC LIMIT 1", (rnd["id"],)
        ).fetchone()
        if previous and at < (previous["last_answer"] + 1 if previous["early"]
                              else previous["closes_at"]):
            return None  # a late or repeated answer to the previous question
        for alias in aliases:
            self.db.execute("INSERT OR REPLACE INTO aliases VALUES (?, ?)", (alias, player))
        self.db.execute(
            "INSERT INTO players VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name",
            (player, name),
        )
        added = self.db.execute(
            "INSERT OR IGNORE INTO answers (round_id, player, letter, at) VALUES (?,?,?,?)",
            (rnd["id"], player, letter.upper(), at),
        ).rowcount
        return "recorded" if added else "already"

    def everyone_answered(self, rnd, members, own_number):
        """`members` are phone numbers, or Signal ids for people who hide their number."""
        answered = {r["alias"] for r in self.db.execute(
            "SELECT alias FROM aliases JOIN answers ON answers.player = aliases.player"
            " WHERE round_id = ?", (rnd["id"],))}
        # The bot itself doesn't count, unless its account belongs to someone who plays.
        owner_plays = self.db.execute(
            "SELECT 1 FROM aliases WHERE alias = ?", (own_number,)).fetchone()
        waiting_for = {m for m in members if m != own_number or owner_plays}
        return bool(waiting_for) and waiting_for <= answered

    def results(self, rnd):
        """Who scored what in a round: list of (player id, name, points), fastest first."""
        rows = self.db.execute(
            "SELECT player, name FROM answers JOIN players ON players.id = player"
            " WHERE round_id = ? AND letter = ? ORDER BY at", (rnd["id"], rnd["correct"]),
        ).fetchall()
        base = POINTS[rnd["level"]]
        return [(r["player"], r["name"], base + (FIRST_BONUS if i == 0 else 0))
                for i, r in enumerate(rows)]

    def close(self, rnd, results, now):
        self.db.execute("BEGIN")
        for player, _, points in results:
            self.db.execute("UPDATE answers SET points = ? WHERE round_id = ? AND player = ?",
                            (points, rnd["id"], player))
        self.db.execute(
            "UPDATE rounds SET closed = 1, early = ?, closes_at = MIN(closes_at, ?) WHERE id = ?",
            (now.timestamp() < rnd["closes_at"], now.timestamp(), rnd["id"]))
        self.db.execute("COMMIT")

    def leaderboard(self, month=None, extra=()):
        """`extra` adds results that are about to be saved."""
        totals = {
            r["player"]: [r["name"], r["points"]]
            for r in self.db.execute(
                "SELECT player, name, SUM(points) AS points FROM answers"
                " JOIN players ON players.id = player JOIN rounds ON rounds.id = round_id"
                " WHERE (closed = 1 OR ?) AND day LIKE ? GROUP BY player",
                (bool(extra), f"{month or ''}%"),
            )
        }
        for player, name, points in extra:
            totals.setdefault(player, [name, 0])[1] += points
        ranked = sorted(totals.values(), key=lambda t: (-t[1], t[0].lower()))
        lines, rank = [], 0
        for i, (name, points) in enumerate(ranked):
            if i == 0 or points != ranked[i - 1][1]:
                rank = i + 1
            badge = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"{rank}.")
            lines.append(f"{badge} {name} – {points}")
        return "\n".join(lines) or "No scores yet."


def question_text(rnd, closes):
    options = "\n".join(f"{l}) {o}" for l, o in zip(LETTERS, json.loads(rnd["options"])))
    points = POINTS[rnd["level"]]
    return (
        f"🖖 Star Trek trivia – {LEVELS[rnd['level']]} level "
        f"({points} point{'s' if points > 1 else ''})\n\n"
        f"{rnd['question']}\n\n{options}\n\n"
        f"Reply with a letter here, or message me privately to keep it secret. "
        f"Results at {closes}, or as soon as everyone has answered."
    )


def results_text(rnd, results, board, early=False):
    answer = json.loads(rnd["options"])[LETTERS.index(rnd["correct"])]
    opening = "🚀 Everyone has answered!" if early else "🚀 Time's up!"
    lines = [f"{opening} {rnd['question']}", "", f"✅ {rnd['correct']}) {answer}"]
    if rnd["note"]:
        lines.append(rnd["note"])
    lines.append("")
    if results:
        lines += [f"{name} +{points}{' ⚡ first!' if i == 0 else ''}"
                  for i, (_, name, points) in enumerate(results)]
    else:
        lines.append("Nobody got it. The Kobayashi Maru claims another crew.")
    return "\n".join(lines) + f"\n\n🏆 Leaderboard\n{board}"


def parse_envelope(envelope, own_number):
    """Turn a Signal envelope into a simple message dict, or None if it isn't for us."""
    sender = envelope.get("sourceUuid") or envelope.get("source")
    number = envelope.get("sourceNumber")
    data = envelope.get("dataMessage")
    if not data:
        # Messages the account owner types on their own phone, when the bot is a linked device.
        data = (envelope.get("syncMessage") or {}).get("sentMessage")
        if not data:
            return None
        to_self = own_number in (data.get("destination"), data.get("destinationNumber"))
        if not data.get("groupInfo") and not to_self:
            return None
    text = data.get("message")
    if not sender or not text:
        return None
    ident = number or sender
    return {
        "player": sender,
        "ids": {sender, number, envelope.get("source")} - {None},
        "name": envelope.get("sourceName") or f"Crew member {ident[-4:]}",
        "address": ident,
        "group": (data.get("groupInfo") or {}).get("groupId"),
        "text": text.strip(),
        "timestamp": data.get("timestamp") or envelope["timestamp"],
        # When Signal's server got it. Phone clocks differ, so they can't decide who was first.
        "received": envelope.get("serverReceivedTimestamp") or envelope["timestamp"],
    }


class Bot:
    def __init__(self, game, api, number, group_name):
        self.game, self.api, self.number, self.group_name = game, api, number, group_name
        self.group = None
        self.http = None
        self.ready = False
        self.starting = False  # post a question on start if none is open
        self.lock = asyncio.Lock()

    async def call(self, method, path, body=None):
        timeout = aiohttp.ClientTimeout(total=60)
        async with self.http.request(method, self.api + path, json=body, timeout=timeout) as r:
            text = await r.text()
            if r.status >= 300:
                raise RuntimeError(f"{method} {path.split('/')[2]}: {r.status} {text[:300]}")
            return json.loads(text) if text else None

    async def send(self, to, text):
        await self.call("POST", "/v2/send",
                        {"number": self.number, "recipients": [to], "message": text})

    async def react(self, msg, emoji):
        await self.call("POST", f"/v1/reactions/{self.number}", {
            "reaction": emoji, "recipient": self.group["id"] if msg["group"] else msg["address"],
            "target_author": msg["address"], "timestamp": msg["timestamp"]})

    async def find_group(self):
        groups = await self.call("GET", f"/v1/groups/{self.number}") or []
        matches = [g for g in groups if self.group_name in (g["name"], g["id"])]
        if len(matches) == 1:
            self.group = matches[0]
            return True
        names = ", ".join(f"{g['name']!r} = {g['id']}" for g in groups) or "none yet"
        problem = "More than one group is" if matches else "No group is"
        log.warning("%s named %r. Groups I can see: %s", problem, self.group_name, names)
        return False

    async def is_member(self, msg):
        if not msg["ids"] & set(self.group["members"]):
            await self.find_group()  # they may have joined recently
        return bool(msg["ids"] & set(self.group["members"]))

    async def handle(self, envelope):
        msg = parse_envelope(envelope, self.number)
        if not msg or not self.group:
            return
        if msg["group"] and msg["group"] != self.group["internal_id"]:
            return
        answer = ANSWER.match(msg["text"])
        command = msg["text"].lower()
        if not answer and command not in ("!scores", "!month", "!question", "!help"):
            return
        if not msg["group"] and not await self.is_member(msg):
            return
        if answer:
            result = self.game.answer(
                msg["player"], msg["name"], answer[1], msg["received"] / 1000, msg["ids"])
            if result:
                await self.react(msg, "🖖" if result == "recorded" else "🔒")
            if result == "recorded" and self.ready:
                await self.tick(datetime.now(self.game.tz))
            return
        if command == "!help":
            reply = HELP
        elif command == "!scores":
            reply = "🏆 All-time leaderboard\n" + self.game.leaderboard()
        elif command == "!month":
            now = datetime.now(self.game.tz)
            reply = f"🏆 {now:%B} leaderboard\n" + self.game.leaderboard(f"{now:%Y-%m}")
        else:
            rnd = self.game.open_round()
            reply = self.render(rnd) if rnd else "No question is open right now."
        await self.send(self.group["id"] if msg["group"] else msg["address"], reply)

    def render(self, rnd):
        closes = datetime.fromtimestamp(rnd["closes_at"], self.game.tz)
        when = closes.strftime("%I:%M %p").lstrip("0")
        if closes.date() > datetime.now(self.game.tz).date():
            when += " tomorrow"
        return question_text(rnd, when)

    async def all_answered(self, rnd):
        def check():
            return self.game.everyone_answered(rnd, self.group["members"], self.number)
        # Look again with a fresh member list, in case someone has just joined.
        return check() and await self.find_group() and check()

    async def tick(self, now):
        """Post results and/or a new question if it is time. Safe to call repeatedly."""
        async with self.lock:
            await self.advance(now)

    async def advance(self, now):
        rnd = self.game.open_round()
        early = bool(rnd) and now.timestamp() < rnd["closes_at"]
        if rnd and (not early or await self.all_answered(rnd)):
            results = self.game.results(rnd)
            board = self.game.leaderboard(extra=results)
            await self.send(self.group["id"], results_text(rnd, results, board, early))
            self.game.close(rnd, results, now)
            log.info("Posted results")
        if self.game.open_round():
            self.starting = False
        if self.starting or self.game.question_due(now):
            self.game.start(self.game.pick(), now, extra=self.starting)
            rnd = self.game.open_round()
            try:
                await self.send(self.group["id"], self.render(rnd))
            except BaseException:
                self.game.db.execute("DELETE FROM rounds WHERE id = ?", (rnd["id"],))
                raise
            self.starting = False
            log.info("Posted question: %s", rnd["question"])

    async def receive_forever(self):
        url = f"{self.api.replace('http', 'ws', 1)}/v1/receive/{self.number}"
        while True:
            try:
                async with self.http.ws_connect(url, heartbeat=30) as ws:
                    log.info("Connected to Signal")
                    async for frame in ws:
                        if frame.type != aiohttp.WSMsgType.TEXT:
                            continue
                        try:
                            await self.handle(json.loads(frame.data).get("envelope") or {})
                        except Exception:
                            log.exception("Could not handle a message")
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                log.warning("Signal connection lost: %s", e)
            await asyncio.sleep(5)

    async def schedule_forever(self):
        checks = 0
        while True:
            try:
                checks += 1
                if self.group and checks % 30 == 0:  # every 10 minutes: who has joined or left?
                    await self.find_group()
                if self.group or await self.find_group():
                    if not self.ready:
                        log.info("Playing in group %r", self.group["name"])
                        # Let answers sent while we were offline arrive before posting results.
                        await asyncio.sleep(15)
                        self.ready = self.starting = True
                    await self.tick(datetime.now(self.game.tz))
            except Exception as e:
                log.warning("Will retry: %s", e)
            await asyncio.sleep(20)

    async def run(self):
        async with aiohttp.ClientSession() as self.http:
            await asyncio.gather(self.receive_forever(), self.schedule_forever())


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    here = Path(__file__).parent
    env = os.environ
    data = Path(env.get("DATA_DIR", here / "data"))
    data.mkdir(parents=True, exist_ok=True)
    game = Game(
        data / "trivia.db",
        json.loads((here / "questions.json").read_text("utf-8")),
        ZoneInfo(env.get("TIMEZONE", "UTC")),
        parse_time(env.get("QUESTION_TIME", "09:00")),
        parse_time(env.get("RESULTS_TIME", "21:00")),
    )
    bot = Bot(game, env.get("SIGNAL_API", "http://localhost:8080").rstrip("/"),
              env["BOT_NUMBER"].strip(), env["GROUP_NAME"].strip())
    asyncio.run(bot.run())


if __name__ == "__main__":
    main()
