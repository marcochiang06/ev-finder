# Pinnacle EV finder

## Quick start (about 10 minutes)
1. **Install Python 3.10 or newer** from https://www.python.org/downloads/
   (on Windows, tick "Add python.exe to PATH" during install).
2. **Download this folder** to your computer and unzip it.
3. **Get a free Odds API key**: sign up at https://the-odds-api.com, and the key is emailed to you.
4. **Add the key**: in this folder, copy `.env.example` to a new file named `.env`,
   open it in a text editor and replace `paste_your_key_here` with your key. Save.
5. **Run it**: Windows, double-click `run.bat`. Mac, open Terminal in this folder and run
   `./run.sh`. Results open in your browser and also print in the window.
6. **Set your bankroll**: add `--bankroll 2000` (your figure), e.g. `./run.sh --bankroll 2000`.

Each run uses about 3 of your 500 free monthly credits.


Pulls odds from The Odds API, removes Pinnacle's margin to get fair probabilities,
and lists soft-book prices with positive expected value, with a Kelly stake.

No dependencies beyond Python 3.10+ (pytest only for the tests).

## Phone scans (GitHub Actions, no Mac needed)

Scans can run on GitHub's computers, started from the GitHub app on your phone. They only run when you tap Run.

- **Scan**: GitHub app > ev-finder > Actions > Scan > Run workflow. Pick football or nba, optionally hours. Odds source defaults to The Odds API. The result (every +EV bet, best first, bankroll, credits left) arrives as an ntfy notification; tap it to open the run.
- **Timed scan** (automatic, The Odds API): football every 5 minutes while switched on, but only when a wanted game kicks off in the next 2 hours and some book still has no value bet today (both checks are free; it only fetches the books still open); NBA once at 22:00. Your phone only buzzes for new +EV bets. Paused 15 Dec 2026 to 15 Jan 2027 (`AUTO_PAUSE` in `.github/workflows/auto-scan.yml`), and skipped when fewer than 5,000 credits are left. Switched on/off when you say start/stop: Actions > Timed scan > ... > Enable / Disable workflow.
- **Bet log**: Actions > Bet log > Run workflow, paste the betlog command (e.g. `settle 52 --result win`, or `bankroll`). Several: separate with `;`.
- Keys live in repo Settings > Secrets and variables > Actions: `ODDSRELAY_API_KEY`, `ODDS_API_KEY`, `NTFY_TOPIC`. Never in files.
- `bets.csv` is now kept in the (private) repo so phone and Mac see the same bets. `betlog.py add/settle/edit` and `addbook.py` upload it automatically; the scan scripts download the latest first. `python3 gitsync.py` syncs by hand.
- `settings.env` is a copy of your `.env` without keys, so phone scans use the same books and limits.

## Setup
1. Get a key at https://the-odds-api.com (free tier = 500 credits/month).
2. Create a `.env` file next to `ev_finder.py` containing `ODDS_API_KEY=yourkey`
   (or export it). Don't paste it in chat or commit it.

## Odds source
**The Odds API** (default since 5 Dec 2026, key `ODDS_API_KEY` in `.env`). Football: one request per
wanted competition with games in the window (1X2; competitions with no games are free), then per kept
game the goals, corners, BTTS, double-chance and draw-no-bet markets (`ODDS_API_FOOTBALL_MARKETS`). Each run prints
the credits it used. `./run.sh --tokens` shows your balance for free. bet365, BallyBet, BetUK and Tote
are not on The Odds API, so they are skipped; Unibet UK is scanned. 11-20 bookies count as 2 regions,
so every request costs 2 credits per market.

**OddsRelay** is the fallback: `--provider oddsrelay` (or `PROVIDER=oddsrelay` in `.env`), needs
`ODDSRELAY_API_KEY`. Each call is priced first with `quote=true` (free), and a run stops before
spending more than `OR_MAX_TOKENS` tokens.

