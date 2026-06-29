"""Alexa skill: TüBus Times.

Tells the user the next bus departures from a Tübingen stop using the EFA-BW
(bwegt) public-transport API. Deployable as an AWS Lambda function (handler:
``lambda_function.handler``) or runnable locally via test_local.py.
"""

import logging
import os

from ask_sdk_core.skill_builder import SkillBuilder, CustomSkillBuilder
from ask_sdk_core.dispatch_components import (
    AbstractRequestHandler,
    AbstractExceptionHandler,
)
from ask_sdk_core.handler_input import HandlerInput
from ask_sdk_core.utils import is_request_type, is_intent_name, get_slot_value
from ask_sdk_model.ui import SimpleCard

import efa_client

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

MAX_RESULTS = 3      # departures read out for "next bus" queries
ROUTE_RESULTS = 2    # journeys read out for "from A to B" queries
HOME_STOP_KEY = "home_stop"


# --------------------------------------------------------------------------- #
# Localisation
# --------------------------------------------------------------------------- #
def _is_german(handler_input: HandlerInput) -> bool:
    locale = (handler_input.request_envelope.request.locale or "en-US")
    return locale.lower().startswith("de")


def _phrases(german: bool) -> dict:
    if german:
        return {
            "welcome": "Willkommen bei TüBus Zeiten. Von welcher Haltestelle "
                       "möchtest du den nächsten Bus wissen?",
            "reprompt": "Nenne mir eine Tübinger Haltestelle, zum Beispiel "
                        "Hauptbahnhof.",
            "help": "Frag mich nach dem nächsten Bus von einer Tübinger "
                    "Haltestelle, zum Beispiel: wann fährt der nächste Bus von "
                    "Hauptbahnhof? Du kannst auch nach einer bestimmten Linie "
                    "fragen, nach einer Verbindung von A nach B, oder eine "
                    "Heimathaltestelle festlegen und sagen: wann fährt mein "
                    "Bus nach Hause?",
            "goodbye": "Tschüss!",
            "no_station": "Ich habe keine Haltestelle verstanden. Sag zum "
                          "Beispiel: nächster Bus von Hauptbahnhof.",
            "not_found": "Ich konnte die Haltestelle {q} nicht finden. "
                         "Versuch es mit einem anderen Namen.",
            "none": "Aktuell finde ich keine Abfahrten an der Haltestelle {s}.",
            "header": "Nächste Abfahrten ab {s}: ",
            "now": "{mode} Linie {line} Richtung {dir} fährt jetzt.",
            "one_min": "{mode} Linie {line} Richtung {dir} in einer Minute.",
            "n_min": "{mode} Linie {line} Richtung {dir} in {m} Minuten.",
            "delay_one": " (etwa eine Minute verspätet)",
            "delay": " (etwa {d} Minuten verspätet)",
            "error": "Es gab ein Problem beim Abrufen der Abfahrtszeiten. "
                     "Bitte versuche es gleich noch einmal.",
            "card_title": "TüBus – {s}",
            "route_no_ends": "Sag mir Start und Ziel, zum Beispiel: von "
                             "Hauptbahnhof nach Lustnauer Tor.",
            "route_not_found": "Ich konnte die Haltestelle {q} nicht finden.",
            "route_none": "Ich finde gerade keine Verbindung von {o} nach {d}.",
            "route_header": "Verbindungen von {o} nach {d}: ",
            "route_leaves_now": "Um {dep} fährt {legs} und kommt um {arr} an, "
                                "Fahrzeit {dur} Minuten{ch}.",
            "route_leaves_in": "In {m} Minuten um {dep} fährt {legs} und kommt "
                               "um {arr} an, Fahrzeit {dur} Minuten{ch}.",
            "route_leaves_in_one": "In einer Minute um {dep} fährt {legs} und "
                                   "kommt um {arr} an, Fahrzeit {dur} "
                                   "Minuten{ch}.",
            "route_leg_walk": "zu Fuß",
            "route_leg": "{mode} Linie {line} Richtung {dir}",
            "route_join": ", dann ",
            "route_changes_zero": ", ohne Umstieg",
            "route_changes_one": ", mit einem Umstieg",
            "route_changes_n": ", mit {n} Umstiegen",
            "route_card_title": "TüBus: {o} → {d}",
            "none_line": "Aktuell finde ich keine Abfahrten der Linie {line} ab "
                         "{s}.",
            "header_line": "Nächste Abfahrten der Linie {line} ab {s}: ",
            "home_set": "Alles klar, ich habe {s} als deine Heimathaltestelle "
                        "gespeichert.",
            "home_set_fail": "Ich konnte deine Heimathaltestelle gerade nicht "
                             "speichern. Bitte versuch es später noch einmal.",
            "home_none": "Du hast noch keine Heimathaltestelle festgelegt. Sag "
                         "zum Beispiel: setze meine Heimathaltestelle auf "
                         "Hauptbahnhof.",
            "home_no_slot": "Welche Haltestelle soll deine Heimathaltestelle "
                            "sein?",
        }
    return {
        "welcome": "Welcome to TüBus Times. Which stop do you want the next "
                   "bus from?",
        "reprompt": "Tell me a Tübingen stop, for example Hauptbahnhof.",
        "help": "Ask me for the next bus from a Tübingen stop, for example: "
                "when is the next bus from Hauptbahnhof? You can also ask for a "
                "specific line, ask for a route from A to B, or set a home stop "
                "and say: when is my bus home?",
        "goodbye": "Goodbye!",
        "no_station": "I didn't catch a stop name. Try saying: next bus from "
                      "Hauptbahnhof.",
        "not_found": "I couldn't find a stop called {q}. Try a different name.",
        "none": "I can't find any upcoming departures from {s} right now.",
        "header": "Next departures from {s}: ",
        "now": "{mode} line {line} towards {dir} is leaving now.",
        "one_min": "{mode} line {line} towards {dir} in one minute.",
        "n_min": "{mode} line {line} towards {dir} in {m} minutes.",
        "delay_one": " (about one minute late)",
        "delay": " (about {d} minutes late)",
        "error": "There was a problem getting the departure times. Please try "
                 "again in a moment.",
        "card_title": "TüBus – {s}",
        "route_no_ends": "Tell me a start and a destination, for example: from "
                         "Hauptbahnhof to Lustnauer Tor.",
        "route_not_found": "I couldn't find a stop called {q}.",
        "route_none": "I can't find a connection from {o} to {d} right now.",
        "route_header": "Connections from {o} to {d}: ",
        "route_leaves_now": "At {dep} take {legs}, arriving at {arr}, "
                            "{dur} minutes{ch}.",
        "route_leaves_in": "In {m} minutes at {dep} take {legs}, arriving at "
                           "{arr}, {dur} minutes{ch}.",
        "route_leaves_in_one": "In one minute at {dep} take {legs}, arriving "
                               "at {arr}, {dur} minutes{ch}.",
        "route_leg_walk": "walk",
        "route_leg": "{mode} line {line} towards {dir}",
        "route_join": ", then ",
        "route_changes_zero": ", no changes",
        "route_changes_one": ", one change",
        "route_changes_n": ", {n} changes",
        "route_card_title": "TüBus: {o} → {d}",
        "none_line": "I can't find any upcoming line {line} departures from "
                     "{s} right now.",
        "header_line": "Next line {line} departures from {s}: ",
        "home_set": "Got it, I've saved {s} as your home stop.",
        "home_set_fail": "I couldn't save your home stop just now. Please try "
                         "again later.",
        "home_none": "You haven't set a home stop yet. Say, for example: set "
                     "my home stop to Hauptbahnhof.",
        "home_no_slot": "Which stop should be your home stop?",
    }


