"""Which football competitions to scan.

LEAGUES in .env (or --leagues) picks a set: top5, top10 or all. You can also list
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
        "premier league", "england premier league", "english premier league", "epl",
        "england - premier league",
        # Spain
        "la liga", "laliga", "spain la liga", "spanish la liga", "spain primera division",
        "laliga ea sports", "la liga ea sports",
        # Italy (plain "serie a" left out on purpose: Brazil and Ecuador use it too)
        "italy serie a", "italian serie a", "serie a italy", "serie a enilive",
        # Germany
        "bundesliga", "germany bundesliga", "german bundesliga", "1 bundesliga",
        # France
        "ligue 1", "france ligue 1", "french ligue 1", "ligue 1 mcdonald s",
        # Europe
        "uefa champions league", "champions league",
        "uefa europa league", "europa league",
    ],
}
SETS["top10"] = SETS["top5"] + [
    "championship", "efl championship", "england championship", "english championship",
    "eredivisie", "netherlands eredivisie", "dutch eredivisie",
    "primeira liga", "portugal primeira liga", "liga portugal", "liga portugal betclic",
    "belgium pro league", "belgian pro league", "jupiler pro league", "pro league",
    "belgium first division a", "first division a",
    "scottish premiership", "scotland premiership", "premiership", "spfl premiership",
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
    return names


# Plain "serie a" is accepted only when a team is Italian (Brazil and Ecuador use the name too)
ITALIAN_CLUBS = re.compile(r"\b(atalanta|bologna|cagliari|como|cremonese|empoli|fiorentina|frosinone|genoa|"
                           r"inter|internazionale|juventus|lazio|lecce|milan|monza|napoli|parma|pisa|roma|"
                           r"salernitana|sampdoria|sassuolo|spezia|torino|udinese|venezia|verona|hellas)\b")


def keep(event: dict, names: set[str] | None) -> bool:
    title, comp = norm(event.get("sport_title")), norm(event.get("competition_key"))
    teams = norm(f"{event.get('home_team', '')} {event.get('away_team', '')}")
    if EXCLUDE.search(title) or EXCLUDE.search(comp) or EXCLUDE.search(teams):
        return False
    if names is None:
        return True
    if title in names or comp in names:
        return True
    if "italy serie a" in names and "serie a" in (title, comp) and ITALIAN_CLUBS.search(teams):
        return True
    return False
