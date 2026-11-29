from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import escape
from threading import Lock
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import streamlit as st


ESI_ROOT = "https://esi.evetech.net/latest"
ZKB_ROOT = "https://zkillboard.com/api"
USER_AGENT = "EveIntelBot/0.1 (+https://eve-local-intel.streamlit.app/)"
MAX_PILOTS = 10
MAX_ASSOCIATE_GANG_SIZE = 20
KILL_PAGE_SIZE = 200
MAX_KILL_PAGES_PER_MONTH = 100
ZKB_MIN_REQUEST_INTERVAL = 0.25
_zkb_request_lock = Lock()
_last_zkb_request_time = 0.0

# zKillboard killmail records use ESI type IDs and inventory flags. High-slot
# flags 27–34 identify modules fitted to a ship (rather than carried in cargo).
COVERT_CYNO_MODULE_ID = 28646
INDUSTRIAL_CYNO_MODULE_ID = 52694
STANDARD_CYNO_MODULE_ID = 21096
CYNO_MODULES = {
    COVERT_CYNO_MODULE_ID: "Covert Cynosural Field Generator",
    INDUSTRIAL_CYNO_MODULE_ID: "Industrial Cynosural Field Generator",
    STANDARD_CYNO_MODULE_ID: "Cynosural Field Generator",
}
HIGH_SLOT_FLAGS = set(range(27, 35))

