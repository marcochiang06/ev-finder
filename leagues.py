"""Which football competitions to scan.

LEAGUES in .env (or --leagues) picks a set: top5 (the default: top 5 leagues, Champions
League, Europa League, Championship, Eredivisie), top10 or all. Domestic cups are not included. You can also list
your own names, comma separated, e.g. LEAGUES=top5,eredivisie,scottish premiership.

Names are matched on the competition name the odds feed gives (sport_title), and on
its competition key, after lower-casing and dropping punctuation. Women's, youth
(U17-U23), reserve and B-team competitions are always left out.
"""

from __future__ import annotations

import re

SETS = {
    "top5": [
        # England
        "england premier league", "english premier league", "epl",
        "england - premier league",
        # Spain
        "la liga", "laliga", "spain la liga", "spanish la liga", "spain primera division",
        "laliga ea sports", "la liga ea sports",
        # Italy (plain "serie a" left out on purpose: Brazil and Ecuador use it too)
        "italy serie a", "italian serie a", "serie a italy", "serie a enilive",
        # Germany
        "germany bundesliga", "german bundesliga", "1 bundesliga",
        # France
        "france ligue 1", "french ligue 1", "ligue 1 mcdonald s",
        # Europe
        "uefa champions league", "champions league",
        "uefa europa league", "europa league",
        # England Championship and Netherlands Eredivisie (added 1 Dec 2026)
        "efl championship", "england championship", "english championship", "sky bet championship",
        "eredivisie", "netherlands eredivisie", "dutch eredivisie",
    ],
}
SETS["main"] = SETS["top5"]
SETS["top10"] = SETS["top5"] + [
    "primeira liga", "portugal primeira liga", "liga portugal", "liga portugal betclic",
    "belgium pro league", "belgian pro league", "jupiler pro league", "belgium first division a", "scottish premiership", "scotland premiership", "spfl premiership",
    "uefa europa conference league", "uefa conference league", "conference league",
]

EXCLUDE = re.compile(r"\b(women|womens|woman|feminin\w*|femen\w*|frauen|ladies|wsl|"
                     r"u ?1[5-9]|u ?2[0-3]|youth|junior|reserves?|academy|amateur|"
                     r"ii|b team|primavera|premier league 2|pl2)\b")


def norm(text: str | None) -> str:
    t = (text or "").lower().replace("soccer_", "").replace("_", " ")
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def allowed_names(spec: str) -> set[str] | None:
    """None means every competition (spec 'all')."""
    names: set[str] = set()
    for part in (p.strip().lower() for p in spec.split(",") if p.strip()):
        if part == "all":
            return None
        names.update(norm(n) for n in SETS.get(part, [part]))
        if part == "top10":
            names.add("@top5")
        names.add(f"@{part}")
    return names


def _clubs(*names: str) -> re.Pattern:
    return re.compile(r"\b(" + "|".join(names) + r")\b")


# Plain names many countries use ("Premier League": England, Israel, Russia...; "Ligue 1":
# France, Algeria...). They count only when BOTH teams are clubs from the right country.
ENGLISH = _clubs("arsenal", "aston villa", "bournemouth", "afc bournemouth", "brentford", "brighton",
                 "burnley", "chelsea", "crystal palace", "everton", "fulham", "ipswich", "leeds",
                 "leicester", "liverpool", "luton", "manchester city", "manchester united", "man city",
                 "man utd", "man united", "newcastle", "nottingham forest", "nott m forest", "sheffield united",
                 "sheffield utd", "southampton", "sunderland", "tottenham", "spurs", "west ham", "wolverhampton",
                 "wolves", "watford", "norwich", "middlesbrough", "coventry", "hull", "west brom",
                 "west bromwich", "blackburn", "bristol city", "cardiff", "swansea", "stoke", "derby",
                 "preston", "millwall", "qpr", "queens park rangers", "plymouth", "portsmouth", "oxford united",
                 "sheffield wednesday", "sheffield wed", "birmingham", "wrexham", "charlton",
                 "bolton", "huddersfield", "stockport", "barnsley", "wigan", "reading", "blackpool",
                 "lincoln", "peterborough", "rotherham", "wycombe", "leyton orient", "mansfield", "exeter",
                 "northampton", "bradford", "doncaster", "port vale", "afc wimbledon", "burton",
                 "stevenage", "cambridge united", "bristol rovers", "shrewsbury", "west bromwich albion")
