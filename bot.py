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

POLL = [
    "Which way for EURUSD today guys ? 🤔\n\n🔥 = BUY\n👀 = SELL\n\nDrop your reaction 👇",
    "Quick poll guys 👇\nEURUSD next 100 pips: up or down ?\n\n❤ = UP\n😎 = DOWN",
    "Tell me guys, are you in profit this week ? 🏆\nReact ❤ if yes, 💪 if still working on it",
]
TIPS = [
    "TRADING TIP 💡\n\nNever move your SL further away. If the setup is wrong, accept it and wait for the next one.",
    "TRADING TIP 💡\n\nTake partial profit at TP1 and move SL to breakeven. Free trade, zero stress 😎",
    "TRADING TIP 💡\n\nNo trading 15 mins before and after red news. Spreads widen and stops get hunted.",
    "TRADING TIP 💡\n\nThe best trades come from patience, not from screen time. Wait for your level 👀",
    "TRADING TIP 💡\n\nRisk the same % on every trade. Consistency in risk = consistency in results 🔥",
]

FILLER_SLOTS = [  # (HH:MM VN time, key, template list or "chart")
    ("07:30", "morning", MORNING),
    ("09:00", "chart_asia", "chart"),
    ("11:00", "mindset", MINDSET),
    ("13:00", "poll", POLL),
    ("14:00", "london", LONDON),
    ("15:30", "chart_london", "chart"),
    ("17:30", "feedback", FEEDBACK),
    ("18:30", "tip", TIPS),
    ("19:00", "newyork", NEWYORK),
    ("20:45", "chart_ny", "chart"),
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
    return rows[-150:]  # enough M15 bars for MA + 120 visible


def make_chart(candles, now, mark=None, path=CHART_PATH, tf_min=15):
    """MT5-mobile dark style chart (black bg, dashed grid, teal/red candles, red MA). mark = news time."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    bg, up, dn, grid, txt, ma_col = "#000000", "#26a69a", "#ef5350", "#3a3a3a", "#e6e6e6", "#ff1a1a"
    closes_all = [r[4] for r in candles]
    period = 21
    ma_all = []
    k = 2 / (period + 1)
    for i, c in enumerate(closes_all):
        ma_all.append(c if i == 0 else ma_all[-1] + k * (c - ma_all[-1]))
    n = min(120, len(candles))
    candles, ma = candles[-n:], ma_all[-n:]

    fig = plt.figure(figsize=(7.2, 12.8), dpi=150)
    fig.patch.set_facecolor(bg)
    ax = fig.add_axes([0.0, 0.05, 0.835, 0.93])
    ax.set_facecolor(bg)
    for i, (_, o, h, l, c) in enumerate(candles):
        col = up if c >= o else dn
        ax.vlines(i, l, h, color=col, linewidth=0.8)
        ax.add_patch(plt.Rectangle((i - 0.3, min(o, c)), 0.6, max(abs(c - o), 0.000005), color=col, linewidth=0))
    ax.plot(range(n), ma, color=ma_col, linewidth=1.6)
    lo = min(r[3] for r in candles); hi = max(r[2] for r in candles); pad = (hi - lo) * 0.10 or 0.0005
    ax.set_ylim(lo - pad * 1.4, hi + pad * 1.6)
    ax.set_xlim(-0.5, n + 0.5)
    last = candles[-1][4]
    ax.axhline(last, color=up, linewidth=0.9)
    left = tf_min * 60 - (now.minute * 60 + now.second) % (tf_min * 60)
    ax.text(1.01, last, f"{last:.5f}\n{left // 60:02d}:{left % 60:02d}", transform=ax.get_yaxis_transform(),
            color="#ffffff", va="center", ha="left", fontsize=12, linespacing=1.1,
            bbox=dict(facecolor=up, edgecolor="none", pad=4), clip_on=False, zorder=10)
    if mark is not None:
        for i, row in enumerate(candles):
            if row[0] >= mark:
                ax.axvline(i - 0.5, color="#4fa3ff", linewidth=1.1, linestyle=(0, (4, 3)))
                ax.text(i, hi + pad * 1.2, " NEWS", color="#4fa3ff", fontsize=11, fontweight="bold", va="center")
                break
    ax.yaxis.tick_right()
    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(18))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FormatStrFormatter("%.5f"))
    y0, y1 = ax.get_ylim()
    ax.set_yticks([t for t in ax.get_yticks() if y0 < t < y1 and abs(t - last) > (y1 - y0) * 0.025])
    step = max(1, n // 4)
    ticks = list(range(step // 3, n - 2, step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([candles[i][0].strftime("%-d %b %H:%M") for i in ticks])
    ax.tick_params(colors=txt, labelsize=12, length=0, pad=6)
    ax.grid(color=grid, linewidth=0.7, linestyle=(0, (4, 4)))
    for side, sp in ax.spines.items():
        sp.set_color("#5a5a5a" if side in ("right", "bottom") else bg)
    ax.text(0.015, 0.985, "EURUSD", transform=ax.transAxes, color="#4fa3ff", fontsize=15, va="top")
    ax.text(0.162, 0.985, f"\u25be M{tf_min}" if tf_min < 60 else "\u25be H1", transform=ax.transAxes,
            color=txt, fontsize=15, va="top")
    ax.text(0.015, 0.962, "Euro vs US Dollar", transform=ax.transAxes, color=txt, fontsize=14, va="top")
    fig.text(0.42, 0.55, BRAND.upper(), color="#ffffff", alpha=0.05, fontsize=40, ha="center", va="center",
             fontweight="bold")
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
CHART_INTRO = {
    "chart_asia": "EURUSD M15 morning view 👀",
    "chart_london": "EURUSD M15 London update 🔥",
    "chart_ny": "EURUSD M15 New York update 😎",
}


def chart_update(key, now, dry):
    """Market update with chart; text is built only from the real candles."""
    try:
        candles = fetch_candles()
    except Exception as ex:  # noqa: BLE001
        print("candles failed:", ex, file=sys.stderr)
        return False
    if len(candles) < 30:
        return False
    k = 2 / 22
    ma = candles[0][4]
    for r in candles:
        ma = ma + k * (r[4] - ma)
    last = candles[-1][4]
    recent = candles[-32:]  # last ~8 hours
    hi = max(r[2] for r in recent)
    lo = min(r[3] for r in recent)
    move = (last - recent[0][1]) * 10000
    side = "above" if last > ma else "below"
    bias = "Buyers in control for now 🔥" if last > ma else "Sellers in control for now 👀"
    text = (
        f"{CHART_INTRO.get(key, 'EURUSD M15 update 👀')}\n\n"
        f"Price: {last:.5f}\n"
        f"Last 8h range: {lo:.5f} – {hi:.5f}\n"
        f"Move last 8h: {move:+.0f} pips\n\n"
        f"Price is {side} the MA. {bias}\n"
        "Stay close guys, setups coming 💪"
    )
    path = make_chart(candles, now)
    return send_photo(path, text, dry)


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
                if options == "chart":
                    ok = chart_update(key, now, dry)
                elif key == "morning":
                    ok = send(morning_brief(today_news, now), dry)
                else:
                    ok = send(fill(pick(options, now), now), dry)
                if ok:
                    sent[k] = today
                    posted += 1
                break  # at most one filler per tick, spreads posts out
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