st.set_page_config(page_title="EVE Intel", page_icon="◈", layout="wide")

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Mono:wght@400;500&family=DM+Sans:wght@400;500;600;700&display=swap');
    :root { --ink:#e8edf5; --muted:#98a6ba; --line:#29384b; --panel:#101c2b; --bg:#09111d; --teal:#53d6c2; }
    .stApp { background: radial-gradient(ellipse at 10% 0%, #14283a 0%, #09111d 48%); color:var(--ink); }
    html, body, [class*="css"] { font-family:'DM Sans',sans-serif; }
    .block-container { width:96vw; max-width:2200px; padding-top:1.15rem; padding-bottom:.8rem; }
    header[data-testid="stHeader"] { background:transparent !important; }
    h1,h2,h3 { color:var(--ink); letter-spacing:-.035em; }
    .eyebrow { font-family:'DM Mono',monospace; color:var(--teal); font-size:.73rem; letter-spacing:.16em; text-transform:uppercase; }
    .hero-title { font-size:2.15rem; line-height:1; font-weight:700; margin:.25rem 0 .35rem; }
    .hero-copy { color:var(--muted); font-size:.92rem; max-width:900px; margin-bottom:.55rem; }
    .panel { background:rgba(16,28,43,.88); border:1px solid var(--line); border-radius:16px; padding:1.2rem 1.35rem; }
    .pilot-card { background:linear-gradient(145deg,rgba(20,36,53,.98),rgba(13,24,37,.98)); border:1px solid #2a3e53; border-radius:17px; padding:1.25rem 1.35rem; margin:.75rem 0 1.05rem; box-shadow:0 14px 35px rgba(0,0,0,.16); }
    .pilot-name { font-size:1.55rem; font-weight:700; letter-spacing:-.03em; margin:0; }
    .pilot-meta { color:var(--muted); font-size:.88rem; margin-top:.25rem; }
    .badge { display:inline-block; padding:.34rem .62rem; border-radius:99px; font-family:'DM Mono',monospace; font-size:.72rem; margin-top:.55rem; }
    .green { color:#7ce6bd; background:#12382f; border:1px solid #205746; }
    .amber { color:#ffd087; background:#3d2e17; border:1px solid #5a4322; }
    .red { color:#ff9b9b; background:#3e2028; border:1px solid #63303c; }
    .blue { color:#b9e7ff; background:#14334a; border:1px solid #2e6d91; }
    .metric-label { color:var(--muted); font-size:.76rem; text-transform:uppercase; letter-spacing:.1em; }
    .metric-value { font-size:1.34rem; font-weight:700; margin-top:.12rem; }
    .small-note { color:var(--muted); font-size:.83rem; }
    a { color:var(--teal) !important; }
    [data-testid="stMetric"] { background:#0c1724; border:1px solid var(--line); border-radius:12px; padding:.7rem .85rem; }
    [data-testid="stMetricLabel"] { color:var(--muted); }
    div.stButton > button[kind="primary"] { background:var(--teal); border:0; color:#07121a; font-weight:700; border-radius:10px; padding:.62rem 1rem; }
    div.stButton > button[kind="primary"]:hover { background:#7ce6d5; color:#07121a; }
    div[data-baseweb="textarea"] textarea { background:#0c1724; color:var(--ink); border-color:var(--line); }
    hr { border-color:var(--line); }
    div[data-testid="stVerticalBlock"] { gap:.55rem; }
    @media (max-height:900px) {
        .block-container { padding-top:.65rem; padding-bottom:.35rem; }
        .hero-title { font-size:1.85rem; margin:.15rem 0 .25rem; }
        .hero-copy { font-size:.84rem; margin-bottom:.25rem; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_json(url: str, *, method: str = "GET", payload: Any = None) -> Any:
    global _last_zkb_request_time
    import json

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    for attempt in range(3):
        if url.startswith(ZKB_ROOT):
            # Keep request starts spaced out even when independent lookups run
            # concurrently. This avoids bursts while overlapping network wait.
            with _zkb_request_lock:
                now = time.monotonic()
                wait = ZKB_MIN_REQUEST_INTERVAL - (now - _last_zkb_request_time)
                if wait > 0:
                    time.sleep(wait)
                _last_zkb_request_time = time.monotonic()
        try:
            with urlopen(request, timeout=20) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 429 and attempt < 2 and url.startswith(ZKB_ROOT):
                try:
                    retry_after = float(exc.headers.get("Retry-After", "1"))
                except (TypeError, ValueError):
                    retry_after = 1.0
                time.sleep(max(1.0, min(retry_after, 30.0)))
                continue
            raise RuntimeError(f"API returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError("Could not reach the EVE or zKillboard API") from exc
    raise RuntimeError("zKillboard is rate-limiting requests; please try again shortly")


@st.cache_data(ttl=43200, show_spinner=False)
def resolve_characters(names: tuple[str, ...]) -> dict[str, list[dict[str, Any]]]:
    # ESI's public /search endpoint was removed. /universe/ids resolves names
    # to IDs and is documented to return exact matches only. Keep the equality
    # check as a second guard against accepting anything but the pasted name.
    resolved = get_json(
        f"{ESI_ROOT}/universe/ids/",
        method="POST",
        payload=list(names),
    )
    matches = {name: [] for name in names}
    for row in resolved.get("characters", []):
        exact_name = row.get("name")
        if exact_name in matches:
            matches[exact_name].append(row)
    return matches


@st.cache_data(ttl=3600, show_spinner=False)
def get_kill_page(character_id: int, side: str, year: int, month: int, page: int) -> list[dict[str, Any]]:
    url = f"{ZKB_ROOT}/{side}/characterID/{character_id}/year/{year}/month/{month}/page/{page}/"
    rows = get_json(url)
    return rows if isinstance(rows, list) else []


@st.cache_data(ttl=600, show_spinner=False)
def get_related_battle(system_id: int, report_time: str) -> dict[str, Any]:
    """Fetch zKillboard's related-battle grouping for a system and UTC hour."""
    data = get_json(f"{ZKB_ROOT}/related/{system_id}/{report_time}/")
    return data if isinstance(data, dict) else {}


def related_report_key(killmail: dict[str, Any]) -> tuple[int, str] | None:
    """Return the cache key for the related report containing this killmail."""
    system_id = killmail.get("solar_system_id")
    timestamp = killmail.get("killmail_time")
    if not system_id or not timestamp:
        return None
    try:
        kill_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        return int(system_id), kill_time.strftime("%Y%m%d%H00")
    except (TypeError, ValueError):
        return None


def related_report_participant_audit(
    report: dict[str, Any], attacker_ids: set[int]
) -> dict[str, Any]:
    """Count the Related-report team matching this killmail's attackers."""
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    team_values: dict[str, list[Any]] = {"teamA": [], "teamB": []}
    team_ids: dict[str, set[int]] = {"teamA": set(), "teamB": set()}
    ignored_entries: list[dict[str, Any]] = []

    for side in ("teamA", "teamB"):
        side_data = summary.get(side)
        entries = side_data.get("list", []) if isinstance(side_data, dict) else []
        if not isinstance(entries, list):
            entries = []
        for index, entry in enumerate(entries):
            raw_id = entry.get("characterID") if isinstance(entry, dict) else None
            team_values[side].append(raw_id)
            try:
                character_id = int(raw_id)
            except (TypeError, ValueError):
                ignored_entries.append({"team": side, "index": index, "characterID": raw_id})
                continue
            if character_id <= 0:
                ignored_entries.append({"team": side, "index": index, "characterID": raw_id})
                continue
            team_ids[side].add(character_id)

    excluded = summary.get("excluded", [])
    if not isinstance(excluded, list):
        excluded = []
    excluded_values = [
        entry.get("characterID") if isinstance(entry, dict) else None
        for entry in excluded
    ]
    complete = report.get("complete") is True
    attacker_ids = {int(value) for value in attacker_ids if int(value) > 0}
    overlaps = {
        side: len(team_ids[side] & attacker_ids)
        for side in ("teamA", "teamB")
    }
    counted_team = None
    if complete and attacker_ids and max(overlaps.values(), default=0) > 0:
        highest_overlap = max(overlaps.values())
        matching_sides = [side for side, overlap in overlaps.items() if overlap == highest_overlap]
        if len(matching_sides) == 1:
            counted_team = matching_sides[0]
    counted_ids = sorted(team_ids[counted_team]) if counted_team else []
    return {
        "complete": complete,
        "teamA_character_ids_raw": team_values["teamA"],
        "teamB_character_ids_raw": team_values["teamB"],
        "teamA_unique_ids": sorted(team_ids["teamA"]),
        "teamB_unique_ids": sorted(team_ids["teamB"]),
        "killmail_attacker_character_ids": sorted(attacker_ids),
        "attacker_overlap_by_team": overlaps,
        "counted_team": counted_team,
        "counted_unique_character_ids": counted_ids,
        "excluded_character_ids_not_counted": excluded_values,
        "ignored_team_entries": ignored_entries,
        "participant_count": len(counted_ids) if counted_ids else None,
    }


def get_kills(character_id: int, lookback_days: int, side: str = "kills") -> list[dict[str, Any]]:
    """Fetch every available page in each calendar month touched by the window."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=lookback_days)
    months: list[tuple[int, int]] = []
    cursor = datetime(cutoff.year, cutoff.month, 1, tzinfo=timezone.utc)
    while cursor <= now:
        months.append((cursor.year, cursor.month))
        cursor = datetime(cursor.year + (cursor.month == 12), (cursor.month % 12) + 1, 1, tzinfo=timezone.utc)

    collected: dict[int, dict[str, Any]] = {}
    for year, month in months:
        for page in range(1, MAX_KILL_PAGES_PER_MONTH + 1):
            rows = get_kill_page(character_id, side, year, month, page)
            if not rows:
                break
            oldest_on_page: datetime | None = None
            for row in rows:
                timestamp = row.get("killmail_time")
                if not timestamp:
                    continue
                try:
                    kill_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                except ValueError:
                    continue
                oldest_on_page = kill_time if oldest_on_page is None else min(oldest_on_page, kill_time)
                if cutoff <= kill_time <= now:
                    collected[int(row["killmail_id"])] = row
            # The API returns newest first; later pages in this month are older.
            if oldest_on_page is not None and oldest_on_page < cutoff:
                break
            if len(rows) < KILL_PAGE_SIZE:
                break
            # get_json spaces zKillboard request starts, including concurrent calls.
    return sorted(collected.values(), key=lambda row: row.get("killmail_time", ""), reverse=True)


@st.cache_data(ttl=86400, show_spinner=False)
def get_names(character_ids: tuple[int, ...]) -> dict[int, str]:
    if not character_ids:
        return {}
    result: dict[int, str] = {}
    ids = list(character_ids)
    for start in range(0, len(ids), 900):
        rows = get_json(f"{ESI_ROOT}/universe/names/", method="POST", payload=ids[start:start + 900])
        for row in rows:
            result[int(row["id"])] = row["name"]
    return result


def parse_names(raw: str) -> list[str]:
    names: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        # One copied character name per line. Keep punctuation (including
        # apostrophes) untouched; only surrounding whitespace is formatting.
        candidate = line
        if candidate and candidate not in names:
            names.append(candidate)
    return names[:MAX_PILOTS]


def classify_kill_share(kills: int, losses: int) -> tuple[float | None, str, str]:
    """Return count-based kill share, its plain-language band, and badge color."""
    total = kills + losses
    if total == 0:
        return None, "No data", "amber"
    share = kills / total
    if share < 0.20:
        return share, "Mostly Harmless", "green"
    if share < 0.40:
        return share, "Low Threat", "green"
    if share < 0.60:
        return share, "Dangerous", "amber"
    if share < 0.80:
        return share, "Very Dangerous", "red"
    return share, "Deadly", "red"


def analyze(character_id: int, name: str, lookback_days: int) -> dict[str, Any]:
    # These histories are independent; overlap their network wait while the
    # shared zKillboard request pacer keeps traffic polite.
    with ThreadPoolExecutor(max_workers=2) as pool:
        kills_future = pool.submit(get_kills, character_id, lookback_days)
        losses_future = pool.submit(get_kills, character_id, lookback_days, "losses")
        kills = kills_future.result()
        losses = losses_future.result()
    relevant = []
    for km in kills:
        attacker_ids = {
            int(a["character_id"])
            for a in km.get("attackers", [])
            if a.get("character_id") is not None
        }
        if character_id in attacker_ids:
            relevant.append((km, attacker_ids - {character_id}))
    pilot_losses = [
        km for km in losses
        if int(km.get("victim", {}).get("character_id") or 0) == character_id
    ]
    kill_share, kill_rating, kill_rating_class = classify_kill_share(len(relevant), len(pilot_losses))

    engagement_sizes: dict[int, int | None] = {}
    related_key_by_kill_id: dict[int, tuple[int, str]] = {}
    attackers_by_kill_id: dict[int, set[int]] = {}
    related_keys: set[tuple[int, str]] = set()
    for km in [item[0] for item in relevant] + pilot_losses:
        kill_id = int(km.get("killmail_id") or 0)
        attackers = km.get("attackers")
        if not isinstance(attackers, list) or not attackers:
            engagement_sizes[kill_id] = None
            continue
        attacker_character_ids: set[int] = set()
        for attacker in attackers:
            try:
                attacker_id = int(attacker.get("character_id"))
            except (TypeError, ValueError, AttributeError):
                continue
            if attacker_id > 0:
                attacker_character_ids.add(attacker_id)
        if len(attacker_character_ids) > MAX_ASSOCIATE_GANG_SIZE:
            engagement_sizes[kill_id] = len(attacker_character_ids)
            continue
        query_key = related_report_key(km)
        if query_key is None:
            engagement_sizes[kill_id] = None
            continue
        related_key_by_kill_id[kill_id] = query_key
        attackers_by_kill_id[kill_id] = attacker_character_ids
        related_keys.add(query_key)

    # Many mails in one system/hour share the same report; fetch each report
    # once, with modest concurrency to overlap latency without request bursts.
    related_reports: dict[tuple[int, str], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = {key: pool.submit(get_related_battle, *key) for key in related_keys}
        for key, future in pending.items():
            try:
                related_reports[key] = future.result()
            except Exception:
                related_reports[key] = {}
    related_audits_by_kill_id: dict[int, dict[str, Any]] = {}
    for kill_id, query_key in related_key_by_kill_id.items():
        audit = related_report_participant_audit(
            related_reports.get(query_key, {}),
            attackers_by_kill_id.get(kill_id, set()),
        )
        related_audits_by_kill_id[kill_id] = audit
        engagement_sizes[kill_id] = audit["participant_count"]

    def participants_for(killmail: dict[str, Any]) -> int | None:
        kill_id = int(killmail.get("killmail_id") or 0)
        return engagement_sizes.get(kill_id)

    # Use the same complete Related-report size used by the associate and ship
    # filters. Large fleet fights and incomplete reports don't enter this mean.
    gang_sizes = [
        participant_count
        for km, _ in relevant
        if (participant_count := participants_for(km)) is not None
        and participant_count <= MAX_ASSOCIATE_GANG_SIZE
    ]
    average_gang_size = sum(gang_sizes) / len(gang_sizes) if gang_sizes else None

    solo_count = sum(1 for km, _ in relevant if km.get("zkb", {}).get("solo") is True)
    solo_rate = solo_count / len(relevant) if relevant else None
    associate_counts: Counter[int] = Counter()
    associate_kill_count = 0
    for km, others in relevant:
        # Keep only small-gang killmails so large fleet fights don't dominate
        # the known-associates list.
        participant_count = participants_for(km)
        if participant_count is not None and participant_count <= MAX_ASSOCIATE_GANG_SIZE:
            associate_counts.update(others)
            associate_kill_count += 1
    top_ids = [cid for cid, _ in associate_counts.most_common(6)]
    ship_usage: Counter[int] = Counter()
    ship_usage_evidence: list[dict[str, Any]] = []
    kill_ship_ids: dict[int, set[int]] = {}
    pilot_kill_ship_ids: dict[int, set[int]] = {}
    for km, _ in relevant:
        participating_ships = set()
        pilot_ships = set()
        participant_count = participants_for(km)
        small_gang = participant_count is not None and participant_count <= MAX_ASSOCIATE_GANG_SIZE
        for attacker in km.get("attackers", []):
            type_id = attacker.get("ship_type_id")
            if type_id:
                participating_ships.add(int(type_id))
            if int(attacker.get("character_id") or 0) == character_id and type_id:
                pilot_ships.add(int(type_id))
            if small_gang and int(attacker.get("character_id") or 0) == character_id and type_id:
                ship_usage[int(type_id)] += 1
                kill_id = int(km["killmail_id"])
                query_key = related_key_by_kill_id.get(kill_id)
                ship_usage_evidence.append({
                    "ship_id": int(type_id),
                    "killmail_id": kill_id,
                    "time": km.get("killmail_time", ""),
                    "activity": "Kill",
                    "related_participants": participant_count,
                    "related_key": query_key,
                    "related_audit": related_audits_by_kill_id.get(kill_id),
                })
        kill_ship_ids[int(km.get("killmail_id", 0))] = participating_ships
        pilot_kill_ship_ids[int(km.get("killmail_id", 0))] = pilot_ships
    for km in pilot_losses:
        victim = km.get("victim", {})
        participant_count = participants_for(km)
        if (participant_count is not None and participant_count <= MAX_ASSOCIATE_GANG_SIZE
            and int(victim.get("character_id") or 0) == character_id
            and victim.get("ship_type_id")):
            type_id = int(victim["ship_type_id"])
            ship_usage[type_id] += 1
            kill_id = int(km["killmail_id"])
            query_key = related_key_by_kill_id.get(kill_id)
            ship_usage_evidence.append({
                "ship_id": type_id,
                "killmail_id": kill_id,
                "time": km.get("killmail_time", ""),
                "activity": "Loss",
                "related_participants": participant_count,
                "related_key": query_key,
                "related_audit": related_audits_by_kill_id.get(kill_id),
            })

    # Lossmail fittings provide a direct cyno-capability clue. Only count a
    # module when the killmail says it occupied a high slot; cargo is ignored.
    recent_cyno_losses: list[dict[str, Any]] = []
    cyno_loss_count = 0
    cyno_ship_ids: set[int] = set()
    for km in pilot_losses:
        victim = km.get("victim", {})
        if int(victim.get("character_id") or 0) != character_id:
            continue
        fitted_modules: set[str] = set()
        for item in victim.get("items", []):
            try:
                type_id = int(item.get("item_type_id") or 0)
                flag = int(item.get("flag") or 0)
            except (TypeError, ValueError, AttributeError):
                continue
            if type_id in CYNO_MODULES and flag in HIGH_SLOT_FLAGS:
                fitted_modules.add(CYNO_MODULES[type_id])
        if not fitted_modules:
            continue
        cyno_loss_count += 1
        ship_id = victim.get("ship_type_id")
        if ship_id:
            cyno_ship_ids.add(int(ship_id))
        if len(recent_cyno_losses) < 5:
            recent_cyno_losses.append({
                "time": km.get("killmail_time", ""),
                "id": km.get("killmail_id"),
                "ship_id": int(ship_id) if ship_id else None,
                "modules": sorted(fitted_modules),
            })

    pilot_loss_ship_ids = {
        int(km["victim"]["ship_type_id"])
        for km in pilot_losses
        if km.get("victim", {}).get("ship_type_id")
    }
    related_ids: set[int] = set(top_ids) | set(ship_usage.keys()) | cyno_ship_ids | pilot_loss_ship_ids
    for km, _ in relevant[:5]:
        victim_ship = km.get("victim", {}).get("ship_type_id")
        system_id = km.get("solar_system_id")
        if victim_ship:
            related_ids.add(int(victim_ship))
        if system_id:
            related_ids.add(int(system_id))
    # Include ship types from all relevant kills for the covert/BLOPS signal.
    for ship_ids in kill_ship_ids.values():
        related_ids.update(ship_ids)
    display_names = get_names(tuple(sorted(related_ids)))

    for item in recent_cyno_losses:
        ship_id = item["ship_id"]
        item["ship"] = display_names.get(ship_id, f"Ship type {ship_id}") if ship_id else "Ship unknown"

    recent = []
    for km, _ in relevant[:5]:
        victim = km.get("victim", {})
        recent.append({
            "time": km.get("killmail_time", ""),
            "ship": display_names.get(int(victim["ship_type_id"]), f"Ship type {victim['ship_type_id']}") if victim.get("ship_type_id") else "Ship unknown",
            "system": display_names.get(int(km["solar_system_id"]), f"System {km['solar_system_id']}") if km.get("solar_system_id") else "System unknown",
            "solo": km.get("zkb", {}).get("solo") is True,
            "value": km.get("zkb", {}).get("totalValue"),
            "id": km.get("killmail_id"),
        })

    black_ops_hulls = {"marshal", "panther", "redeemer", "sin", "widow"}
    bomber_hulls = {"hound", "manticore", "nemesis", "purifier"}
    force_recon_hulls = {"arazu", "falcon", "pilgrim", "rapier", "etana"}
    recent_blops = []
    blops_kill_count = 0
    blops_loss_count = 0
    possible_covert_count = 0
    ship_name_lookup = {value.casefold(): value for value in display_names.values()}
    blops_events: list[dict[str, Any]] = []
    for km, _ in relevant:
        ship_ids = kill_ship_ids.get(int(km.get("killmail_id", 0)), set())
        ship_names = {display_names.get(type_id, "").casefold() for type_id in ship_ids}
        own_ship_names = {
            display_names.get(type_id, "").casefold()
            for type_id in pilot_kill_ship_ids.get(int(km.get("killmail_id", 0)), set())
        }
        bombers = sorted(ship_names & bomber_hulls)
        recons = sorted(ship_names & force_recon_hulls)
        own_blops_hulls = sorted(own_ship_names & black_ops_hulls)
        if own_blops_hulls:
            blops_kill_count += 1
            blops_events.append({
                "time": km.get("killmail_time", ""),
                "id": km.get("killmail_id"),
                "activity": "Kill",
                "ships": [ship_name_lookup.get(ship, ship.title()) for ship in own_blops_hulls],
            })
        if bombers and recons:
            possible_covert_count += 1

    for km in pilot_losses:
        ship_id = km.get("victim", {}).get("ship_type_id")
        ship_name = display_names.get(int(ship_id), "").casefold() if ship_id else ""
        if ship_name in black_ops_hulls:
            blops_loss_count += 1
            blops_events.append({
                "time": km.get("killmail_time", ""),
                "id": km.get("killmail_id"),
                "activity": "Loss",
                "ships": [display_names.get(int(ship_id), ship_name.title())],
            })
    recent_blops = sorted(blops_events, key=lambda item: item["time"], reverse=True)[:5]

    top_ships = [
        (type_id, display_names.get(type_id, f"Ship type {type_id}"), count)
        for type_id, count in ship_usage.most_common(5)
    ]

    if len(relevant) < 3:
        pattern, confidence = "Not enough data", "Low confidence"
    elif solo_rate >= 0.65:
        pattern = "Often solo"
        confidence = "Moderate confidence" if len(relevant) >= 10 else "Low confidence"
    elif solo_rate <= 0.25:
        pattern = "Usually with others"
        confidence = "Moderate confidence" if len(relevant) >= 10 else "Low confidence"
    else:
        pattern, confidence = "Mixed / situational", "Moderate confidence" if len(relevant) >= 10 else "Low confidence"

    recent_solo = sum(1 for item in recent if item["solo"])
    if len(relevant) < 3:
        danger, danger_class, reasons = "Unknown", "amber", "Too few recent killmails to assess solo threat."
    elif solo_count >= 5 and solo_rate >= 0.4:
        danger, danger_class = "High", "red"
        reasons = f"{solo_count} solo kills among {len(relevant)} attacker killmails in this time window."
    elif solo_count >= 2 and solo_rate >= 0.25:
        danger, danger_class = "Elevated", "amber"
        reasons = f"{solo_count} solo kills among {len(relevant)} attacker killmails in this time window."
    else:
        danger, danger_class = "No strong solo signal", "green"
        reasons = "Few solo kills in the available recent sample; this does not establish that they are harmless."

    return {
        "name": name,
        "id": character_id,
        "lookback_days": lookback_days,
        "kills": relevant,
        "average_gang_size": average_gang_size,
        "average_gang_kill_count": len(gang_sizes),
        "loss_count": len(pilot_losses),
        "kill_share": kill_share,
        "kill_rating": kill_rating,
        "kill_rating_class": kill_rating_class,
        "solo_count": solo_count,
        "solo_rate": solo_rate,
        "pattern": pattern,
        "confidence": confidence,
        "danger": danger,
        "danger_class": danger_class,
        "danger_reason": reasons,
        "associates": [(cid, display_names.get(cid, f"Character {cid}"), count) for cid, count in associate_counts.most_common(6)],
        "associate_kill_count": associate_kill_count,
        "recent": recent,
        "recent_solo": recent_solo,
        "top_ships": top_ships,
        "ship_usage_evidence": ship_usage_evidence,
        "blops_kill_count": blops_kill_count,
        "blops_loss_count": blops_loss_count,
        "possible_covert_count": possible_covert_count,
        "recent_blops": recent_blops,
        "cyno_loss_count": cyno_loss_count,
        "recent_cyno_losses": recent_cyno_losses,
    }


def analyze_many(pilots: list[tuple[str, int]], lookback_days: int) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Analyze a small batch concurrently while preserving input order."""
    results: list[dict[str, Any]] = []
    failures: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [
            (name, pool.submit(analyze, character_id, name, lookback_days))
            for name, character_id in pilots
        ]
        for name, future in pending:
            try:
                results.append(future.result())
            except Exception as exc:
                failures[name] = str(exc)
    return results, failures


st.markdown('<div class="eyebrow">EVE ONLINE · LOCAL INTEL</div>', unsafe_allow_html=True)
st.markdown('<div class="hero-title">Know who just landed.</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="hero-copy">Paste pilot names from local chat. Get a quick read on their recent solo activity, familiar wingmates, and potential threat.</div>',
    unsafe_allow_html=True,
)

with st.container(border=True):
    input_col, history_col, action_col = st.columns([2.3, 1, .8])
    with input_col:
        st.markdown("#### Paste pilot names")
        pasted = st.text_area(
            "Pilot names",
            placeholder="One name per line",
            height=88,
            label_visibility="collapsed",
        )
        st.caption("Up to 10 names · one exact name per line")
    with history_col:
        st.markdown("#### History window")
        lookback_label = st.selectbox(
            "Killboard history window",
            ["Last 30 days", "Last 90 days", "Last 180 days", "Last 365 days"],
            index=1,
            label_visibility="collapsed",
            help="Uses all available character killmails inside this time window, paged by calendar month.",
        )
        lookback_days = {"Last 30 days": 30, "Last 90 days": 90, "Last 180 days": 180, "Last 365 days": 365}[lookback_label]
        st.caption("90 days by default")
    with action_col:
        st.markdown("#### Scan")
        go = st.button("Scan pilots", type="primary", use_container_width=True)

if go:
    names = parse_names(pasted)
    st.session_state.pop("intel_results", None)
    st.session_state.pop("name_choices", None)
    if not names:
        st.warning("Paste at least one pilot name to start.")
    else:
        with st.spinner("Resolving names against EVE…"):
            choices: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
            failures: dict[str, str] = {}
            try:
                choices = resolve_characters(tuple(names))
            except Exception as exc:
                failures = {name: str(exc) for name in names}
        st.session_state["name_choices"] = choices
        st.session_state["lookup_failures"] = failures

        # For exact, unambiguous names, complete the lookup from the first click.
        if not any(len(matches) > 1 for matches in choices.values()):
            with st.spinner("Reading recent killboard activity…"):
                pilots = [
                    (name, int(matches[0]["id"]))
                    for name, matches in choices.items()
                    if len(matches) == 1
                ]
                results, analysis_failures = analyze_many(pilots, lookback_days)
                failures.update(analysis_failures)
            st.session_state["lookup_failures"] = failures
            st.session_state["intel_results"] = results
            exact_count = sum(1 for matches in choices.values() if len(matches) == 1)
            if exact_count:
                st.success(f"Resolved {exact_count} exact character name{'s' if exact_count != 1 else ''}; loading intel below.")
            elif not failures and not any(len(matches) > 1 for matches in choices.values()):
                st.warning("No exact character-name matches were found. Check spelling, punctuation, and capitalization.")

choices = st.session_state.get("name_choices")
failures = st.session_state.get("lookup_failures", {})
for failed_name, error in failures.items():
    st.error(f"Could not look up **{failed_name}**: {error}")
if failures and not choices:
    st.info("No character names were checked successfully. Check that this computer can reach the EVE ESI API, then try again.")

if choices:
    selections: dict[str, int] = {}
    ambiguous = any(len(matches) > 1 for matches in choices.values())
    for name, matches in choices.items():
        if not matches:
            st.warning(f"No exact character match found for **{name}**.")
        elif len(matches) == 1:
            selections[name] = int(matches[0]["id"])
        elif len(matches) > 1:
            labels = {f"{row['name']} · ID {row['id']}": int(row["id"]) for row in matches}
            selected_label = st.selectbox(f"More than one exact match for {name}", list(labels), key=f"select_{name}")
            selections[name] = labels[selected_label]
    if ambiguous and selections:
        st.caption("Choose the correct character above, then load intel.")
        if st.button("Get intel", type="primary", use_container_width=True):
            with st.spinner("Reading recent killboard activity…"):
                results, analysis_failures = analyze_many(list(selections.items()), lookback_days)
            for failed_name, error in analysis_failures.items():
                st.error(f"Could not load intel for {failed_name}: {error}")
            st.session_state["intel_results"] = results

results = st.session_state.get("intel_results", [])
if results:
    st.markdown("### Pilot report")
    if len(results) > 1:
        report_labels = {f"{item['name']} · {item['id']}": index for index, item in enumerate(results)}
        selected_report = st.selectbox("Choose pilot report", list(report_labels), label_visibility="collapsed")
        report_views = [results[report_labels[selected_report]]]
        st.caption(f"Showing 1 of {len(results)} pilots. Select another name to switch reports.")
    else:
        report_views = results
    for report in report_views:
        with st.container(border=True):
            st.markdown(f"### {escape(report['name'])}")
            st.markdown(f'<div class="pilot-meta">Character ID {report["id"]} · <a href="https://zkillboard.com/character/{report["id"]}/" target="_blank">Open zKillboard profile ↗</a></div>', unsafe_allow_html=True)
            kill_share_text = "—" if report["kill_share"] is None else f"{report['kill_share']:.0%}"
            kill_rating_badge = (
                f' &nbsp; <span class="badge {report["kill_rating_class"]}">'
                f'KILL RATING · {report["kill_rating"].upper()} · {kill_share_text}</span>'
            )
            gang_size_text = "—" if report["average_gang_size"] is None else f"{report['average_gang_size']:.1f} pilots"
            gang_size_badge = (
                f' &nbsp; <span class="badge blue">AVERAGE GANG SIZE · {gang_size_text.upper()}</span>'
            )
            blops_badge = ""
            if report["blops_kill_count"] or report["blops_loss_count"] or report["cyno_loss_count"]:
                blops_badge = ' &nbsp; <span class="badge red">POSSIBLE BLOPS DROPPER</span>'
            st.markdown(
                f'<span class="badge {report["danger_class"]}">SOLO THREAT · {report["danger"].upper()}</span> &nbsp; '
                f'<span class="badge amber">{report["pattern"].upper()} · {report["confidence"].upper()}</span>'
                f'{kill_rating_badge}{gang_size_badge}{blops_badge}',
                unsafe_allow_html=True,
            )

        c1, c2, c3, c4 = st.columns(4)
        c1.metric(f"Kills / losses · {report['lookback_days']} days", f"{len(report['kills']):,} / {report['loss_count']:,}")
        c2.metric("Count-based kill share", kill_share_text)
        solo_text = "—" if report["solo_rate"] is None else f"{report['solo_rate']:.0%}"
        c3.metric("Marked solo", solo_text, f"{report['solo_count']} solo / {len(report['kills'])} kills" if report["kills"] else None)
        c4.metric("Solo kills in latest 5", report["recent_solo"])
        activity_count = len(report["kills"]) + report["loss_count"]
        st.caption(
            f"Kill rating bands: <20% Mostly Harmless · 20–<40% Low Threat · "
            f"40–<60% Dangerous · 60–<80% Very Dangerous · ≥80% Deadly. "
            f"This is a killmail-count share ({len(report['kills'])} kills / {report['loss_count']} losses; "
            f"{activity_count} records), not an ISK-efficiency or skill score; small samples and incomplete killboard coverage can skew it. "
        f"Average gang size uses complete zKillboard Related reports where the attacker's team has ≤{MAX_ASSOCIATE_GANG_SIZE} unique pilots; "
        f"large or incomplete engagements are excluded ({report['average_gang_kill_count']} qualifying kills)."
        )
        st.caption(report["danger_reason"] + f" Pattern uses all available zKillboard attacker killmails in the last {report['lookback_days']} days; coverage may be incomplete.")

        ship_col, blops_col = st.columns([1, 1.35])
        with ship_col:
            st.markdown(f"#### Top five ships · ≤{MAX_ASSOCIATE_GANG_SIZE} attack-team pilots")
            st.caption(f"Uses the Related-report team that matches the killmail's attackers. Engagements with over {MAX_ASSOCIATE_GANG_SIZE} pilots on that team, or without a complete report, are excluded. This is the doctrine-fleet filter; small gangs may still fly doctrine ships.")
            if report["top_ships"]:
                for type_id, ship_name, count in report["top_ships"]:
                    st.markdown(f"- [{ship_name}](https://zkillboard.com/ship/{type_id}/) — **{count}** kill/loss records")
            else:
                st.caption("No ship usage found in the available kill or loss records.")
            if report["ship_usage_evidence"]:
                with st.expander("Audit records counted in ship ranking"):
                    ship_names = {type_id: ship_name for type_id, ship_name, _ in report["top_ships"]}
                    evidence = report["ship_usage_evidence"]
                    for record in evidence:
                        label = ship_names.get(record["ship_id"], f"Ship type {record['ship_id']}")
                        st.markdown(
                            f"- [{record['time'][:10]} · {label} · {record['activity']} · "
                            f"{record['related_participants']} Related pilots]"
                            f"(https://zkillboard.com/kill/{record['killmail_id']}/)"
                        )
                    audit_labels = [
                        f"{record['time'][:10]} · {record['activity']} · kill {record['killmail_id']} · "
                        f"{record['related_participants']} Related pilots"
                        for record in evidence
                    ]
                    selected_audit = st.selectbox(
                        "Inspect the IDs behind a participant count",
                        range(len(evidence)),
                        format_func=lambda index: audit_labels[index],
                        key=f"related_count_audit_{report['id']}",
                    )
                    record = evidence[selected_audit]
                    audit = record.get("related_audit")
                    query_key = record.get("related_key")
                    if query_key:
                        system_id, report_time = query_key
                        st.markdown(
                            f"[Open this zKillboard Related report](https://zkillboard.com/related/{system_id}/{report_time}/)"
                        )
                    if audit:
                        st.caption(
                            "The count uses the single Related team with the greatest overlap with this killmail's "
                            "attacker IDs; it does not add the victim/opposing team. A tie or no match is treated as "
                            "uncertain and is not counted. Excluded entries are shown for comparison only."
                        )
                        st.json(audit)
                    else:
                        st.warning("Related-report audit data is unavailable for this record.")
        with blops_col:
            st.markdown("#### BLOPS / covert-drop indicators")
            st.caption(
                f"Pilot's own ship: {report['blops_kill_count']} attacker killmail(s) and "
                f"{report['blops_loss_count']} lossmail(s) in a Black Ops battleship; "
                f"{report['cyno_loss_count']} lossmail(s) with a standard, covert, or industrial cyno fitted in a high slot. "
                f"The bomber + Force Recon combination appeared on {report['possible_covert_count']} killmail(s), as secondary context only; it does not trigger the badge."
            )
            if report["recent_blops"]:
                for item in report["recent_blops"]:
                    timestamp = item["time"].replace("T", " ").replace("Z", " UTC")
                    observed = ", ".join(item["ships"])
                    st.markdown(f"- [{timestamp}](https://zkillboard.com/kill/{item['id']}/) — Pilot's **{item['activity'].lower()} ship**: {observed}")
            else:
                st.caption("No Black Ops battleship killmails or lossmails for this pilot in this time window.")
            if report["recent_cyno_losses"]:
                st.markdown("**Recent cyno-fitted losses**")
                for item in report["recent_cyno_losses"]:
                    timestamp = item["time"].replace("T", " ").replace("Z", " UTC")
                    modules = ", ".join(item["modules"])
                    st.markdown(
                        f"- [{timestamp}](https://zkillboard.com/kill/{item['id']}/) — "
                        f"**{item['ship']}** with {modules} fitted"
                    )
            st.caption("A cyno module on a lossmail is evidence the pilot had a cyno-fitted ship; it does not prove the module was activated or that a Black Ops fleet used it.")

        left, right = st.columns([1, 1.25])
        with left:
            st.markdown(f"#### Frequent associates · ≤{MAX_ASSOCIATE_GANG_SIZE} attack-team pilots")
            st.caption(f"Calculated from {report['associate_kill_count']} killmail(s) in complete zKillboard Related reports with no more than {MAX_ASSOCIATE_GANG_SIZE} pilots on the attackers' team. Larger or incomplete engagements are excluded.")
            if report["associates"]:
                for cid, assoc_name, count in report["associates"]:
                    st.markdown(f"- [{assoc_name}](https://zkillboard.com/character/{cid}/) — appeared with them on **{count}** recent killmail{'s' if count != 1 else ''}")
            else:
                st.caption("No repeat associates found in the available recent kills.")
        with right:
            st.markdown("#### Recent kills")
            if report["recent"]:
                for item in report["recent"]:
                    timestamp = item["time"].replace("T", " ").replace("Z", " UTC")
                    tag = " · SOLO" if item["solo"] else ""
                    value = item["value"]
                    value_text = f" · {value / 1_000_000:,.0f}m ISK" if isinstance(value, (int, float)) else ""
                    st.markdown(f"- [{timestamp}](https://zkillboard.com/kill/{item['id']}/) — **{item['ship']}** in {item['system']}{tag}{value_text}")
            else:
                st.caption("No recent attacker killmails found on zKillboard.")
        st.divider()

st.markdown(
    '<div class="small-note">Intel is a historical estimate, not a live fleet detector. A low solo score does not mean a pilot is safe; nearby friends may not appear on the same killmails.</div>',
    unsafe_allow_html=True,
)