FRENCH = _clubs("psg", "paris saint germain", "paris sg", "paris fc", "marseille", "olympique de marseille",
                "lyon", "olympique lyonnais", "monaco", "lille", "nice", "lens", "rennes", "stade rennais",
                "nantes", "toulouse", "strasbourg", "brest", "reims", "montpellier", "auxerre", "angers",
                "le havre", "saint etienne", "st etienne", "lorient", "metz", "clermont")
GERMAN = _clubs("bayern", "bayern munich", "bayern munchen", "dortmund", "borussia dortmund", "leverkusen",
                "bayer leverkusen", "leipzig", "rb leipzig", "stuttgart", "vfb stuttgart", "frankfurt",
                "eintracht frankfurt", "wolfsburg", "freiburg", "hoffenheim", "mainz", "monchengladbach",
                "gladbach", "werder", "bremen", "augsburg", "union berlin", "heidenheim", "bochum",
                "st pauli", "holstein kiel", "koln", "cologne", "hamburg", "hamburger sv", "darmstadt",
                "schalke", "hertha", "dusseldorf", "hannover", "elversberg", "paderborn")
ITALIAN = _clubs("atalanta", "bologna", "cagliari", "como", "cremonese", "empoli", "fiorentina", "frosinone",
                 "genoa", "inter", "internazionale", "juventus", "lazio", "lecce", "milan", "ac milan", "monza",
                 "napoli", "parma", "pisa", "roma", "salernitana", "sampdoria", "sassuolo", "spezia", "torino",
                 "udinese", "venezia", "verona", "hellas verona")
SCOTTISH = _clubs("celtic", "rangers", "aberdeen", "hearts", "heart of midlothian", "hibernian", "hibs",
                  "dundee", "dundee united", "dundee utd", "motherwell", "kilmarnock", "st mirren",
                  "st johnstone", "ross county", "livingston", "falkirk")
BELGIAN = _clubs("anderlecht", "club brugge", "brugge", "genk", "gent", "standard liege", "standard",
                 "antwerp", "union st gilloise", "union saint gilloise", "union sg", "charleroi",
                 "mechelen", "westerlo", "cercle brugge", "oh leuven", "leuven", "sint truiden",
                 "stvv", "dender", "kortrijk", "beerschot", "la louviere")

# plain name -> (the set it belongs to, the clubs both teams must match)
AMBIGUOUS = {
    "premier league": ("top5", ENGLISH),
    "bundesliga": ("top5", GERMAN),
    "ligue 1": ("top5", FRENCH),
    "serie a": ("top5", ITALIAN),
    "championship": ("top5", ENGLISH),
    "premiership": ("top10", SCOTTISH),
    "pro league": ("top10", BELGIAN),
    "first division a": ("top10", BELGIAN),
}


def keep(event: dict, names: set[str] | None) -> bool:
    title, comp = norm(event.get("sport_title")), norm(event.get("competition_key"))
    teams = norm(f"{event.get('home_team', '')} {event.get('away_team', '')}")
    if EXCLUDE.search(title) or EXCLUDE.search(comp) or EXCLUDE.search(teams):
        return False
    if names is None:
        return True
    for plain, (group, clubs) in AMBIGUOUS.items():
        if plain in (title, comp) and (f"@{group}" in names or plain in names):
            home, away = norm(event.get("home_team")), norm(event.get("away_team"))
            return bool(clubs.search(home) and clubs.search(away))
    return title in names or comp in names
