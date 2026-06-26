# TüBus Times — Alexa Skill

An Alexa custom skill that tells you the **next bus departures from a Tübingen
stop**, with live (real-time) delays.

> "Alexa, ask TüBus Times when is the next bus from Hauptbahnhof"
>
> *"Next departures from Tübingen, Hauptbahnhof: Bus line 18 towards Hagelloch
> is leaving now, about one minute late. Bus line 21 in one minute. …"*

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
# English
conda run -n alexa python test_local.py "Hauptbahnhof"
conda run -n alexa python test_local.py "Lustnauer Tor" --launch

# German locale
conda run -n alexa python test_local.py "Wilhelmstraße" --locale de-DE
```

> Note: use `python`, not `python3`, with `conda run -n alexa` — on this machine
> `python3` resolves to the system interpreter, while `python` is the env's 3.11.

You can also exercise just the API client:

```bash
conda run -n alexa python -c "import sys; sys.path.insert(0,'lambda'); \
import efa_client as e; s,d = e.next_buses('Hauptbahnhof'); \
print(s.name); [print(x.mode_label, x.line, '->', x.direction, x.when.strftime('%H:%M')) for x in d]"
```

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

One custom intent, `NextBusIntent`, with a single `AMAZON.SearchQuery` slot
`{station}`. Sample utterances include:

- "when is the next bus from `{station}`"
- "next departure from `{station}`"
- "wann fährt der nächste Bus von `{station}`"

## Limitations / ideas

- Returns the next 3 departures (`MAX_RESULTS` in `lambda_function.py`).
- Buses are preferred; if a stop has no buses it falls back to trains/trams.
- Could add a `{line}` slot to filter (e.g. "next line 5 from Hauptbahnhof"),
  or account linking to remember a home stop.
