# TüBus Times — Alexa Skill

An Alexa custom skill for Tübingen public transport. It can:

1. **Next departures from a stop** — with live (real-time) delays.
2. **Plan a route between two stops** — departure/arrival times, duration,
   lines to take and number of changes.

> "Alexa, ask TüBus Times when is the next bus from Hauptbahnhof"
>
> *"Next departures from Tübingen, Hauptbahnhof: Bus line 18 towards Hagelloch
> is leaving now, about one minute late. Bus line 21 in one minute. …"*

> "Alexa, ask TüBus Times for the route from Hauptbahnhof to Lustnauer Tor"
>
> *"Connections from Tübingen, Hauptbahnhof to Tübingen, Lustnauer Tor: At 16:19
> take Bus line 16 towards Hagellocher Weg, arriving at 16:22, 3 minutes, no
> changes. …"*

## Data source

Departures come from the **EFA-BW / bwegt** public-transport service
(`https://www.efa-bw.de/nvbw`). EFA is the official trip-planning backend for
Baden-Württemberg and covers both Deutsche Bahn regional trains *and* the local
Tübingen city buses (TüBus). **No API key or registration is required.**

Two endpoints are used (see [lambda/efa_client.py](lambda/efa_client.py)):

| Endpoint | Purpose |
| --- | --- |
| `XML_STOPFINDER_REQUEST` | resolve a spoken stop name → EFA stop id |
| `XML_DM_REQUEST`         | live departure monitor for that stop |
| `XML_TRIP_REQUEST2`      | journey planning between two stop ids |

Searches are biased to Tübingen, so a bare "Hauptbahnhof" resolves to the
Tübingen stop rather than another city's.

## Project layout

```
.
├── lambda/                       # the skill's AWS Lambda function
│   ├── lambda_function.py        #   ask-sdk handlers (handler = lambda_function.handler)
│   ├── efa_client.py             #   EFA-BW API client (standalone, testable)
│   └── requirements.txt
├── skill-package/                # ASK skill definition (deploy with ask-cli)
│   ├── skill.json                #   manifest (en-US + de-DE)
│   └── interactionModels/custom/
│       ├── en-US.json
│       └── de-DE.json
└── test_local.py                 # run the skill locally, no AWS needed
```

## Run / test locally (conda env `alexa`)

The `alexa` conda env already has the dependencies installed
(`ask-sdk-core`, `requests`). No AWS account needed — `test_local.py` feeds a
synthetic Alexa request envelope through the real handler.

```bash
# Next bus from a stop
conda run -n alexa python test_local.py "Hauptbahnhof"
conda run -n alexa python test_local.py "Lustnauer Tor" --launch

# Route between two stops (--to)
conda run -n alexa python test_local.py "Hauptbahnhof" --to "Lustnauer Tor"

# German locale
conda run -n alexa python test_local.py "Wilhelmstraße" --locale de-DE
conda run -n alexa python test_local.py "WHO Ulmenweg" --to "Hauptbahnhof" --locale de-DE
```

> Note: use `python`, not `python3`, with `conda run -n alexa` — on this machine
> `python3` resolves to the system interpreter, while `python` is the env's 3.11.

You can also exercise just the API client:

```bash
conda run -n alexa python -c "import sys; sys.path.insert(0,'lambda'); \
import efa_client as e; s,d = e.next_buses('Hauptbahnhof'); \
print(s.name); [print(x.mode_label, x.line, '->', x.direction, x.when.strftime('%H:%M')) for x in d]"
```

## Testing the deployed skill (and the Alexa+ caveat)

The classic **Test → Alexa Simulator** stopped routing to in-development custom
skills once an account moves to **Alexa+** (the generative assistant): it answers
queries with its own model and replies *"… is not supported on this device"*
instead of invoking the skill. That's a platform routing limitation, **not** a
bug in this skill.

To test the live Lambda regardless, use **Test → Manual JSON**, which sends a
request straight to the skill endpoint, bypassing NLU / Alexa+. Ready-made
request envelopes are in [sample-requests/](sample-requests/):

| File | Exercises |
| --- | --- |
| `launch.json`     | `LaunchRequest` → welcome prompt |
| `next_bus.json`   | `NextBusIntent` (station = Hauptbahnhof) |
| `find_route.json` | `FindRouteIntent` (Hauptbahnhof → Lustnauer Tor) |

Paste one into the Manual JSON box and send; a `SUCCESSFUL` result with the
expected `outputSpeech` confirms the skill works. By voice, the most reliable
trigger today is an explicit `"Alexa, open tubus times"` on a **classic** Echo
registered to the developer account.

> Note: the Alexa-hosted Lambda runs **Python 3.8**, so the code avoids 3.9+ only
> features (e.g. `zoneinfo`); `now_local()` computes the CET/CEST offset with
> plain `datetime`.

## Deploy to Alexa

Requires the [ASK CLI](https://developer.amazon.com/en-US/docs/alexa/smapi/quick-start-alexa-skills-kit-command-line-interface.html)
(`npm i -g ask-cli`) and an Amazon Developer account.

```bash
ask configure          # one-time: log in
ask deploy             # uploads skill-package/ and packages lambda/
```

`ask deploy` builds the Lambda from `lambda/` (installing `requirements.txt`),
creates the interaction models, and links them. After deploying, test in the
[Alexa Developer Console](https://developer.amazon.com/alexa/console/ask)
simulator or on any Echo device registered to your account.

### Deploying the Lambda by hand (alternative)

```bash
cd lambda
pip install -r requirements.txt -t .
zip -r ../tubus-skill.zip .          # upload to an AWS Lambda (Python 3.11)
# handler = lambda_function.handler
```

Then point your skill's endpoint at that Lambda's ARN in the console.

## Voice model

Invocation names: **"tubus times"** (en-US) / **"tübus zeiten"** (de-DE).

Two custom intents:

- **`NextBusIntent`** — one `AMAZON.SearchQuery` slot `{station}`, e.g.
  "when is the next bus from `{station}`", "wann fährt der nächste Bus von
  `{station}`".
- **`FindRouteIntent`** — `{origin}` and `{destination}`, e.g. "from `{origin}`
  to `{destination}`", "von `{origin}` nach `{destination}`".

> Why not `AMAZON.SearchQuery` for the route slots? Alexa allows only **one**
> `AMAZON.SearchQuery` slot per intent, so `FindRouteIntent` uses a custom,
> *extensible* slot type `TUEBINGEN_STOP` (seeded with ~30 well-known stops for
> strong recognition; unlisted stops still pass through as spoken text).

## Limitations / ideas

- Reads out the next 3 departures and 2 route options (`MAX_RESULTS` /
  `ROUTE_RESULTS` in `lambda_function.py`).
- Buses are preferred for departures; if a stop has no buses it falls back to
  trains/trams. Routes use whatever mode EFA returns (bus, train, walk legs).
- Stop names are fuzzy-matched by EFA, so an unrecognised name may resolve to
  the nearest-sounding stop rather than erroring.
- Could add a `{line}` slot to filter (e.g. "next line 5 from Hauptbahnhof"),
  or account linking to remember a home stop.