def _format_departures(stop, departures, p, line=None) -> str:
    now = efa_client.now_local()
    if line:
        parts = [p["header_line"].format(s=stop.name, line=line)]
    else:
        parts = [p["header"].format(s=stop.name)]
    for d in departures:
        mins = d.minutes_from(now)
        if mins <= 0:
            line = p["now"]
        elif mins == 1:
            line = p["one_min"]
        else:
            line = p["n_min"]
        sentence = line.format(mode=d.mode_label, line=d.line,
                               dir=d.direction or "?", m=mins)
        if d.delay_minutes == 1:
            sentence = sentence.rstrip(".") + p["delay_one"]
        elif d.delay_minutes >= 2:
            sentence = sentence.rstrip(".") + p["delay"].format(d=d.delay_minutes)
        parts.append(sentence)
    return " ".join(parts)


def _format_leg(leg, p) -> str:
    if leg.is_walk:
        return p["route_leg_walk"]
    return p["route_leg"].format(mode=leg.mode_label, line=leg.line,
                                 dir=leg.destination or "?")


def _format_changes(n, p) -> str:
    if n <= 0:
        return p["route_changes_zero"]
    if n == 1:
        return p["route_changes_one"]
    return p["route_changes_n"].format(n=n)


def _format_trips(origin, destination, trips, p) -> str:
    now = efa_client.now_local()
    parts = [p["route_header"].format(o=origin.name, d=destination.name)]
    for t in trips:
        legs = t.transit_legs or t.legs  # don't read out a pure-walk fallback oddly
        legs_text = p["route_join"].join(_format_leg(l, p) for l in legs)
        mins = t.minutes_from(now)
        if mins <= 0:
            tmpl = p["route_leaves_now"]
        elif mins == 1:
            tmpl = p["route_leaves_in_one"]
        else:
            tmpl = p["route_leaves_in"]
        parts.append(tmpl.format(
            m=mins,
            dep=t.dep.strftime("%H:%M"),
            arr=t.arr.strftime("%H:%M"),
            dur=t.duration_minutes,
            legs=legs_text,
            ch=_format_changes(t.interchanges, p),
        ))
    return " ".join(parts)


