#!/usr/bin/env python3
"""
Dohvaća sportski TV raspored za danas i iduća dva dana sa sporter.com.hr
i sprema ga u data/schedule.json, koji čita index.html.

Pokretanje lokalno:
    pip install requests beautifulsoup4
    python scraper/scrape.py

Ako dohvat današnjeg rasporeda ne uspije, stari podaci ostaju netaknuti,
a skripta završava s greškom (GitHub ti tada pošalje mail).
"""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, NavigableString

BASE = "https://sporter.com.hr/prijenos-uzivo/"
SLUGS = ["pon", "uto", "sri", "cet", "pet", "sub", "ned"]  # ponedjeljak = 0
DAYS_AHEAD = 3
OUT = Path(__file__).resolve().parent.parent / "data" / "schedule.json"
HEADERS = {
    "User-Agent": "SportNaTV/1.0 (osobni projekt, dohvat dvaput dnevno)",
    "Accept-Language": "hr,en;q=0.5",
}
MONTHS = {"sij": 1, "velj": 2, "ožu": 3, "tra": 4, "svi": 5, "lip": 6,
          "srp": 7, "kol": 8, "ruj": 9, "lis": 10, "stu": 11, "pro": 12}

# Redoslijed je bitan: "američki nogomet" mora pasti u "ostalo" prije provjere za "nogomet".
SPORT_RULES = [
    ("američki", "ostalo"), ("futsal", "ostalo"),
    ("nogomet", "nogomet"), ("košark", "kosarka"), ("rukomet", "rukomet"),
    ("tenis", "tenis"), ("hokej", "hokej"), ("vaterpolo", "vaterpolo"),
    ("odbojk", "odbojka"), ("motošport", "motosport"), ("formula", "motosport"),
    ("alpsko", "ostalo"), ("skok", "ostalo"), ("biciklizam", "ostalo"), ("mma", "borbe"), ("boks", "borbe"), ("ufc", "borbe"),
]

DAY_HEADER = re.compile(r"(\d{1,2})\.\s*([a-zčćžšđ]+)\s*\|", re.I)
TIME_RE = re.compile(r"^(\d{1,2}:\d{2})(\s+Pods\.?)?$")
NOISE_RE = re.compile(r"^(Pods\.?|Uživo|Uskoro)$", re.I)
STOP_RE = re.compile(r"blokator oglasa|adblock", re.I)
SPORT_HEADER = re.compile(r"^(.+?)\s*Prijenosi\s*·\s*\d+", re.I)
SPORT_NAMES = {"nogomet", "košarka", "rukomet", "tenis", "hokej", "vaterpolo", "odbojka",
               "motošport", "mma i boks", "golf", "snooker", "pikado", "američki nogomet",
               "futsal", "biciklizam", "alpsko skijanje", "skokovi", "mma", "squash", "atletika", "zimski sportovi", "ostalo"}
CHANNEL_RE = re.compile(
    r"^(Arena Sport (\d+|Fight)|Sportklub (\d+|HD|4K|Fight|Golf|Esports)|MAX ?Sport ?\d|"
    r"HTV ?\d|HRT ?\d?|HRTi|DAZN|Eurosport( ?\d)?( - Balkan)?|HBO Max|Nova TV|RTL( ?2| Kockica)?|Voyo|"
    r"SPTV|ZonaSport( ?\d| TV)?|Hajduk (Digital )?TV|EHF TV|Doma TV|Netflix|ProBox TV|YouTube|"
    r"Arena Sport|Sportklub)$", re.I)
MAX_LINE = 120


def sport_id(text: str) -> str:
    t = text.lower()
    for key, sid in SPORT_RULES:
        if key in t:
            return sid
    return "ostalo"


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def nice_title(t: str) -> str:
    return re.sub(r"\s+[-–]\s+", " – ", clean(t))


