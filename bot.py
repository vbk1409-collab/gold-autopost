"""EURUSD channel auto-poster: daily filler posts + USD/EUR high-impact news posts.

Run once per cron tick (GitHub Actions) or in a loop on your PC:
    python bot.py            # one tick
    python bot.py --loop     # tick every 5 minutes forever
    python bot.py --dry      # print what would be posted, send nothing

Env: BOT_TOKEN, CHAT_ID, ADMIN (e.g. @your_admin), BRAND
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

VN = ZoneInfo("Asia/Ho_Chi_Minh")
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
ADMIN = os.environ.get("ADMIN", "@admin")
BRAND = os.environ.get("BRAND", "our team")

PRE_NEWS_MIN = 35      # post warning up to 35 min before release
POST_NEWS_MIN = 60     # post "news is out" up to 60 min after release
FILLER_WINDOW_MIN = 90 # filler slot can still go out up to 90 min late

# ---------------------------------------------------------------- templates
MORNING = [
    "Good morning guys ☀️\nEURUSD is moving. Stay ready, setups coming today 🔥",
    "Morning guys ☕\nNew day, new pips. Who is ready ? 👀",
    "Good morning team ❤\nFocus, discipline, profit. Let's go 🔥",
]
MINDSET = [
    "LOSING IS NOT AN OPTION.\n\nBut losing trades are part of the game. Protect your capital, follow the SL, and the market will pay the patient ones 💪",
    "PATIENCE PAYS.\n\nYou don't need 10 trades a day. One clean setup is enough. Wait for it, guys 😎",
    "DISCIPLINE > EMOTION.\n\nNo revenge trade, no overlot. Stick to the plan and let the setup work 🏆",
    "RISK FIRST, PROFIT SECOND.\n\nMax 1-2% per trade. Small losses, big wins. That's how we survive long term 🔥",
    "TRUST THE PROCESS.\n\nOne bad day doesn't define you. Consistency does 💪",
]
LONDON = [
    "London session is coming. All good ? 👀",
    "London opens soon guys. Ready for next one ? 👀",
    "Big money waking up in London 🔥\nEURUSD best hours start now. Hit your reaction if you're ready !",
]
NEWYORK = [
    "New York session tonight. Who is ready ? Drop a 🔥",
    "NY session loading... 👀\nCome on guys, hit your reaction let's hit {gate} reactions before we start !",
    "Volatility time is coming with New York 😎\nEURUSD will wake up. Stay close, guys !",
]
GOODNIGHT = [
    "That's all for today, guys. Take care and see you tomorrow ! ❤",
    "Done for today 😎\nSend your profit screenshot to {admin} 👇\nSee you tomorrow guys !",
    "Good job today team 🏆\nRest well, see you tomorrow ❤",
]
FEEDBACK = [
    "All good ? 👀\nSend your feedback & profit screenshot to {admin} 👇",
    "{brand} need {fb} more feedbacks before we continue ? 👀\nSend to {admin} 👇",
]

# Short "why it matters for EURUSD" notes, matched by keyword in the event title
NEWS_NOTES = [
    ("Non-Farm", "NFP is the biggest monthly mover for EURUSD. 50-100 pip spikes are normal."),
    ("CPI", "Inflation data. Hot number = strong currency. EURUSD can jump 40-80 pips."),
    ("PPI", "Producer inflation. Can push EURUSD fast in both directions."),
    ("Federal Funds Rate", "Fed rate decision. EURUSD can move hard on any surprise or tone change."),
    ("FOMC", "Fed day. Expect wild spikes on EURUSD. Stay careful guys."),
    ("Powell", "Powell speaking. Every word can move the Dollar."),
    ("Main Refinancing Rate", "ECB rate decision. The biggest event for the Euro."),
    ("Monetary Policy", "ECB statement. Euro can swing hard."),
    ("ECB Press Conference", "ECB press conference. Lagarde's tone drives EURUSD."),
    ("Lagarde", "Lagarde speaking. Watch the Euro closely."),
    ("PMI", "Business activity. Quick 20-40 pip move on EURUSD possible."),
    ("Unemployment Claims", "Jobless claims. Usually a quick spike on EURUSD."),
    ("Unemployment Rate", "Job market health. Moves the Dollar together with NFP."),
    ("GDP", "Growth data. Strong number = strong currency."),
    ("Retail Sales", "Consumer spending. Can shake EURUSD for 30-60 pips."),
    ("ISM", "Business activity. Watch for a fast move on EURUSD."),
    ("JOLTS", "Job openings. Labor market signal for the Fed."),
    ("PCE", "Fed's favorite inflation gauge. Big one for the Dollar."),
]

FILLER_SLOTS = [  # (HH:MM VN time, key, template list)
    ("07:30", "morning", MORNING),
    ("12:00", "mindset", MINDSET),
    ("14:00", "london", LONDON),
    ("17:30", "feedback", FEEDBACK),
    ("19:00", "newyork", NEWYORK),
    ("22:45", "goodnight", GOODNIGHT),
]


# ---------------------------------------------------------------- helpers
def pick(options, now, salt=0):
    return options[(now.timetuple().tm_yday + salt) % len(options)]


def fill(text, now):
    seed = now.timetuple().tm_yday
    return text.format(admin=ADMIN, brand=BRAND, gate=200 + (seed * 37) % 150, fb=20 + (seed * 13) % 25)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"sent": {}}


def save_state(state, now):
    cutoff = (now - timedelta(days=8)).strftime("%Y-%m-%d")
    state["sent"] = {k: v for k, v in state["sent"].items() if v >= cutoff}
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)


def fetch_calendar():
    req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def usd_red_news(events):
    out = []
    for e in events:
        if e.get("country") not in ("USD", "EUR") or e.get("impact") != "High":
            continue
        try:
            t = datetime.fromisoformat(e["date"]).astimezone(VN)
        except (KeyError, ValueError):
            continue
        out.append({**e, "vn": t})
    return sorted(out, key=lambda e: e["vn"])


def group_by_time(events):
    groups = {}
    for e in events:
        groups.setdefault(e["vn"], []).append(e)
    return sorted(groups.items())


def note_for(titles):
    for key, note in NEWS_NOTES:
        if any(key.lower() in t.lower() for t in titles):
            return note
    return "High impact news. EURUSD can spike both ways."


def fmt_event(e):
    line = f"• {e.get('country', '')} {e['title']}".replace("•  ", "• ")
    parts = []
    if e.get("actual"):
        parts.append(f"Actual: {e['actual']}")
    if e.get("forecast"):
        parts.append(f"Forecast: {e['forecast']}")
    if e.get("previous"):
        parts.append(f"Previous: {e['previous']}")
    return line + ("\n   " + " | ".join(parts) if parts else "")


def send(text, dry):
    if dry or not BOT_TOKEN:
        print("---- POST ----\n" + text + "\n")
        return True
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        with urllib.request.urlopen(url, data=data, timeout=20) as r:
            return json.loads(r.read().decode()).get("ok", False)
    except Exception as ex:  # noqa: BLE001
        print("send failed:", ex, file=sys.stderr)
        return False



CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X?interval=15m&range=5d"
CHART_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chart.png")


def fetch_candles():
    req = urllib.request.Request(CHART_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        res = json.loads(r.read().decode())["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        rows.append((datetime.fromtimestamp(ts, VN), o, h, l, c))
    return rows[-96:]  # last 24 hours of M15


def make_chart(candles, now, mark=None, path=CHART_PATH):
    """MT5-mobile style M15 chart: white background, green/red candles, bid line. mark = news time."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    bg, up, dn, grid, txt = "#ffffff", "#26a69a", "#ef5350", "#e9edf2", "#5f6b7a"
    candles = candles[-60:]  # ~15 hours of M15, phone-width
    fig, ax = plt.subplots(figsize=(7.2, 12.8), dpi=100)
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)
    for i, (_, o, h, l, c) in enumerate(candles):
        col = up if c >= o else dn
        ax.vlines(i, l, h, color=col, linewidth=1.4)
        ax.add_patch(plt.Rectangle((i - 0.33, min(o, c)), 0.66, max(abs(c - o), 0.00001), color=col))
    last = candles[-1][4]
    lo = min(r[3] for r in candles); hi = max(r[2] for r in candles); pad = (hi - lo) * 0.08 or 0.0005
    ax.set_ylim(lo - pad, hi + pad)
    ax.axhline(last, color=up if candles[-1][4] >= candles[-1][1] else dn, linewidth=1)
    ax.text(1.0, last, f"{last:.5f}", transform=ax.get_yaxis_transform(), color="white", va="center",
            ha="left", fontsize=13, fontweight="bold",
            bbox=dict(facecolor=up if candles[-1][4] >= candles[-1][1] else dn, edgecolor="none", pad=3))
    if mark is not None:
        for i, row in enumerate(candles):
            if row[0] >= mark:
                ax.axvline(i - 0.5, color="#1e88e5", linewidth=1.2, linestyle=(0, (4, 3)))
                ax.text(i - 0.1, hi + pad * 0.6, "NEWS", color="#1e88e5", fontsize=13, fontweight="bold", va="top")
                break
    step = max(1, len(candles) // 4)
    ticks = list(range(step // 2, len(candles) - 3, step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([candles[i][0].strftime("%d %b %H:%M") for i in ticks])
    ax.set_xlim(-1, len(candles) + 3)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_formatter(matplotlib.ticker.FormatStrFormatter("%.5f"))
    ax.tick_params(colors=txt, labelsize=12, length=0)
    ax.grid(color=grid, linewidth=0.8, linestyle=(0, (2, 3)))
    for sp in ax.spines.values():
        sp.set_color("#d5dbe3")
    ax.text(0.01, 0.995, "EURUSD, M15", transform=ax.transAxes, color="#1c2733", fontsize=17, fontweight="bold", va="top")
    ax.text(0.01, 0.968, f"Euro vs US Dollar   {now:%d %b %H:%M} GMT+7", transform=ax.transAxes, color=txt, fontsize=12, va="top")
    fig.text(0.45, 0.5, BRAND.upper(), color="#000000", alpha=0.04, fontsize=46, ha="center", va="center",
             fontweight="bold", rotation=0)
    fig.subplots_adjust(left=0.02, right=0.80, top=0.99, bottom=0.04)
    fig.savefig(path, facecolor=bg)
    plt.close(fig)
    return path


def chart_for(now, mark=None):
    try:
        candles = fetch_candles()
        if len(candles) < 10:
            return None
        return make_chart(candles, now, mark)
    except Exception as ex:  # noqa: BLE001
        print("chart failed:", ex, file=sys.stderr)
        return None


def send_photo(path, caption, dry):
    if dry or not BOT_TOKEN:
        print(f"---- PHOTO {path} ----\n{caption}\n")
        return True
    boundary = "----goldbot" + str(int(time.time() * 1000))
    parts = []
    for name, val in (("chat_id", CHAT_ID), ("caption", caption[:1024])):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{val}\r\n'.encode())
    with open(path, "rb") as f:
        img = f.read()
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="chart.png"\r\n'
                 f"Content-Type: image/png\r\n\r\n".encode() + img + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode()).get("ok", False)
    except Exception as ex:  # noqa: BLE001
        print("photo failed:", ex, file=sys.stderr)
        return send(caption, dry)  # fall back to text


def send_with_chart(text, now, dry, mark=None):
    path = chart_for(now, mark)
    return send_photo(path, text, dry) if path else send(text, dry)


# ---------------------------------------------------------------- posts
def morning_brief(today_news, now):
    text = fill(pick(MORNING, now), now)
    if today_news:
        lines = ["", "", "📅 RED NEWS TODAY (USD & EUR, GMT+7):"]
        for t, evs in group_by_time(today_news):
            for e in evs:
                lines.append(f"{t:%H:%M}{' (tonight)' if t.date() > now.date() else ''} – {e.get('country', '')} {e['title']}")
        lines.append("\nCareful around these times guys 👀")
        text += "\n".join(lines)
    else:
        text += "\n\nNo red news today for EURUSD. Clean technical day 😎"
    return text


def pre_news(t, evs):
    body = "\n".join(fmt_event(e) for e in evs)
    return (
        f"⚠️ HIGH IMPACT NEWS AT {t:%H:%M} (GMT+7)\n\n{body}\n\n"
        f"{note_for([e['title'] for e in evs])}\n\n"
        "Protect your positions, move SL to breakeven if you're in profit. "
        "No new entry 15 mins before news guys 👀"
    )


def post_news(t, evs):
    names = " + ".join(f"{e.get('country', '')} {e['title']}".strip() for e in evs)
    return (
        f"NEWS IS OUT 🔥\n\n{names}\n\n"
        "Look at EURUSD now 👆 Don't chase the first spike. Wait for M15 candle close and let the market show direction.\n"
        "Next setup coming, stay close guys 😎"
    )


def tick(now, events, state, dry):
    sent = state["sent"]
    today = now.strftime("%Y-%m-%d")
    weekday = now.weekday()  # 0=Mon .. 6=Sun
    news = usd_red_news(events) if events is not None else []
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1, hours=7)  # include overnight Fed/Powell
    today_news = [e for e in news if day_start <= e["vn"] < day_end]
    posted = 0

    # 1) news posts
    for t, evs in group_by_time(news):
        key_pre, key_post = f"pre:{t.isoformat()}", f"post:{t.isoformat()}"
        delta = (t - now).total_seconds() / 60
        if 0 <= delta <= PRE_NEWS_MIN and key_pre not in sent:
            if send_with_chart(pre_news(t, evs), now, dry):
                sent[key_pre] = today
                posted += 1
        elif -POST_NEWS_MIN <= delta < 0 and key_post not in sent:
            sent.setdefault(key_pre, today)  # too late for warning, skip it
            if send_with_chart(post_news(t, evs), now, dry, mark=t):
                sent[key_post] = today
                posted += 1

    # 2) filler posts (Mon-Fri only; forex is closed on weekends)
    if weekday < 5:
        for hhmm, key, options in FILLER_SLOTS:
            h, m = map(int, hhmm.split(":"))
            slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
            late = (now - slot).total_seconds() / 60
            k = f"{key}:{today}"
            if 0 <= late <= FILLER_WINDOW_MIN and k not in sent:
                if key == "morning":
                    text = morning_brief(today_news, now)
                else:
                    text = fill(pick(options, now), now)
                if send(text, dry):
                    sent[k] = today
                    posted += 1
    return posted


def main():
    dry = "--dry" in sys.argv
    loop = "--loop" in sys.argv
    if not dry and not (BOT_TOKEN and CHAT_ID):
        print("BOT_TOKEN/CHAT_ID missing - nothing sent")
        return
    while True:
        now = datetime.now(VN)
        try:
            events = fetch_calendar()
        except Exception as ex:  # noqa: BLE001
            print("calendar fetch failed:", ex, file=sys.stderr)
            events = None
        state = load_state()
        n = tick(now, events, state, dry)
        save_state(state, now)
        print(f"{now:%Y-%m-%d %H:%M} posted {n}")
        if not loop:
            break
        time.sleep(300)


if __name__ == "__main__":
    main()
