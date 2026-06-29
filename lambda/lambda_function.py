"""Alexa skill: TüBus Times.

Tells the user the next bus departures from a Tübingen stop using the EFA-BW
(bwegt) public-transport API. Deployable as an AWS Lambda function (handler:
``lambda_function.handler``) or runnable locally via test_local.py.
"""

import logging

from ask_sdk_core.skill_builder import SkillBuilder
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
                    "Hauptbahnhof? Oder frag nach einer Verbindung, zum "
                    "Beispiel: von Hauptbahnhof nach Lustnauer Tor.",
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
        }
    return {
        "welcome": "Welcome to TüBus Times. Which stop do you want the next "
                   "bus from?",
        "reprompt": "Tell me a Tübingen stop, for example Hauptbahnhof.",
        "help": "Ask me for the next bus from a Tübingen stop, for example: "
                "when is the next bus from Hauptbahnhof? Or ask for a route, "
                "for example: from Hauptbahnhof to Lustnauer Tor.",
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
    }


def _format_departures(stop, departures, p) -> str:
    now = efa_client.now_local()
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


class NextBusIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return is_intent_name("NextBusIntent")(handler_input)

    def handle(self, handler_input):
        p = _phrases(_is_german(handler_input))
        rb = handler_input.response_builder
        station = get_slot_value(handler_input, "station")

        if not station or not station.strip():
            return rb.speak(p["no_station"]).ask(p["reprompt"]).response

        try:
            stop, departures = efa_client.next_buses(station, limit=MAX_RESULTS)
        except efa_client.EfaError as exc:
            logger.warning("EFA lookup failed for %r: %s", station, exc)
            return rb.speak(p["not_found"].format(q=station)).response
        except Exception:  # noqa: BLE001 — never crash the skill
            logger.exception("Unexpected error for %r", station)
            return rb.speak(p["error"]).response

        if not departures:
            return rb.speak(p["none"].format(s=stop.name)).response

        speech = _format_departures(stop, departures, p)
        card = SimpleCard(p["card_title"].format(s=stop.name), speech)
        return rb.speak(speech).set_card(card).response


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


sb = SkillBuilder()
sb.add_request_handler(LaunchRequestHandler())
sb.add_request_handler(NextBusIntentHandler())
sb.add_request_handler(FindRouteIntentHandler())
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
