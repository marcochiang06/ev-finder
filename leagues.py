"""Which football competitions to scan.

LEAGUES in .env (or --leagues) picks a set: top5 (the default: top 5 leagues, Champions
League, Europa League, Championship, Eredivisie, Scottish Premiership), top10 or all. Domestic cups for England,
Italy, Germany and Spain are included too. You can also list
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
        # Scottish Premiership (added 7 Dec 2026; The Odds API key soccer_spl)
        "scottish premiership", "scotland premiership", "spfl premiership", "premiership scotland", "spl",
        "william hill premiership",
        # Conference League and Portugal's Primeira Liga (added 7 Dec 2026). Portugal: only games
        # with Benfica, Porto or Sporting (BIG_PORTUGAL below); smaller games look sharp.
        "uefa europa conference league", "uefa conference league", "conference league",
        "europa conference league",
        "primeira liga", "portugal primeira liga", "liga portugal", "liga portugal betclic",
        "primeira liga portugal", "portugal primeira liga",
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
                     r"ii|b team|primavera|premier league 2|pl2|"
                     r"e ?football|e ?sports?|e ?soccer|e ?battle|ebasketball|cyber|esportsbattle|"
                     r"eadriaticleague|adriatic league|gt leagues|volta|fifa \d+|ea fc|h2h gg)\b")
# Esports teams carry the player's name in brackets: "FC Inter Milano (Gael)"
ESPORTS_PLAYER = re.compile(r"\([^)]*\)\s*$")


def norm(text: str | None) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()  # Köln -> Koln
    t = t.lower().replace("soccer_", "").replace("_", " ")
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

SPANISH = _clubs("real madrid", "barcelona", "fc barcelona", "atletico madrid", "atletico de madrid", "atl madrid",
                 "athletic bilbao", "athletic club", "real sociedad", "real betis", "betis", "sevilla", "villarreal",
                 "valencia", "celta vigo", "celta", "osasuna", "getafe", "girona", "mallorca", "rayo vallecano",
                 "alaves", "deportivo alaves", "espanyol", "levante", "elche", "real oviedo", "oviedo", "las palmas",
                 "leganes", "valladolid", "real valladolid", "cadiz", "granada", "almeria", "racing santander",
                 "deportivo la coruna", "sporting gijon", "real zaragoza", "zaragoza", "eibar", "malaga", "huesca",
                 "tenerife", "burgos", "albacete", "cordoba", "mirandes", "castellon", "eldense", "cartagena")
DUTCH = _clubs("ajax", "psv", "psv eindhoven", "feyenoord", "az alkmaar", "az", "twente", "fc twente", "utrecht",
               "fc utrecht", "sparta rotterdam", "nec", "nec nijmegen", "go ahead eagles", "heerenveen",
               "sc heerenveen", "groningen", "fc groningen", "fortuna sittard", "heracles", "pec zwolle", "zwolle",
               "nac breda", "willem ii", "rkc waalwijk", "almere city", "excelsior", "telstar", "volendam",
               "fc volendam", "vitesse", "cambuur", "de graafschap", "roda jc")

# Countries in the default set: a game counts when BOTH teams are clubs from the same one of
# these, whatever name the feed gives the competition (OddsRelay venues name them differently).
TOP_COUNTRIES = {"england": None, "spain": SPANISH, "italy": None, "germany": None, "france": None,
                 "netherlands": DUTCH}

# Domestic cups: one team (at least) must be a club from that country; the other can be lower league.
CUPS = {
    "coppa italia": "italy", "italian cup": "italy", "italy cup": "italy",
    "dfb pokal": "germany", "german cup": "germany", "germany cup": "germany",  # back in 2 Dec 2026
    "fa cup": "england", "efl cup": "england", "carabao cup": "england", "league cup": "england",
    "english cup": "england",
    "copa del rey": "spain", "spanish cup": "spain", "spain cup": "spain",
}

# plain name -> (the set it belongs to, the clubs both teams must match)
AMBIGUOUS = {
    "premier league": ("top5", ENGLISH),
    "bundesliga": ("top5", GERMAN),
    "ligue 1": ("top5", FRENCH),
    "serie a": ("top5", ITALIAN),
    "championship": ("top5", ENGLISH),
    "premiership": ("top5", SCOTTISH),
    "pro league": ("top10", BELGIAN),
    "first division a": ("top10", BELGIAN),
}


LOWER = re.compile(r"\b(league one|league two|league 1|league 2|national league|serie b|serie c|"
                   r"2 bundesliga|bundesliga 2|3 liga|segunda|laliga 2|la liga 2|laliga hypermotion|"
                   r"serie d|lega pro|eccellenza|ligue 2|national|eerste divisie|keuken kampioen|primera federacion|regionalliga)\b")

FOREIGN = re.compile(r"\b(russia\w*|israel\w*|scot\w*|wales|welsh|irish|ireland|northern|usa|mls|"
                     r"brazil\w*|argentin\w*|mexic\w*|portug\w*|belgi\w*|austria\w*|swiss|switzerland|"
                     r"turk\w*|greek|greece|danish|denmark|swed\w*|norw\w*|polish|poland|czech|croatia\w*|"
                     r"serbia\w*|ekstraklasa|puchar|ukrain\w*|roman\w*|bulgaria\w*|hungar\w*|japan\w*|chin\w*|korea\w*|"
                     r"austral\w*|saudi|egypt\w*|alger\w*|morocc\w*|tunisia\w*|south africa\w*|india\w*|"
                     r"caf|afc|concacaf|conmebol|copa libertadores|libertadores|sudamericana|asia\w*|africa\w*)\b")

# Top-division clubs for the 2026-27 season, used only for the cup filter. A promoted club
# missing here just means its cup games against lower teams are hidden: add it if so.
TOP_FLIGHT = {
    "england": _clubs("arsenal", "aston villa", "bournemouth", "brentford", "brighton", "chelsea",
                      "crystal palace", "everton", "fulham", "leeds", "liverpool", "manchester city",
                      "man city", "manchester united", "manchester utd", "man utd", "man united", "newcastle",
                      "nottingham forest", "nott m forest", "sunderland", "tottenham", "spurs", "coventry",
                      "ipswich", "hull", "west ham", "wolverhampton", "wolves", "burnley"),
    "spain": _clubs("real madrid", "barcelona", "atletico madrid", "atletico de madrid", "atl madrid",
                    "athletic bilbao", "athletic club", "real sociedad", "real betis", "betis", "sevilla",
                    "villarreal", "valencia", "celta vigo", "celta", "osasuna", "getafe", "girona", "mallorca",
                    "rayo vallecano", "alaves", "deportivo alaves", "espanyol", "levante", "elche", "real oviedo"),
    "italy": _clubs("atalanta", "bologna", "cagliari", "como", "cremonese", "fiorentina", "genoa", "inter",
                    "internazionale", "juventus", "lazio", "lecce", "milan", "ac milan", "napoli", "parma",
                    "pisa", "roma", "sassuolo", "torino", "udinese", "verona", "hellas verona", "venezia",
                    "palermo", "monza"),
    "germany": _clubs("bayern", "dortmund", "leverkusen", "leipzig", "stuttgart", "frankfurt", "wolfsburg",
                      "freiburg", "hoffenheim", "mainz", "monchengladbach", "gladbach", "werder", "bremen",
                      "augsburg", "union berlin", "heidenheim", "st pauli", "koln", "cologne", "hamburg",
                      "hamburger sv", "schalke", "elversberg", "paderborn"),
}

TOP_COUNTRIES.update(england=ENGLISH, italy=ITALIAN, germany=GERMAN, france=FRENCH)


BIG_PORTUGAL = _clubs("benfica", "sl benfica", "porto", "fc porto", "sporting", "sporting cp",
                      "sporting lisbon", "sporting clube de portugal")
PORTUGAL = re.compile(r"\b(portug\w*|primeira liga|liga portugal|taca)\b")


def keep(event: dict, names: set[str] | None) -> bool:
    title, comp = norm(event.get("sport_title")), norm(event.get("competition_key"))
    teams = norm(f"{event.get('home_team', '')} {event.get('away_team', '')}")
    if EXCLUDE.search(title) or EXCLUDE.search(comp) or EXCLUDE.search(teams):
        return False
    if any(ESPORTS_PLAYER.search(event.get(k) or "") for k in ("home_team", "away_team")):
        return False
    if names is None:
        return True
    home, away = norm(event.get("home_team")), norm(event.get("away_team"))
    # "Championship" / "Premier League" are used by many countries and OddsRelay sometimes files a
    # Scottish Championship game under the English key, so these always need two English clubs.
    if re.search(r"\b(championship|premier league)\b", f"{title} {comp}") and "@top5" in names \
            and not FOREIGN.search(f"{title} {comp}"):
        if ENGLISH.search(home) and ENGLISH.search(away):
            return True
        if not re.search(r"\b(scot\w*|wales|welsh)\b", f"{title} {comp}"):
            return False
    if PORTUGAL.search(f"{title} {comp}") and names is not None and "@top10" not in names:
        # Primeira Liga (7 Dec 2026): only Benfica, Porto or Sporting games
        if not (title in names or comp in names) or not (BIG_PORTUGAL.search(home) or BIG_PORTUGAL.search(away)):
            return False
    if title in names or comp in names:
        return True
    for plain, (group, clubs) in AMBIGUOUS.items():
        if plain in (title, comp) and (f"@{group}" in names or plain in names):
            home, away = norm(event.get("home_team")), norm(event.get("away_team"))
            return bool(clubs.search(home) and clubs.search(away))
    if title in names or comp in names:
        return True
    if "@top5" not in names:
        return False
    home, away = norm(event.get("home_team")), norm(event.get("away_team"))
    both = f"{title} {comp}"
    if LOWER.search(both):
        return False  # lower divisions, and their cups (e.g. Coppa Italia Serie D), stay out
    for cup, country in CUPS.items():
        if re.search(rf"\b{cup}\b", both):
            if country == "england" and re.search(r"\b(scotland|scottish|wales|welsh|irish|northern)\b", both):
                return False
            # Ban-risk filter (Marco, 2 Dec 2026): a cup game counts only when at least one team
            # is in that country's top division; lower-league ties have thin markets.
            top = TOP_FLIGHT[country]
            return bool(top.search(home) or top.search(away))
    if FOREIGN.search(both):
        return False  # a competition named after another country or region
    if LOWER.search(both):
        return False  # lower divisions stay out
    if re.search(r"\b(cup|pokal|copa|coppa|coupe|beker|trophy|shield|friendl\w*|club friendlies)\b", both):
        return False  # other cups and friendlies stay out
    return any(c.search(home) and c.search(away) for c in TOP_COUNTRIES.values())


def is_nba(event: dict) -> bool:
    """The NBA only: no WNBA, G League, summer league or other basketball."""
    both = norm(f"{event.get('sport_title', '')} {event.get('competition_key', '')} {event.get('sport_key', '')}")
    if not re.search(r"\bnba\b", both):
        return False
    return not re.search(r"\b(wnba|women|g league|gleague|summer|preseason|pre season|all star)\b", both)


def wanted_competition(title: str | None, key: str | None, names: set[str] | None) -> bool:
    """Loose check on a competition alone (no teams), used to pick which competitions to ask
    OddsRelay for. It lets through anything that MIGHT be wanted (e.g. every 'Championship');
    keep() still checks the teams of each game afterwards."""
    if names is None:
        return True
    t, c = norm(title), norm(key)
    both = f"{t} {c}"
    if not both.strip() or EXCLUDE.search(both):
        return False
    if t in names or c in names:
        return True
    if "@top5" not in names:
        return any(n and not n.startswith("@") and n in both for n in names)
    if LOWER.search(both) or FOREIGN.search(both):
        return False
    if any(re.search(rf"\b{p}\b", both) for p in AMBIGUOUS):
        return True
    if any(re.search(rf"\b{cup}\b", both) for cup in CUPS):
        return True
    return any(n and not n.startswith("@") and len(n) > 4 and re.search(rf"\b{re.escape(n)}\b", both)
               for n in names)
