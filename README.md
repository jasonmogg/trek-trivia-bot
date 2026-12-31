# Star Trek trivia bot for Signal

Keeps a multiple-choice question open at all times. Every morning and evening it posts the
answer, the leaderboard and the next question.

**On Windows:** double-click `setup.cmd`. It asks for the bot's phone number, installs Docker, registers the number, creates
the Signal group, invites people and starts the bot. Run it again if it stops partway, or to
invite more people. Set your time zone and question times in `settings.env`, which setup
creates, then run `docker compose up -d`. The steps below are the same thing by hand.

## You need

- A computer that stays on (Raspberry Pi 4/5, home server, old laptop, small cloud server)
  with [Docker](https://docs.docker.com/get-docker/) installed.
- Ideally a **second phone number** for the bot that can receive one text or call.

> **Don't register a number you already use with Signal (option A).** It would
> sign your phone out. To use your own account, use option B.

## 1. Start the Signal connection

Copy `settings.example.env` to `settings.env`. Then open a terminal in this folder:

    docker compose up -d signal

## 2. Give the bot a Signal account

### Option A: its own number (recommended)

1. Open <https://signalcaptchas.org/registration/generate.html>, solve the captcha,
   then right-click "Open Signal" and copy the link. Remove `signalcaptcha://` from the start.
2. Ask for the code, using the bot's number and your captcha:

       curl -X POST -H "Content-Type: application/json" -d '{"captcha":"PASTE_HERE"}' http://127.0.0.1:8080/v1/register/+15555550123

   Add `,"use_voice":true` after the captcha for a phone call instead of a text.
3. Enter the code you receive:

       curl -X POST http://127.0.0.1:8080/v1/register/+15555550123/verify/123456

4. Give it a name:

       curl -X PUT -H "Content-Type: application/json" -d '{"name":"Trivia Computer"}' http://127.0.0.1:8080/v1/profiles/+15555550123

5. Add the bot's number to your group from your phone. If it shows as invited rather
   than joined, send the bot any direct message first, then remove and re-add it.

### Option B: link your own account

Open <http://127.0.0.1:8080/v1/qrcodelink?device_name=trivia-bot> and scan it from
Signal on your phone: Settings > Linked devices. Questions will appear to come from
**you**, you won't get notifications for them, and this computer will be able to
read all your new Signal messages.

## 3. Start playing

1. Fill in `settings.env`: bot number, exact group name, time zone and times.
2. Run:

       docker compose restart signal
       docker compose up -d --build
       docker compose logs -f bot

The log should say "Playing in group". If it can't find the group, send a message
in the group; the log lists every group it can see. If no question is open,
it posts one straight away, whatever the time. After that, results and a new question come at both
times in `settings.env`.

## Running it on a desktop

- In Docker Desktop's settings, turn on starting Docker when you sign in. The bot then restarts by itself.
- Turn off automatic sleep. While the computer is asleep nothing is posted. When it wakes,
  the bot collects waiting answers and catches up.
- On Windows, run the `curl` commands from Git Bash or WSL, not PowerShell.

## Publishing the image privately (optional)

You don't need this to run the bot. It keeps a private copy on GitHub's registry
that you can install on another computer.

1. On GitHub, create a *classic* personal access token with only the `write:packages` scope.
2. Sign in, pasting the token when asked for a password (never share it in a chat):

       docker login ghcr.io -u YOUR_GITHUB_NAME

3. Create a file named `.env` in this folder, using your GitHub name in lowercase:

       BOT_IMAGE=ghcr.io/your-github-name/trek-trivia-bot:latest

4. Build and publish:

       docker compose build bot
       docker compose push bot

5. On GitHub, open your profile > Packages > trek-trivia-bot and check that it says **Private**.

The image holds only `bot.py`, `questions.json` and their libraries. Your phone number, Signal
keys and scores stay on your computer.

## Keep these private

`settings.env`, `signal-data/` and `data/` hold your phone number, the keys to the bot's Signal
account, and players' names and answers. Git ignores them. Never commit or share them.

## Playing

- Reply `A`, `B`, `C` or `D`. The first answer is final. 🖖 = recorded, 🔒 = you already answered.
- Message the bot privately with your letter to hide it from the group.
- Cadet 1 point, Lieutenant 2, Captain 3, and +1 for the first correct answer.
- Once every group member has answered, the bot posts the results and a new question straight away.
  People who were invited but haven't joined don't count. If someone doesn't answer, results come
  at the usual time.
- `!scores`, `!month`, `!question`, `!help`

## Changing things

- **Questions:** there are over 4,200 in `questions.json`. Each has a level (1-3), one answer,
  three wrong answers, a topic and optionally a note.
- **The mix:** about three in four questions are lore, and the rest are about episodes. Change
  `EPISODE_SHARE` in `bot.py` to adjust it (0 for lore only). `SKIP_TOPICS` lists topics that are
  never asked. Lore repeats only once every lore question has been used, and each episode topic
  works the same way.
- **After any change:** `docker compose up -d --build`
- **Scores** are in `data/trivia.db`. Back that up; delete it to start over.
- **Updates:** Signal connections stop working when too old. Every month or two run
  `docker compose pull signal && docker compose up -d`
- **Keep `signal-data` private.** It holds the keys to the bot's Signal account.

An unofficial fan project, not affiliated with Star Trek's owners or with Signal. It uses
[signal-cli-rest-api](https://github.com/bbernhard/signal-cli-rest-api).

Episode questions were generated from Wikipedia's episode lists (via
[trekpedia](https://github.com/gnramsay/trekpedia)) and, for the series up to Enterprise, checked against a
second source. Guest character questions come from the speaker names in [star-trek-lines](https://github.com/ohanessian/star-trek-lines).
Newer series are covered up to mid-2023.