## Leagues
`LEAGUES=top5` (default): Premier League, La Liga, Serie A, Bundesliga, Ligue 1, plus the
Champions League, Europa League, Championship, Eredivisie, and the FA Cup, League Cup, Coppa Italia,
DFB-Pokal and Copa del Rey. A game also counts when both teams are clubs from one of these
countries, whatever the feed calls the competition. Each run prints the competitions it left out. `top10` adds Primeira Liga,
Belgian Pro League, Scottish Premiership and Conference League. `all` scans everything.
You can add names: `LEAGUES=top5,eredivisie`. Women's, youth (U17–U23), reserve and B-team
games are always skipped. `./run.sh --list-leagues` shows every competition in the feed
and which ones are kept.

Each bet is shown once, at its best book. Any other books with the same bet at +EV are
listed under "also".

## Run
    python ev_finder.py --sample sample_odds.json          # offline demo
    python ev_finder.py                                     # all upcoming games, default UK books
    python ev_finder.py --sports soccer_epl,basketball_nba --min-ev 2 --bankroll 2000 --csv bets.csv
    python ev_finder.py --devig worst --max-sharp-age 10    # conservative mode
    ./run.sh --sports football --day tomorrow --bankroll 1000  # top football leagues, tomorrow (UK time)
    ./run.sh --sports football --day tomorrow --list-markets   # which markets each bookie has (1 credit/game, 3 games)
    ./run.sh --sports football --day tomorrow --extra-markets  # + goals totals, corners, BTTS, double chance (per game)

Key options: `--books`, `--markets` (h2h,spreads,totals), `--devig`
(multiplicative | additive | power | shin | worst), `--min-ev`, `--bankroll`,
`--kelly-fraction` (default 0.25), `--max-kelly` (cap, % of bankroll),
`--min-odds/--max-odds`, `--max-sharp-age`.

