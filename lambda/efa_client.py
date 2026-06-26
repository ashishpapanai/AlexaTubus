"""Client for the EFA-BW (bwegt) public-transport API.

EFA ("Elektronische Fahrplanauskunft") is the trip-planning backend used across
Baden-Württemberg. It covers Deutsche Bahn regional trains *and* local city
buses such as Tübingen's TüBus. No API key is required.

Two endpoints are used:
  * XML_STOPFINDER_REQUEST -> resolve a free-text station name to a stop id
  * XML_DM_REQUEST         -> departure monitor (live departures for a stop)

Despite the "XML" in the path, both return JSON when outputFormat=JSON.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import List, Optional

import requests

BASE_URL = "https://www.efa-bw.de/nvbw"
USER_AGENT = "alexa-tuebus-skill/1.0 (+https://github.com/)"
TIMEOUT = 8  # seconds — Alexa expects a response within ~8s

# EFA "motType" -> human label. 5 is the regular city/regional bus (TüBus).
_MOT_TYPES = {
    0: "Zug",
    1: "S-Bahn",
    2: "U-Bahn",
    3: "Stadtbahn",
    4: "Straßenbahn",
    5: "Bus",
    6: "Bus",
    7: "Bus",
    10: "Anruf-Sammeltaxi",
    13: "Zug",
    15: "Zug",
    16: "Zug",
}


class EfaError(RuntimeError):
    """Raised when the EFA backend cannot be reached or returns no usable data."""


@dataclass
class Stop:
    id: str
    name: str
    place: Optional[str] = None
    quality: int = 0

    @property
    def display_name(self) -> str:
        return self.name


@dataclass
class Departure:
    line: str           # e.g. "5", "RB63"
    direction: str      # headsign, e.g. "Tübingen WHO Ahornweg"
    mot_type: int       # EFA mode of transport code
    planned: _dt.datetime
    realtime: Optional[_dt.datetime] = None

    @property
    def when(self) -> _dt.datetime:
        return self.realtime or self.planned

    @property
    def delay_minutes(self) -> int:
        if self.realtime is None:
            return 0
        return int(round((self.realtime - self.planned).total_seconds() / 60))

    @property
    def mode_label(self) -> str:
        return _MOT_TYPES.get(self.mot_type, "Verbindung")

    def minutes_from(self, now: _dt.datetime) -> int:
        return int((self.when - now).total_seconds() // 60)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    return s


def _parse_efa_datetime(node: dict) -> Optional[_dt.datetime]:
    """EFA returns time as {year,month,day,hour,minute} (strings)."""
    if not node:
        return None
    try:
        return _dt.datetime(
            int(node["year"]),
            int(node["month"]),
            int(node["day"]),
            int(node["hour"]),
            int(node["minute"]),
        )
    except (KeyError, ValueError, TypeError):
        return None


def find_stops(query: str, session: Optional[requests.Session] = None,
               limit: int = 5) -> List[Stop]:
    """Resolve a free-text name to candidate stops, best match first."""
    sess = session or _session()
    params = {
        "outputFormat": "JSON",
        "locationServerActive": "1",
        "type_sf": "any",
        "name_sf": query,
        "coordOutputFormat": "WGS84[dd.ddddd]",
    }
    try:
        resp = sess.get(f"{BASE_URL}/XML_STOPFINDER_REQUEST",
                        params=params, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = "utf-8"  # EFA serves UTF-8 but omits the charset header
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise EfaError(f"Stop search failed: {exc}") from exc

    finder = data.get("stopFinder") or {}
    points = finder.get("points")

    # When exactly one match is found EFA returns a single object, not a list,
    # sometimes nested under "point".
    if isinstance(points, dict):
        points = [points.get("point") or points]
    if not points:
        return []

    stops: List[Stop] = []
    for p in points:
        if not isinstance(p, dict):
            continue
        if p.get("anyType") not in (None, "stop"):
            continue
        ref = p.get("ref") or {}
        stop_id = p.get("stateless") or ref.get("id")
        if not stop_id:
            continue
        try:
            quality = int(p.get("quality", 0))
        except (TypeError, ValueError):
            quality = 0
        stops.append(Stop(
            id=str(stop_id),
            name=p.get("name") or query,
            place=p.get("mainLoc"),
            quality=quality,
        ))
    stops.sort(key=lambda s: s.quality, reverse=True)
    return stops[:limit]


def get_departures(stop_id: str, session: Optional[requests.Session] = None,
                   limit: int = 10) -> List[Departure]:
    """Fetch live departures for a resolved stop id."""
    sess = session or _session()
    params = {
        "outputFormat": "JSON",
        "language": "de",
        "stateless": "1",
        "type_dm": "stop",
        "name_dm": stop_id,
        "useRealtime": "1",
        "mode": "direct",
        "ptOptionsActive": "1",
        "limit": str(limit),
        "coordOutputFormat": "WGS84[dd.ddddd]",
    }
    try:
        resp = sess.get(f"{BASE_URL}/XML_DM_REQUEST",
                        params=params, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = "utf-8"  # EFA serves UTF-8 but omits the charset header
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise EfaError(f"Departure lookup failed: {exc}") from exc

    raw = data.get("departureList")
    if isinstance(raw, dict):  # single departure -> not a list
        raw = [raw]
    if not raw:
        return []

    departures: List[Departure] = []
    for dp in raw:
        if not isinstance(dp, dict):
            continue
        serving = dp.get("servingLine") or {}
        planned = _parse_efa_datetime(dp.get("dateTime") or {})
        if planned is None:
            continue
        realtime = _parse_efa_datetime(dp.get("realDateTime") or {})
        try:
            mot = int(serving.get("motType", 5))
        except (TypeError, ValueError):
            mot = 5
        departures.append(Departure(
            line=str(serving.get("number") or serving.get("symbol") or "?"),
            direction=serving.get("direction") or "",
            mot_type=mot,
            planned=planned,
            realtime=realtime,
        ))
    departures.sort(key=lambda d: d.when)
    return departures


def next_buses(query: str, limit: int = 4, buses_only: bool = True,
               default_place: str = "Tübingen"
               ) -> tuple[Stop, List[Departure]]:
    """High-level helper: name -> (resolved stop, upcoming departures).

    ``default_place`` biases the search toward a city so that a bare stop name
    like "Hauptbahnhof" resolves to the Tübingen stop rather than, say, Ulm.
    It is only prepended when the query doesn't already name a place.

    Raises EfaError if the stop cannot be resolved.
    """
    sess = _session()
    search = query
    if default_place and default_place.lower() not in query.lower():
        search = f"{default_place} {query}"
    stops = find_stops(search, session=sess)
    if not stops and search != query:
        stops = find_stops(query, session=sess)  # retry without the bias
    if not stops:
        raise EfaError(f"No station found for {query!r}.")
    stop = stops[0]
    deps = get_departures(stop.id, session=sess, limit=max(limit * 4, 12))
    # Drop departures that have already left (realtime jitter can yield a stop
    # a minute or two in the past).
    now = _dt.datetime.now()
    deps = [d for d in deps if d.minutes_from(now) >= 0]
    if buses_only:
        bus_codes = {5, 6, 7, 10}
        filtered = [d for d in deps if d.mot_type in bus_codes]
        deps = filtered or deps  # fall back to all modes if no buses
    return stop, deps[:limit]
