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


@dataclass
class TripLeg:
    mode_label: str            # "Bus", "Fußweg", "Zug", …
    line: str                  # e.g. "5"; empty for a walking leg
    destination: str           # headsign of the line
    from_name: str
    to_name: str
    dep: _dt.datetime
    arr: _dt.datetime
    is_walk: bool = False


@dataclass
class Trip:
    legs: List[TripLeg]
    interchanges: int = 0

    @property
    def dep(self) -> _dt.datetime:
        return self.legs[0].dep

    @property
    def arr(self) -> _dt.datetime:
        return self.legs[-1].arr

    @property
    def duration_minutes(self) -> int:
        return int((self.arr - self.dep).total_seconds() // 60)

    @property
    def transit_legs(self) -> List[TripLeg]:
        return [l for l in self.legs if not l.is_walk]

    def minutes_from(self, now: _dt.datetime) -> int:
        return int((self.dep - now).total_seconds() // 60)


def _last_sunday(year: int, month: int) -> _dt.date:
    """Date of the last Sunday in a given month."""
    d = _dt.date(year, month, 31 if month in (3, 10) else 28)
    return d - _dt.timedelta(days=(d.weekday() + 1) % 7)


def now_local() -> _dt.datetime:
    """Current time in Tübingen (CET/CEST) as a naive datetime.

    EFA's parsed times are naive but represent Berlin local time, so "now" must
    be in the same frame regardless of the server's timezone (Lambda runs in
    UTC). Germany uses UTC+1 (CET), switching to UTC+2 (CEST) between 01:00 UTC
    on the last Sunday of March and 01:00 UTC on the last Sunday of October.
    Computed directly so no IANA timezone database (zoneinfo/tzdata) is needed.
    """
    utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    dst_start = _dt.datetime.combine(_last_sunday(utc.year, 3), _dt.time(1))
    dst_end = _dt.datetime.combine(_last_sunday(utc.year, 10), _dt.time(1))
    offset = 2 if dst_start <= utc < dst_end else 1
    return utc + _dt.timedelta(hours=offset)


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


def _parse_point_time(point: dict) -> Optional[_dt.datetime]:
    """Parse a trip-leg point's time, preferring realtime (``rtDate``/``rtTime``).

    Times look like date "26.06.2026" and time "16:06".
    """
    dt = point.get("dateTime") or {}
    date = dt.get("rtDate") or dt.get("date")
    time = dt.get("rtTime") or dt.get("time")
    if not date or not time:
        return None
    try:
        return _dt.datetime.strptime(f"{date} {time}", "%d.%m.%Y %H:%M")
    except ValueError:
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


def resolve_stop(query: str, session: Optional[requests.Session] = None,
                 default_place: str = "Tübingen") -> Stop:
    """Resolve a free-text name to a single best-match Stop.

    ``default_place`` biases the search toward a city so that a bare stop name
    like "Hauptbahnhof" resolves to the Tübingen stop rather than, say, Ulm.
    It is only prepended when the query doesn't already name a place.

    Raises EfaError if no stop can be found.
    """
    sess = session or _session()
    search = query
    if default_place and default_place.lower() not in query.lower():
        search = f"{default_place} {query}"
    stops = find_stops(search, session=sess)
    if not stops and search != query:
        stops = find_stops(query, session=sess)  # retry without the bias
    if not stops:
        raise EfaError(f"No station found for {query!r}.")
    return stops[0]


def normalize_line(value: str) -> str:
    """Canonical form of a line label for comparison ("X 82" -> "x82")."""
    return "".join((value or "").split()).lower()


def next_buses(query: str, limit: int = 4, buses_only: bool = True,
               default_place: str = "Tübingen", line: Optional[str] = None
               ) -> tuple[Stop, List[Departure]]:
    """High-level helper: name -> (resolved stop, upcoming departures).

    If ``line`` is given, only departures of that line are returned (e.g.
    "5" -> just line 5 buses).

    Raises EfaError if the stop cannot be resolved.
    """
    sess = _session()
    stop = resolve_stop(query, session=sess, default_place=default_place)
    # A line filter may need to look further down the board to find matches.
    fetch = max(limit * 4, 12) if line is None else 40
    deps = get_departures(stop.id, session=sess, limit=fetch)
    # Drop departures that have already left (realtime jitter can yield a stop
    # a minute or two in the past).
    now = now_local()
    deps = [d for d in deps if d.minutes_from(now) >= 0]
    if line:
        wanted = normalize_line(line)
        deps = [d for d in deps if normalize_line(d.line) == wanted]
    elif buses_only:
        bus_codes = {5, 6, 7, 10}
        filtered = [d for d in deps if d.mot_type in bus_codes]
        deps = filtered or deps  # fall back to all modes if no buses
    return stop, deps[:limit]


def _is_walk_leg(mode: dict) -> bool:
    name = (mode.get("name") or mode.get("product") or "").lower()
    has_line = bool(mode.get("number") or mode.get("symbol"))
    return not has_line and any(
        kw in name for kw in ("fuß", "fuss", "foot", "walk", "gehweg"))


def _trip_mode_label(mode: dict, walk: bool) -> str:
    """Human label for a trip leg. Trip ``mode.type`` is unreliable, so derive
    the label from ``product`` and collapse verbose city names to "Bus"."""
    if walk:
        return "Fußweg"
    product = (mode.get("product") or "").strip()
    low = product.lower()
    # Collapse every flavour of bus ("Bus", "Buslinie", "Stadtbus",
    # "Stadtverkehr Tübingen (TüBus)", …) to a clean "Bus".
    if not product or "bus" in low or "stadtverkehr" in low:
        return "Bus"
    return product


def get_trips(origin_id: str, destination_id: str,
              session: Optional[requests.Session] = None,
              count: int = 3) -> List[Trip]:
    """Fetch journeys between two resolved stop ids, soonest first."""
    sess = session or _session()
    params = {
        "outputFormat": "JSON",
        "language": "de",
        "coordOutputFormat": "WGS84[dd.ddddd]",
        "type_origin": "stop",
        "name_origin": origin_id,
        "type_destination": "stop",
        "name_destination": destination_id,
        "calcNumberOfTrips": str(count),
        "useRealtime": "1",
        "ptOptionsActive": "1",
        "changeSpeed": "normal",
    }
    try:
        resp = sess.get(f"{BASE_URL}/XML_TRIP_REQUEST2",
                        params=params, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = "utf-8"  # EFA serves UTF-8 but omits the charset header
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise EfaError(f"Trip lookup failed: {exc}") from exc

    raw = data.get("trips")
    if isinstance(raw, dict):  # single trip nested under "trip"
        raw = raw.get("trip") or [raw]
    if not raw:
        return []

    trips: List[Trip] = []
    for t in raw:
        if isinstance(t, dict) and "trip" in t and isinstance(t["trip"], dict):
            t = t["trip"]  # some EFA variants wrap each entry
        if not isinstance(t, dict):
            continue
        legs_raw = t.get("legs")
        if isinstance(legs_raw, dict):
            legs_raw = [legs_raw]
        if not legs_raw:
            continue

        legs: List[TripLeg] = []
        for lg in legs_raw:
            mode = lg.get("mode") or {}
            points = lg.get("points") or []
            if len(points) < 2:
                continue
            dep = _parse_point_time(points[0])
            arr = _parse_point_time(points[-1])
            if dep is None or arr is None:
                continue
            walk = _is_walk_leg(mode)
            legs.append(TripLeg(
                mode_label=_trip_mode_label(mode, walk),
                line="" if walk else str(mode.get("number")
                                         or mode.get("symbol") or ""),
                destination=mode.get("destination") or "",
                from_name=points[0].get("name") or "",
                to_name=points[-1].get("name") or "",
                dep=dep,
                arr=arr,
                is_walk=walk,
            ))
        if not legs:
            continue
        try:
            interchanges = int(t.get("interchange", 0))
        except (TypeError, ValueError):
            interchanges = max(len([l for l in legs if not l.is_walk]) - 1, 0)
        trips.append(Trip(legs=legs, interchanges=interchanges))

    trips.sort(key=lambda tr: tr.dep)
    return trips


def plan_trip(origin: str, destination: str, count: int = 3,
              default_place: str = "Tübingen"
              ) -> tuple[Stop, Stop, List[Trip]]:
    """High-level helper: two names -> (origin stop, dest stop, journeys).

    Raises EfaError if either endpoint cannot be resolved or no trip is found.
    """
    sess = _session()
    o_stop = resolve_stop(origin, session=sess, default_place=default_place)
    d_stop = resolve_stop(destination, session=sess, default_place=default_place)
    trips = get_trips(o_stop.id, d_stop.id, session=sess, count=count)
    # Drop journeys that have already departed.
    now = now_local()
    trips = [t for t in trips if t.minutes_from(now) >= 0]
    return o_stop, d_stop, trips