## Keeping accounts alive (ban-risk settings)
- **Markets scanned:** 1X2, double chance, BTTS, goals over/under and corners over/under.
  Skipped: correct score, first-half, handicaps and player props (sharp tells, or Pinnacle
  doesn't price them).
- **Alternate lines:** goals within 1 goal of Pinnacle's main line (`ALT_GOALS_RANGE`) and
  corners within 2 (`ALT_CORNERS_RANGE`). `--all-lines` removes the limit.
- **Only x.5 lines.** Asian lines (2.0, 2.25, 2.75) are skipped as a sharp-bettor tell.
- **Edges over 6% are hidden** (`MAX_EV`).

## Older notes on account safety
- **Main lines only** by default: for handicaps and totals it only uses the line
  Pinnacle prices closest to evens. `--all-lines` turns alt lines back on.
- **Edges above 10% are hidden** (`--max-ev`). They are usually errors or stale
  prices, which get voided and get accounts reviewed.
- **Stakes rounded down** to multiples of 5 (`--round-to`), so they look like
  normal punter stakes, never 23.47.

## Doubles (`--doubles`, off by default)
    python ev_finder.py --doubles --bankroll 2000

Pairs +EV legs from **different games at the same bookie** into doubles. Edges
multiply (+3% and +3% is about +6.1%), and a double looks like a normal punter's bet.
- Each leg is used in only one double, best first, so the list can be placed as it is.
  `--reuse-legs` shows every pairing instead.
- Same-game pairs are never made: they're correlated, and books block them or
  price them through bet builder.
- Combined odds are kept between 2.5 and 12 (`--double-min-odds/--double-max-odds`).
- RED accounts are skipped. Stakes use the same quarter Kelly, 2% cap and rounding.
- A leg listed in a double is an alternative to betting it as a single. Don't do both.
- The fair price assumes the two games are independent.

## Bankroll and staking
- Set `BANKROLL=1000` in `.env`. Each run stakes from that **plus settled P/L in
  `bets.csv`**, so the bankroll updates as you settle bets. `--bankroll` overrides it once.
- Staking: 0.3 Kelly (`KELLY_FRACTION`), rounded to the nearest £5, minimum £5
  (`MIN_STAKE`), capped at 3% of bankroll (`MAX_STAKE_PCT`, £30 on £1,000).
  On £1,000: +2% at 2.40 → £5, +2% at 1.80 → £10, +3% at 2.00 → £10,
  +3% at 1.60 → £15, +5% at 1.80 → £20, +4% at 1.50 → £25, cap £30.
- Each bet on the results page has a **Copy log command** button. Paste it into Terminal
  in this folder after you place the bet. Settle it after the game:
  `python3 betlog.py settle 1 --result win` (or loss/void). Adding `--closing 2.00`
  (Pinnacle's no-vig closing odds) also records your CLV.
- `python3 betlog.py bankroll` (bankroll and P/L only, free) / `python3 betlog.py report` shows the bankroll, P/L and how each account looks.

## Weekly limits per account
Rolling 7 days, from `bets.csv`. Sky Bet, Unibet and William Hill get gentler treatment:
- Value bets per week: Paddy Power 5, the others 3 (`WEEKLY_EV_LIMITS` in `.env`), as in the strategy doc.
- £2 accas: about 1 per 3 value bets at Paddy Power, 1 per 2 at the others (`ACCAS_PER_EV`).
- `betlog.py report` shows each account's week and how many accas are due. Log an acca with
  `python3 betlog.py add --book skybet --kind mug --selection "acca" --odds 8 --stake 2`.
- When an account hits its limit, its bets show as FULL, greyed out and listed last.

## Bet log and account heat (`betlog.py`)
Log every bet, value or mug, and add Pinnacle's fair closing odds after kick-off:

    python betlog.py add --book skybet --selection Arsenal --odds 1.50 --stake 25 --fair 1.47
    python betlog.py add --book skybet --kind mug --selection "4-fold acca" --odds 12 --stake 5
    python betlog.py settle 1 --result win --closing 1.44
    python betlog.py report

Each account gets a heat score from 0 to 100, which sets its status: GREEN, AMBER or RED. The score is based on:
- average CLV (how much your price beat Pinnacle's fair close), which books watch most
- the share of your bets that are value bets (mug bets lower it)
- bets per day, ROI over the last 30 days, and stakes that aren't round numbers

`ev_finder.py` reads `bets.csv` automatically, shows each account's status, lists
bets at cooler accounts first, and can hide RED accounts with `--hide-red`.
The thresholds at the top of `betlog.py` are rough guesses to tune.

## Football markets (`--extra-markets`)
Uses the markets both Pinnacle and Paddy Power carry: 1X2, goals over/under, corners
over/under, both teams to score and double chance. Correct score and first-half markets are skipped.
- Paddy Power lists goal totals only as `alternate_totals`. They're matched to
  Pinnacle's main totals line at the same number (Over 2.5 vs Over 2.5).
- Double chance is priced from Pinnacle's devigged 1X2 (e.g. Home or Draw = P(home) + P(draw)),
  because its three outcomes overlap and can't be devigged directly.
- Cost: about 1 credit per league for 1X2, plus about 5 credits per game.

## How it works
- For each event, every Pinnacle market is grouped into complete markets
  (1X2 / moneyline; Over x + Under x; Home -x + Away +x) and devigged.
- A soft-book price is only compared to the *same line* at Pinnacle; alt lines
  Pinnacle doesn't price are skipped. Started games are skipped.
- EV% = fair_prob × odds − 1. Stake = fraction × full Kelly × bankroll, capped.
- `worst` takes the lowest fair probability any method gives, so a bet has to be
  +EV under every devig assumption.

## Assumptions to confirm (marked guesses)
- **Books:** default soft books are Paddy Power, Sky Bet and Unibet (`BOOKS` in `.env`).
  bet365, Midnite and BallyBet UK aren't on The Odds API. Ruled out: BetMGM, Coral,
  Ladbrokes, Midnite, bwin.
- **Freshness:** Pinnacle on The Odds API comes from its public site and can lag. Each
  bookie is scraped on its own schedule, so the two prices aren't from the same second.
  Every bet shows how many minutes apart the two prices were (⚠ over 5). Check
  Pinnacle's current price before you bet. `--max-sharp-age 10` skips old Pinnacle lines.
- Defaults: power devig, 0.3 Kelly with £5 min and 3% cap, EV from +2%
  (hide over 10%), odds 1.30–4.00 (`MAX_ODDS`), and above 2.50 a bet needs +3% EV (`LONG_ODDS`, `LONG_ODDS_MIN_EV`), stakes rounded to 5s. `betlog.py report` warns
  when cover bets go over 10% of an account's turnover.

## Quota
Each call costs markets × regions credits; Pinnacle + up to 9 books counts as one
region. `--sports upcoming` with 3 markets = 3 credits per run.

## Token balance (OddsRelay)
`./run.sh --tokens` shows how many tokens you have left and what the bookies' part of a scan
would cost right now. It is free and spends nothing. The end of every normal run also prints "Tokens left".

## Time window
By default a run only scans games kicking off in the next 6 hours (HOURS_AHEAD=6 in .env).
`--hours 6` widens it for one run, `--hours 0` removes the limit, and `--day tomorrow` scans all of tomorrow.

The first OddsRelay call reads the whole UK football board: it costs about the same (~185 tokens)
however few competitions you ask for, and asking by name can miss leagues. Pinnacle is then asked
only about games in your leagues, which is where the token saving is.

## NBA
`./nba.sh` (same as `./run.sh --nba`) scans the NBA instead of football: moneyline, point spread
and total points, including alternate lines within 3 points (spreads, `NBA_ALT_SPREAD_RANGE`)
and 5 points (totals, `NBA_ALT_TOTALS_RANGE`) of Pinnacle's main line. No player props. It looks 6 hours ahead (NBA_HOURS_AHEAD in .env),
so an evening run covers the whole night of tip-offs. NBA value bets count toward the same 1-per-bookie-per-day limit.
`./football.sh` is the football scan (same as `./run.sh`).
`./nba.sh --tokens` shows what a scan would cost without spending anything.

## Closing line value (CLV)

The timed scans save Pinnacle's fair (no-margin) price for each open value bet in the last
~12 minutes before its game kicks off (`closing_odds` in bets.csv, about 1-3 credits per bet,
Pinnacle only). CLV % = your odds / fair closing odds - 1. `python3 betlog.py bankroll` shows the
average and how many bets beat the close; `python3 betlog.py list` shows it per bet. By hand:
`python3 clv.py --lead 60`. Turn off with `AUTO_CLV: "0"` in auto-scan.yml.

For backtesting, the same capture writes `closing_lines.csv`, one row per bet: your odds,
the closing price at the book you bet with (`book_close`), Pinnacle's closing price and its
fair price, CLV % and how far your book's price moved (`book_move_pct`). Value bets plus
cover singles with a market the feed carries. Books not on The Odds API (bet365, BallyBet,
BetUK, Tote) show `not on feed` for book_close. Adding your book to the Pinnacle call costs
no extra credits.

Price moves after you bet: 10, 30, 60 and 120 minutes after you log a value bet (`MOVE_CHECKS`),
the timed scans save the price at your bookie and Pinnacle's price and fair price in
`price_moves.csv` (only before kick-off; ~1-2 credits each). Log bets with the scan's copy
button so `--pinn` (Pinnacle's price when you bet) is stored too. One report per bet:

    python3 betlog.py moves 145        # or no number: the last 10 value bets

### Day-by-day start times for timed scans
`start_times.csv` holds one row per day: `date,football,nba,nfl` (UK times), e.g. `2026-12-07,11:30,18:00,`.
Football timed scans run from that time until 8pm; NBA and NFL from that time until 3am. A cell can also be a range (`18:00-20:30`) or `off`. A day with no row
keeps the defaults (football from 9am, NBA and NFL any time). Edit it in the GitHub app or ask Claude.

### NFL
`./nfl.sh` (or Actions → Scan → nfl) scans the NFL: moneyline, spreads and totals, main lines plus alt
lines within 3 points of Pinnacle's (NFL_ALT_SPREAD_RANGE / NFL_ALT_TOTALS_RANGE). Same rules as NBA:
shares the daily value-bet limit per book. Timed scans include it in the same run (AUTO_SPORTS), with
its own page (ev_bets_nfl.html). Needs The Odds API.

### Leagues added 7 Dec 2026
The default set (LEAGUES=top5) now also has the Scottish Premiership, the Conference League and
Portugal's Primeira Liga, but for Portugal only games with Benfica, Porto or Sporting.

### Value bets per book per day (8 Dec 2026)
2 a day at Paddy Power, Sky Bet, William Hill, Betfair Sportsbook, Unibet and BoyleSports (Virgin Bet back to 1, 8 Dec);
1 at every other book. Shared across football, NBA and NFL. A book drops out of scans only once it
hits its limit. Change with DAILY_EV_LIMITS (e.g. `paddypower:1`) in settings.env/.env.
