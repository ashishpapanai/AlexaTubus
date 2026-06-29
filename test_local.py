"""Drive the Alexa skill locally without deploying.

Builds a minimal Alexa request envelope and feeds it through the real
``lambda_function.handler`` so the full handler chain (slot extraction, EFA
lookup, speech building) is exercised end to end.

Usage:
    conda run -n alexa python test_local.py "Hauptbahnhof"
    conda run -n alexa python test_local.py "Lustnauer Tor" --locale de-DE
"""

import argparse
import json
import sys
import uuid

sys.path.insert(0, "lambda")
from lambda_function import handler  # noqa: E402


def envelope(request):
    return {
        "version": "1.0",
        "session": {
            "new": True,
            "sessionId": f"amzn1.echo-api.session.{uuid.uuid4()}",
            "application": {"applicationId": "amzn1.ask.skill.local-test"},
            "user": {"userId": "amzn1.ask.account.local-test"},
        },
        "context": {
            "System": {
                "application": {"applicationId": "amzn1.ask.skill.local-test"},
                "user": {"userId": "amzn1.ask.account.local-test"},
            }
        },
        "request": request,
    }


def launch_request(locale):
    return {"type": "LaunchRequest", "requestId": "req-launch",
            "locale": locale, "timestamp": "2026-06-26T12:00:00Z"}


def next_bus_request(station, locale, line=None):
    slots = {
        "station": {"name": "station", "value": station,
                    "confirmationStatus": "NONE"},
    }
    if line:
        slots["line"] = {"name": "line", "value": line,
                         "confirmationStatus": "NONE"}
    return {
        "type": "IntentRequest",
        "requestId": "req-intent",
        "locale": locale,
        "timestamp": "2026-06-26T12:00:00Z",
        "intent": {
            "name": "NextBusIntent",
            "confirmationStatus": "NONE",
            "slots": slots,
        },
    }


def route_request(origin, destination, locale):
    return {
        "type": "IntentRequest",
        "requestId": "req-intent",
        "locale": locale,
        "timestamp": "2026-06-26T12:00:00Z",
        "intent": {
            "name": "FindRouteIntent",
            "confirmationStatus": "NONE",
            "slots": {
                "origin": {"name": "origin", "value": origin,
                           "confirmationStatus": "NONE"},
                "destination": {"name": "destination", "value": destination,
                                "confirmationStatus": "NONE"},
            },
        },
    }


def speak_of(response):
    out = response.get("response", {}).get("outputSpeech", {})
    return out.get("text") or out.get("ssml") or "<no speech>"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("station", nargs="?", default="Hauptbahnhof",
                    help="stop for a 'next bus' query")
    ap.add_argument("--to", metavar="DEST",
                    help="if given, plan a route: station -> DEST")
    ap.add_argument("--line", help="filter the next-bus query to one line")
    ap.add_argument("--locale", default="en-US")
    ap.add_argument("--launch", action="store_true",
                    help="also show the launch (welcome) response")
    args = ap.parse_args()

    if args.launch:
        resp = handler(envelope(launch_request(args.locale)), None)
        print("LAUNCH :", speak_of(resp))
        print("-" * 60)

    if args.to:
        resp = handler(envelope(
            route_request(args.station, args.to, args.locale)), None)
        print(f"ASK    : from {args.station!r} to {args.to!r} ({args.locale})")
        print("ALEXA  :", speak_of(resp))
    else:
        resp = handler(envelope(
            next_bus_request(args.station, args.locale, line=args.line)), None)
        line_note = f" line {args.line}" if args.line else ""
        print(f"ASK    : next{line_note} bus from {args.station!r} ({args.locale})")
        print("ALEXA  :", speak_of(resp))


if __name__ == "__main__":
    main()