def page_lines(html: str) -> list[str]:
    """Pretvori stranicu u niz redaka teksta. Neovisno o točnim HTML oznakama."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    for img in soup.find_all("img"):
        title = clean(img.get("title", "") or img.get("alt", ""))
        # stari izgled stranice: kanal je bio slika s opisom "Uživo na X"
        if title.lower().startswith("uživo na "):
            img.replace_with(NavigableString("\n" + title[9:] + "\n"))
        else:
            img.decompose()
    text = soup.get_text("\n")
    return [l for l in (clean(x) for x in text.split("\n")) if l]


def parse(html: str, day: dt.date) -> list | None:
    """Vraća listu prijenosa ili None ako stranica nije za traženi dan."""
    lines = page_lines(html)
    started, date_ok = False, False
    sport = "ostalo"
    events, cur = [], None

    def push():
        if cur and cur["ch"]:
            title = nice_title(cur["info"][0]) if cur["info"] else "Prijenos"
            comp = cur["info"][1] if len(cur["info"]) > 1 else ""
            # "Slalom | Bormio" + natjecanje "Bormio" -> naslov "Slalom"
            if comp and title.endswith(" | " + comp):
                title = title[: -len(" | " + comp)]
            # redci: naslov, natjecanje, [hrvatski igrači], opis
            cro = "Hrvatska reprezentacija" if re.search(r"\bHrvatska\b", title) else ""
            if len(cur["info"]) >= 4 and not re.search(r"[|:@\d]| - ", cur["info"][2]):
                cro = cur["info"][2]
            events.append({
                "t": cur["t"].zfill(5), "s": cur["s"], "title": title, "comp": comp,
                "cro": cro,
                "ch": list(dict.fromkeys(cur["ch"])),
            })

    for line in lines:
        if not started:
            m = DAY_HEADER.search(line)
            if m and "|" in line:
                started = True
                d, mon = int(m.group(1)), MONTHS.get(m.group(2).lower().rstrip("."))
                date_ok = (d == day.day and mon == day.month)
            continue
        if STOP_RE.search(line):
            break
        m = SPORT_HEADER.match(line)
        if m or line.lower() in SPORT_NAMES:
            push(); cur = None
            sport = sport_id(m.group(1) if m else line)
            continue
        if NOISE_RE.match(line):
            continue
        tm = TIME_RE.match(line)
        if tm:
            push()
            cur = {"t": tm.group(1), "s": sport, "info": [], "ch": []}
            continue
        if cur is None:
            continue
        if CHANNEL_RE.match(line):
            cur["ch"].append(line)
        elif not cur["ch"] and len(line) <= MAX_LINE and not line.startswith("Prijenosi"):
            cur["info"].append(line)
    push()

    if not date_ok:
        return None
    seen, unique = set(), []
    for e in events:
        key = (e["t"], e["title"], tuple(e["ch"]))
        if key not in seen:
            seen.add(key); unique.append(e)
    unique.sort(key=lambda e: e["t"])
    return unique


def fetch(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    r.encoding = r.encoding or "utf-8"
    return r.text


def main() -> int:
    today = dt.datetime.now(ZoneInfo("Europe/Zagreb")).date()
    days = []
    for i in range(DAYS_AHEAD):
        day = today + dt.timedelta(days=i)
        url = BASE + SLUGS[day.weekday()]
        try:
            events = parse(fetch(url), day)
        except Exception as exc:  # mreža, promjena stranice...
            print(f"{day}: greška pri dohvatu {url}: {exc}")
            continue
        if events is None:
            print(f"{day}: stranica {url} nije za ovaj datum, preskačem.")
            continue
        print(f"{day}: {len(events)} prijenosa")
        days.append({"date": day.isoformat(), "events": events})
        time.sleep(3)

    if not days or days[0]["date"] != today.isoformat() or not days[0]["events"]:
        print("Nisam dobio današnji raspored. Stari podaci ostaju.")
        return 1

    data = {
        "generated": dt.datetime.now(ZoneInfo("Europe/Zagreb")).isoformat(timespec="minutes"),
        "source": "https://sporter.com.hr/",
        "days": days,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Spremljeno u {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
