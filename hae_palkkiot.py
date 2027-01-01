"""Hakee Cardano-stake-palkkiot ja tekee niistä vuosittaisen veroyhteenvedon.

Saantihetki on hetki, jolloin palkkio tulee nostettavaksi (spendable-epookin alku).
Verovuosi on tämän hetken kalenterivuosi Suomen aikavyöhykkeellä.
Euroarvo on Binance-pörssin ADA/EUR-parin sen UTC-vuorokauden päätöskurssi,
jonka sisällä saantihetki on. Puuttuva kurssi haetaan Krakenilta.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "asetukset.json"
OUTPUT_DIR = ROOT / "tuloste"

KOIOS = "https://api.koios.rest/api/v1"
BINANCE_KLINES = "https://api.binance.com/api/v3/klines"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC"

# Shelley-epookki 208 alkoi 2020-07-29 21:44:51 UTC. Yksi epookki kestää 5 vuorokautta.
# Koios vahvistaa saman kaavan (epookki 677 alkaa 1798667091).
SHELLEY_START = 1596059091
FIRST_SHELLEY_EPOCH = 208
EPOCH_LENGTH = 432000

LOVELACE = Decimal(1_000_000)
SENTTI = Decimal("0.01")
ADA_STEP = Decimal("0.000001")
RATE_STEP = Decimal("0.00000001")
UTC = timezone.utc

INCOME_LABELS = {
    "member": "delegoijan palkkio",
    "leader": "poolin pitäjän palkkio",
}
REFUND_TYPE = "pool_deposit_refund"


def helsinki_offset(moment: datetime) -> timedelta:
    """Suomen normaali- ja kesäaika ilman erillistä aikavyöhykepakettia.

    Kesäaika alkaa maaliskuun viimeisenä sunnuntaina klo 01:00 UTC ja päättyy
    lokakuun viimeisenä sunnuntaina klo 01:00 UTC.
    """
    if moment.tzinfo is None:
        raise ValueError("aika pitää olla UTC-aikaleima")
    moment = moment.astimezone(UTC)
    start = _last_sunday(moment.year, 3).replace(hour=1, tzinfo=UTC)
    end = _last_sunday(moment.year, 10).replace(hour=1, tzinfo=UTC)
    if start <= moment < end:
        return timedelta(hours=3)
    return timedelta(hours=2)


def helsinki_date(moment: datetime) -> date:
    return (moment.astimezone(UTC) + helsinki_offset(moment)).date()


def _last_sunday(year: int, month: int) -> datetime:
    if month == 12:
        cursor = datetime(year + 1, 1, 1)
    else:
        cursor = datetime(year, month + 1, 1)
    cursor -= timedelta(days=1)
    while cursor.weekday() != 6:
        cursor -= timedelta(days=1)
    return cursor


def check_timezone_rules() -> None:
    samples = (
        (datetime(2026, 7, 3, 21, 44, 51, tzinfo=UTC), date(2026, 7, 4)),
        (datetime(2026, 12, 30, 21, 44, 51, tzinfo=UTC), date(2026, 12, 30)),
        (datetime(2026, 3, 29, 0, 30, tzinfo=UTC), date(2026, 3, 29)),
        (datetime(2026, 10, 25, 0, 30, tzinfo=UTC), date(2026, 10, 25)),
    )
    for moment, expected in samples:
        got = helsinki_date(moment)
        if got != expected:
            raise RuntimeError(f"aikavyöhykevirhe: {moment.isoformat()} -> {got}, odotettiin {expected}")
    if helsinki_offset(datetime(2026, 7, 1, tzinfo=UTC)) != timedelta(hours=3):
        raise RuntimeError("kesäajan tarkistus epäonnistui")
    if helsinki_offset(datetime(2026, 1, 15, tzinfo=UTC)) != timedelta(hours=2):
        raise RuntimeError("normaaliajan tarkistus epäonnistui")


def epoch_start(epoch: int) -> datetime:
    seconds = SHELLEY_START + (epoch - FIRST_SHELLEY_EPOCH) * EPOCH_LENGTH
    return datetime.fromtimestamp(seconds, UTC)


def fetch_json(url: str, body: dict | None = None) -> object:
    payload = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json", "User-Agent": "ada-stake-verot"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    last_error = "tuntematon verkkovirhe"
    for attempt in range(3):
        request = urllib.request.Request(url, data=payload, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:300]
            last_error = f"HTTP {error.code} osoitteesta {url}: {detail}"
            if error.code < 500 and error.code != 429:
                break
        except urllib.error.URLError as error:
            last_error = f"yhteys epäonnistui ({url}): {error.reason}"
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_error)


def load_stake_address(explicit: str | None) -> str:
    if explicit:
        address = explicit.strip()
    else:
        if not SETTINGS.exists():
            raise RuntimeError(f"asetustiedosto puuttuu: {SETTINGS}")
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        address = str(settings.get("stake_address", "")).strip()
    if not address.startswith("stake1"):
        raise RuntimeError(f"stake-osoite ei näytä Cardano-osoitteelta: {address}")
    return address


def load_rewards(address: str) -> tuple[list[dict], dict]:
    rewards_payload = fetch_json(
        f"{KOIOS}/account_rewards",
        {"_stake_addresses": [address]},
    )
    info_payload = fetch_json(
        f"{KOIOS}/account_info",
        {"_stake_addresses": [address]},
    )
    if not isinstance(rewards_payload, list) or not rewards_payload:
        raise RuntimeError("Koios ei palauttanut palkkiohistoriaa tälle osoitteelle.")
    if not isinstance(info_payload, list) or not info_payload:
        raise RuntimeError("Koios ei palauttanut tilin tietoja.")
    row = rewards_payload[0]
    if row.get("stake_address") != address:
        raise RuntimeError("Koios palautti eri stake-osoitteen kuin pyydettiin.")
    rewards = row.get("rewards") or []
    if not isinstance(rewards, list):
        raise RuntimeError("Koios-palkkiovastauksen muoto oli odottamaton.")
    return rewards, info_payload[0]


def build_rows(raw_rewards: list[dict]) -> list[dict]:
    rows = []
    for item in raw_rewards:
        spendable_epoch = int(item["spendable_epoch"])
        received_at = epoch_start(spendable_epoch)
        reward_type = str(item.get("type") or "")
        ada = (Decimal(str(item["amount"])) / LOVELACE).quantize(ADA_STEP)
        rows.append(
            {
                "received_at": received_at,
                "received_date": helsinki_date(received_at),
                "year": helsinki_date(received_at).year,
                "earned_epoch": int(item["earned_epoch"]),
                "spendable_epoch": spendable_epoch,
                "type": reward_type,
                "type_label": INCOME_LABELS.get(
                    reward_type,
                    "poolitalletuksen palautus" if reward_type == REFUND_TYPE else reward_type,
                ),
                "is_income": reward_type != REFUND_TYPE,
                "ada": ada,
                "pool_id": str(item.get("pool_id") or ""),
                "rate": None,
                "euros": None,
                "rate_provisional": False,
                "rate_source": "",
            }
        )
    rows.sort(key=lambda row: (row["received_at"], row["earned_epoch"], row["type"]))
    return rows


def attach_rates(rows: list[dict]) -> str:
    income = [row for row in rows if row["is_income"]]
    if not income:
        return "kursseja ei haettu, koska tuloksi luettavia palkkioita ei ole"
    start = min(row["received_at"] for row in income)
    end = max(row["received_at"] for row in income)
    start_ms = int(start.timestamp()) * 1000 - 2 * 86_400_000
    end_ms = int(end.timestamp()) * 1000 + 2 * 86_400_000
    source_note = "Binance ADA/EUR, UTC-vuorokauden päätöskurssi"
    try:
        candles, provisional_days = fetch_binance_closes(start_ms, end_ms)
    except RuntimeError as error:
        print(f"Binance-kurssi ei saatavilla ({error}). Käytetään Krakenia.", file=sys.stderr)
        candles, provisional_days = fetch_kraken_closes()
        source_note = "Kraken ADA/EUR, UTC-vuorokauden päätöskurssi"
    missing = 0
    for row in income:
        day = int(row["received_at"].timestamp()) - (int(row["received_at"].timestamp()) % 86_400)
        rate = candles.get(day)
        source = source_note
        provisional = day in provisional_days
        if rate is None:
            earlier = [stamp for stamp in candles if stamp < day]
            if earlier and day - max(earlier) <= 3 * 86_400:
                day = max(earlier)
                rate = candles[day]
                source = source_note + ", edeltävä saatavilla oleva päivä"
                provisional = True
        if rate is None:
            missing += 1
            row["rate_source"] = "kurssi puuttuu"
            continue
        row["rate"] = rate.quantize(RATE_STEP)
        row["euros"] = (row["ada"] * rate).quantize(SENTTI, rounding=ROUND_HALF_UP)
        row["rate_provisional"] = provisional
        row["rate_source"] = source
    if missing:
        source_note += f" ({missing} palkkiolta puuttuu kurssi)"
    return source_note


def fetch_binance_closes(start_ms: int, end_ms: int) -> tuple[dict[int, Decimal], set[int]]:
    candles: dict[int, Decimal] = {}
    provisional: set[int] = set()
    cursor = start_ms
    now_ms = int(time.time() * 1000)
    while cursor <= end_ms:
        url = (
            f"{BINANCE_KLINES}?symbol=ADAEUR&interval=1d"
            f"&startTime={cursor}&endTime={end_ms}&limit=1000"
        )
        payload = fetch_json(url)
        if not isinstance(payload, list) or not payload:
            break
        for item in payload:
            open_ms = int(item[0])
            close_ms = int(item[6])
            candles[open_ms // 1000] = Decimal(str(item[4]))
            if close_ms >= now_ms:
                provisional.add(open_ms // 1000)
        next_cursor = int(payload[-1][0]) + 86_400_000
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(payload) < 1000:
            break
    if not candles:
        raise RuntimeError("Binance ei palauttanut ADA/EUR-kursseja")
    return candles, provisional


def fetch_kraken_closes() -> tuple[dict[int, Decimal], set[int]]:
    payload = fetch_json(f"{KRAKEN_OHLC}?pair=ADAEUR&interval=1440")
    if not isinstance(payload, dict) or payload.get("error"):
        raise RuntimeError(f"Kraken-virhe: {payload}")
    result = payload.get("result") or {}
    series = next((value for key, value in result.items() if key != "last"), None)
    if not series:
        raise RuntimeError("Kraken ei palauttanut ADA/EUR-kursseja")
    candles = {int(item[0]): Decimal(str(item[4])) for item in series}
    latest = max(candles)
    # Viimeinen päiväkynttilä voi olla vielä kesken.
    return candles, {latest}


def fi_number(value: Decimal | None, places: int) -> str:
    if value is None:
        return ""
    quantum = Decimal(1).scaleb(-places)
    return f"{value.quantize(quantum, rounding=ROUND_HALF_UP):.{places}f}".replace(".", ",")


def write_csv(path: Path, header: list[str], records: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(header)
        writer.writerows(records)


def annual_totals(rows: list[dict]) -> list[dict]:
    grouped: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        if row["is_income"]:
            grouped[row["year"]].append(row)
    totals = []
    for year in sorted(grouped):
        items = grouped[year]
        euros = [item["euros"] for item in items if item["euros"] is not None]
        totals.append(
            {
                "year": year,
                "count": len(items),
                "ada": sum((item["ada"] for item in items), Decimal(0)),
                "euros": sum(euros, Decimal(0)) if euros else None,
                "missing_rates": sum(1 for item in items if item["euros"] is None),
            }
        )
    return totals


def write_outputs(address: str, rows: list[dict], info: dict, rate_note: str, year_filter: int | None) -> list[Path]:
    selected = [row for row in rows if year_filter is None or row["year"] == year_filter]
    income = [row for row in selected if row["is_income"]]
    refunds = [row for row in selected if not row["is_income"]]
    totals = annual_totals(selected)
    suffix = f"-{year_filter}" if year_filter is not None else ""

    reward_path = OUTPUT_DIR / f"palkkiot{suffix}.csv"
    summary_path = OUTPUT_DIR / f"vuosiyhteenveto{suffix}.csv"
    text_path = OUTPUT_DIR / f"yhteenveto{suffix}.txt"

    write_csv(
        reward_path,
        [
            "saantipaiva",
            "saantihetki_utc",
            "verovuosi",
            "ansaittu_epookki",
            "nostettavissa_epookki",
            "tyyppi",
            "ada",
            "eur_kurssi",
            "eurot",
            "kurssi_alustava",
            "kurssilahde",
        ],
        [
            [
                row["received_date"].isoformat(),
                row["received_at"].strftime("%Y-%m-%d %H:%M:%S"),
                str(row["year"]),
                str(row["earned_epoch"]),
                str(row["spendable_epoch"]),
                row["type_label"],
                fi_number(row["ada"], 6),
                fi_number(row["rate"], 8),
                fi_number(row["euros"], 2),
                "kyllä" if row["rate_provisional"] else "ei",
                row["rate_source"],
            ]
            for row in income
        ],
    )
    write_csv(
        summary_path,
        ["verovuosi", "palkkioita", "ada_yhteensa", "eurot_yhteensa", "puuttuvia_kursseja"],
        [
            [
                str(item["year"]),
                str(item["count"]),
                fi_number(item["ada"], 6),
                fi_number(item["euros"], 2),
                str(item["missing_rates"]),
            ]
            for item in totals
        ],
    )

    history_lovelace = sum((int((row["ada"] * LOVELACE).to_integral_value()) for row in rows if row["is_income"]), 0)
    reported_lovelace = int(info.get("rewards") or 0)
    withdrawn = (Decimal(str(info.get("withdrawals") or "0")) / LOVELACE).quantize(ADA_STEP)
    available = (Decimal(str(info.get("rewards_available") or "0")) / LOVELACE).quantize(ADA_STEP)
    lines = [
        "ADA-stake-palkkiot verotietoja varten",
        "",
        f"Stake-osoite: {address}",
        f"Haettu: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M')}",
        "Palkkiolähde: Koios, Cardano-pääketjun julkinen tilikirja",
        f"Kurssi: {rate_note}",
        "Saantihetki: palkkio on nostettavissa spendable-epookin alussa.",
        "Verovuosi: saantihetken kalenterivuosi (Eurooppa/Helsinki).",
        "Eurot on pyöristetty senttiin palkkiokohtaisesti ja vuosittain summattu näistä senteistä.",
        "",
        "Tämä on aineisto ilmoittamista varten, ei veroneuvontaa.",
        "Verohallinto on pitänyt stake-palkkiota pääomatulona saantihetken käyvästä arvosta.",
        "Sama euroarvo on myöhemmän luovutuksen hankintameno.",
        "",
    ]
    if year_filter is not None:
        lines.append(f"Rajaus: vain verovuosi {year_filter}.")
        lines.append("")
    if not totals:
        lines.append("Tuloksi luettavia palkkioita ei löytynyt.")
    for item in totals:
        lines.extend(
            [
                f"Verovuosi {item['year']}",
                f"  Palkkioita: {item['count']}",
                f"  ADA yhteensä: {fi_number(item['ada'], 6)}",
                f"  Eurot yhteensä: {fi_number(item['euros'], 2) or 'ei voitu laskea'}",
                f"  Palkkioita ilman kurssia: {item['missing_rates']}",
                "",
            ]
        )
    lines.extend(
        [
            f"Palkkiohistorian summa: {fi_number(Decimal(history_lovelace) / LOVELACE, 6)} ADA",
            f"Koios-tilin rewards-kenttä: {fi_number(Decimal(reported_lovelace) / LOVELACE, 6)} ADA",
            f"Vielä nostamatta: {fi_number(available, 6)} ADA",
            f"Jo nostettu palkkioita: {fi_number(withdrawn, 6)} ADA",
        ]
    )
    if history_lovelace != reported_lovelace:
        lines.append("HUOM: historian summa ja tilin rewards-kenttä eroavat. Tarkista aineisto ennen ilmoittamista.")
    else:
        lines.append("Tarkistus: palkkiohistorian summa vastaa tilin rewards-kenttää.")
    if refunds:
        refund_ada = sum((row["ada"] for row in refunds), Decimal(0))
        lines.extend(
            [
                "",
                f"Poolitalletuksen palautuksia: {len(refunds)} kpl, {fi_number(refund_ada, 6)} ADA.",
                "Palautus ei ole mukana tuloyhteenvedossa.",
            ]
        )
    lines.extend(["", f"Palkkiot: {reward_path}", f"Vuosiyhteenveto: {summary_path}"])
    text_path.parent.mkdir(parents=True, exist_ok=True)
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [reward_path, summary_path, text_path]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Hae ADA-stake-palkkiot vuosittaista veroyhteenvetoa varten.")
    parser.add_argument("--stake-address", help="Korvaa asetukset.json-osoitteen tällä ajokerralla.")
    parser.add_argument("--vuosi", type=int, help="Kirjoita vain tämän verovuoden rivit.")
    return parser.parse_args()


def main() -> int:
    check_timezone_rules()
    args = parse_args()
    try:
        address = load_stake_address(args.stake_address)
        print(f"Haetaan palkkiot osoitteelle {address}")
        raw_rewards, info = load_rewards(address)
        rows = build_rows(raw_rewards)
        rate_note = attach_rates(rows)
        paths = write_outputs(address, rows, info, rate_note, args.vuosi)
    except (RuntimeError, KeyError, ValueError, json.JSONDecodeError) as error:
        print(f"Virhe: {error}", file=sys.stderr)
        return 1
    income_count = sum(1 for row in rows if row["is_income"] and (args.vuosi is None or row["year"] == args.vuosi))
    print(f"Palkkioita yhteenviedossa: {income_count}")
    for path in paths:
        print(path)
    print((OUTPUT_DIR / f"yhteenveto{('-' + str(args.vuosi)) if args.vuosi else ''}.txt").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