# --------------------------------------------------------------------------- #
# Request handlers
# --------------------------------------------------------------------------- #
class LaunchRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_request_type("LaunchRequest")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        return (
            handler_input.response_builder
            .speak(p["welcome"]).ask(p["reprompt"]).response
        )


def _respond_departures(handler_input, station, p, line=None):
    """Shared logic for "next bus" / "next line N" / "bus home" queries."""
    rb = handler_input.response_builder
    try:
        stop, departures = efa_client.next_buses(
            station, limit=MAX_RESULTS, line=line)
    except efa_client.EfaError as exc:
        logger.warning("EFA lookup failed for %r: %s", station, exc)
        return rb.speak(p["not_found"].format(q=station)).response
    except Exception:  # noqa: BLE001 — never crash the skill
        logger.exception("Unexpected error for %r", station)
        return rb.speak(p["error"]).response

    if not departures:
        key = "none_line" if line else "none"
        return rb.speak(p[key].format(s=stop.name, line=line)).response

    speech = _format_departures(stop, departures, p, line=line)
    card = SimpleCard(p["card_title"].format(s=stop.name), speech)
    return rb.speak(speech).set_card(card).response


class NextBusIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("NextBusIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        station = get_slot_value(handler_input, "station")
        line = get_slot_value(handler_input, "line")
        if line:
            line = line.strip()

        if not station or not station.strip():
            return (handler_input.response_builder
                    .speak(p["no_station"]).ask(p["reprompt"]).response)

        return _respond_departures(handler_input, station, p, line=line or None)


class FindRouteIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("FindRouteIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        rb = handler_input.response_builder
        origin = get_slot_value(handler_input, "origin")
        destination = get_slot_value(handler_input, "destination")

        if not (origin and origin.strip()) or not (destination and destination.strip()):
            return rb.speak(p["route_no_ends"]).ask(p["route_no_ends"]).response

        try:
            o_stop, d_stop, trips = efa_client.plan_trip(
                origin, destination, count=ROUTE_RESULTS + 2)
            trips = trips[:ROUTE_RESULTS]
        except efa_client.EfaError as exc:
            logger.warning("Trip lookup failed %r->%r: %s",
                           origin, destination, exc)
            # resolve_stop puts the unresolved name in the error message.
            missing = destination if destination in str(exc) else origin
            return rb.speak(p["route_not_found"].format(q=missing)).response
        except Exception:  # noqa: BLE001 — never crash the skill
            logger.exception("Unexpected error %r->%r", origin, destination)
            return rb.speak(p["error"]).response

        if not trips:
            return rb.speak(p["route_none"].format(
                o=o_stop.name, d=d_stop.name)).response

        speech = _format_trips(o_stop, d_stop, trips, p)
        card = SimpleCard(
            p["route_card_title"].format(o=o_stop.name, d=d_stop.name), speech)
        return rb.speak(speech).set_card(card).response


# --------------------------------------------------------------------------- #
# Home stop — remembered per-user via the persistence adapter (DynamoDB on
# Alexa-hosted skills). Falls back gracefully when no adapter is configured
# (e.g. local testing), so these handlers never crash the skill.
# --------------------------------------------------------------------------- #
def _get_home_stop(handler_input):
    try:
        attrs = handler_input.attributes_manager.persistent_attributes or {}
        return attrs.get(HOME_STOP_KEY)
    except Exception:  # noqa: BLE001 — no/broken adapter -> treat as unset
        logger.exception("Could not read persistent attributes")
        return None


def _set_home_stop(handler_input, stop_name) -> bool:
    try:
        mgr = handler_input.attributes_manager
        attrs = mgr.persistent_attributes or {}
        attrs[HOME_STOP_KEY] = stop_name
        mgr.persistent_attributes = attrs
        mgr.save_persistent_attributes()
        return True
    except Exception:  # noqa: BLE001 — no/broken adapter
        logger.exception("Could not save persistent attributes")
        return False


class SetHomeStopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("SetHomeStopIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        rb = handler_input.response_builder
        stop_name = get_slot_value(handler_input, "home_stop")

        if not stop_name or not stop_name.strip():
            return rb.speak(p["home_no_slot"]).ask(p["home_no_slot"]).response

        # Resolve it so we store a real, confirmable stop name.
        try:
            stop = efa_client.resolve_stop(stop_name)
            saved_name = stop.name
        except efa_client.EfaError:
            return rb.speak(p["not_found"].format(q=stop_name)).response
        except Exception:  # noqa: BLE001
            logger.exception("Unexpected error resolving %r", stop_name)
            saved_name = stop_name.strip()

        if _set_home_stop(handler_input, saved_name):
            return rb.speak(p["home_set"].format(s=saved_name)).response
        return rb.speak(p["home_set_fail"]).response


class HomeBusIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("HomeBusIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        rb = handler_input.response_builder
        home = _get_home_stop(handler_input)
        if not home:
            return rb.speak(p["home_none"]).ask(p["home_none"]).response
        return _respond_departures(handler_input, home, p)


class HelpIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("AMAZON.HelpIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        return handler_input.response_builder.speak(p["help"]).ask(
            p["reprompt"]).response


class CancelStopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return (is_intent_name("AMAZON.CancelIntent")(handler_input)
                or is_intent_name("AMAZON.StopIntent")(handler_input))

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        return handler_input.response_builder.speak(p["goodbye"]).set_should_end_session(True).response


class FallbackIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("AMAZON.FallbackIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        return handler_input.response_builder.speak(p["help"]).ask(
            p["reprompt"]).response


class SessionEndedRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_request_type("SessionEndedRequest")(handler_input)

    def handle(self, handler_input):
        return handler_input.response_builder.response


class CatchAllExceptionHandler(AbstractExceptionHandler):
    def can_handle(self, handler_input, exception):
        return True

    def handle(self, handler_input, exception):
        logger.exception("Unhandled exception: %s", exception)
        p = _phrases(_is_german(handler_input))
        return handler_input.response_builder.speak(p["error"]).response


def _build_skill_builder():
    """Use a DynamoDB-backed builder when the persistence env vars are present
    (Alexa-hosted skills set these automatically); otherwise a plain builder so
    the skill still works without the home-stop memory (e.g. local testing)."""
    table = os.environ.get("DYNAMODB_PERSISTENCE_TABLE_NAME")
    region = os.environ.get("DYNAMODB_PERSISTENCE_REGION")
    if table and region:
        try:
            import boto3
            from ask_sdk_dynamodb.adapter import DynamoDbAdapter
            adapter = DynamoDbAdapter(
                table_name=table,
                create_table=False,
                dynamodb_resource=boto3.resource("dynamodb", region_name=region),
            )
            return CustomSkillBuilder(persistence_adapter=adapter)
        except Exception:  # noqa: BLE001 — fall back rather than fail to load
            logger.exception("Persistence adapter unavailable; home stop disabled")
    return SkillBuilder()


sb = _build_skill_builder()
sb.add_request_handler(LaunchRequestHandler())
sb.add_request_handler(NextBusIntentHandler())
sb.add_request_handler(FindRouteIntentHandler())
sb.add_request_handler(SetHomeStopIntentHandler())
sb.add_request_handler(HomeBusIntentHandler())
sb.add_request_handler(HelpIntentHandler())
sb.add_request_handler(CancelStopIntentHandler())
sb.add_request_handler(FallbackIntentHandler())
sb.add_request_handler(SessionEndedRequestHandler())
sb.add_exception_handler(CatchAllExceptionHandler())

# Alexa-hosted skills invoke ``lambda_function.lambda_handler``; the ASK CLI
# config in this repo uses ``lambda_function.handler``. Expose both names so
# either deployment target works.
lambda_handler = sb.lambda_handler()
handler = lambda_handler
