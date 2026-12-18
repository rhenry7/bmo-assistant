# BMO's brain: how a question becomes an answer

Built in `server/brain.py` (2026-12-07). It differs from the plan below in
two ways:
- Step 4.2 uses word overlap with the examples, not an embedding model,
  because all-MiniLM isn't practical on 32-bit Pi OS.
- Step 4.4 asks Claude with web search first when `brain.cloud.apiKey` is set,
  and uses Wikipedia otherwise or if that fails.

`data/intents.json` is the matrix: every kind of question BMO handles, with
example phrasings, the details (slots) to pull out, the data it needs, and the
answer templates. This page is the logic that uses it.

The rule underneath everything: **the model never supplies facts.** Facts come
from the board's own data (weather, arrivals, ESPN) or from a lookup
(Wikipedia, cloud AI). Matching only decides *which* answer to give.

## The pipeline

```
speech → text (whisper)
  → 1. clean up        lowercase, strip "hey BMO", expand "tmrw", spoken numbers
  → 2. split           "X and Y" → two questions, when both halves match an intent
  → 3. follow-up?      short question within 60 s of the last answer → reuse context
  → 4. match intent    rules → embeddings → small LLM (JSON only) → fallback.lookup
  → 5. fill slots      day, team, route, direction, station; defaults when missing
  → 6. check data      present? fresh? if not, say so (never guess)
  → 7. answer          fill the template, spoken-form rules, at most 2–3 sentences
  → speak (Piper)
```

## 1. Clean-up

- Lowercase; remove the wake phrase ("hey BMO", "BMO,").
- Expand shorthand: tmrw → tomorrow, tonite → tonight, "gonna" stays (examples include it).
- Whisper mishears names: keep the whisper prompt seeded with the team, station
  and route names from `config.json` (the old `whisper_prompt` did this).
- Whisper's usual slips at the start of a question are undone (`MISHEARD`):
  "one is the next" / "until next" / "internet" → "when's the next", "who on
  the last" → "who won the last", "that is" → "what is", "how many days …
  Christmases" → "how many days until Christmas".
- Names whisper mangles are matched by how they sound (`sound_key`): "are snow"
  → Arsenal, "B48" → our B38. BMO then says what it took them to mean ("I
  think you meant the B 38.") so a wrong guess is obvious.

## 2. Splitting multi-part questions

Split on " and " / " also " / ", " only if **both** halves match an intent with
good confidence. "Bed-Stuy and Clinton Hill" or "Knicks and Nets score" must not
split into nonsense. Answer the parts in the order asked, one sentence each.

## 3. Follow-ups (conversation memory)

Keep the last turn for **60 seconds**: `{intent, slots, answer, items}`.

A new question is a follow-up when it is short (≤ 5 words) and either has no
intent of its own or only carries a slot:

| Follow-up | What changes | Example |
|---|---|---|
| a new slot value | keep the intent, swap that slot | "what about tomorrow?" after weather → `weather.tomorrow` |
| a new team / route | keep the intent, swap the subject | "and Arsenal?" after `sports.last` |
| a pronoun | keep the subject, new intent | "when do they play next?" → `sports.next` with the same team |
| "the other way" | flip direction | after `transit.direction` N → S |
| "and after that" | next item in the list | next arrival, next game, next day (`control.more`) |
| "can I make it" | turn the last arrival into `transit.leave` | |

After 60 seconds, or on `control.cancel`, the memory is cleared. A follow-up
with nothing to attach to gets: "More about what?"

## 4. Matching, cheapest first

1. **Rules** (instant): exact keyword sets per intent plus slot detection. If a
   rule matches with a clear winner, stop here. Most real questions end here.
2. **Embeddings** (≈ 10 ms on a Pi 4): embed every example in
   `intents.json` once at start-up (all-MiniLM). For a new question take the
   nearest examples:
   - similarity ≥ 0.75 and the top two intents differ by ≥ 0.05 → accept;
   - 0.55–0.75 → accept only if a slot backs it up (a team name for sports,
     a route for transit);
   - otherwise → next step.
3. **Small LLM, JSON only** (optional; Qwen3 0.6B with a grammar): it may only
   output `{"intent": <one of the ids>, "slots": {...}}`. Thinking off.
4. **`fallback.lookup`**: Wikipedia first sentence, or cloud AI if enabled.
   Only for something that looks like a question (a question word, or a name
   of two words); else `fallback.unclear` ("Sorry, I didn't catch that"). The
   article must share a word with the question, and for "who won …" BMO reads
   the sentence about the winner.

Before the topics: sums and unit conversions (`server/calc.py`, `math.calc`:
"what is 5 + 5", "how many ounces in a cup") are answered on the spot.

Topics are scored by their words: settling words ("game", "score", "snow",
"bus") count twice, and a question's shape ("the last/next … game", "will it
rain …", "the next … bus") adds 3, so a stray word from another topic
("who won the last are snow game") doesn't win. A sports question with no team
of ours and words BMO's sports examples don't have ("who won the last World
Cup") goes to the lookup.

When two domains tie (e.g. "is it running" could be trains or a game), ask one
short question: "The trains or the game?"

Thresholds are starting points: tune them with the `held_out_tests` in
`intents.json`.

## 5. Slots and defaults

| Slot | Resolve to | Default when missing |
|---|---|---|
| day | a real date (America/New_York); "tonight" = 18:00–06:00 | today |
| part_of_day | an hour range: morning 6–12, afternoon 12–17, evening 17–21, night 21–6 | whole day |
| team | a config team, by name, short code or alias | live game first, then today's game, then the most recent result |
| route | a config route; one letter only next to "train"/"line"/"the" | first subway route |
| direction | N / S from dest names, "uptown"/"downtown", config aliases | say both directions |
| station | config station, loose match | nearest (lowest `walkMin`) |

**Dates are resolved in code, never by the model.** This is what went wrong
before: "what day is tomorrow" was answered with today.

A team that is *not* in config plus a sports word goes to `sports.other_team`,
never to the closest configured team.

## 6. Data checks

Every intent lists what it `needs`. Before answering:

- **Missing** (not fetched yet, or the feature isn't built: status `needs-data`):
  say what BMO can't do: "I can only see today's weather so far."
- **Stale**: store a timestamp per feed. Limits: arrivals 2 min, weather 60 min,
  live scores 2 min, schedules and standings 12 h. Past the limit, refresh
  first; if that fails, answer with the age: "As of 20 minutes ago…".
- **Empty**: no arrivals, no upcoming game: say so plainly
  (each intent has a `none` answer).

## 7. Answers

- **One idea per sentence; two or three sentences at most.** Lists are cut to
  three items ("the next three games…").
- **Spoken form**: "Av" → "Avenue", "B38" → "B 38", "NYK" → "the Knicks",
  times as "7:30 PM", scores with the winner first, soccer "nil" for 0.
- **Variants**: where `answers` holds a list, pick one at random so BMO
  doesn't sound like a recording.
- **Never invent**: if a template placeholder has no value, use the intent's
  `missing`/`none` line instead of filling it.

## Data still to add (status `needs-data` in the matrix)

| Gap | Fix | Intents it unlocks |
|---|---|---|
| Forecast beyond today | Open-Meteo `forecast_days: 7`, daily `weather_code`, `precipitation_probability_max` | weather.tomorrow, weather.day, weather.week, weather.snow (other days) |
| Sunrise/sunset, wind, feels-like | Same Open-Meteo call: daily `sunrise,sunset`; current `wind_speed_10m,apparent_temperature` | weather.sun, weather.wind, better weather.wear |
| Yesterday's weather | Open-Meteo `past_days: 1` | weather.compare |
| Records and standings | ESPN `/{sport}/{league}/teams/{id}`: `record.items[0].summary`, `standingSummary` (soccer needs `eng.1`, not `all`) | sports.record |
| More games | Keep the next 3 and last 5 games from the schedule already fetched | sports.schedule, sports.form |
| TV channel | `competitions[].broadcasts` in the schedule already fetched | sports.watch |
| Walk times | `walkMin` (and optional `bufferMin`) per station/stop in `config.json` | transit.leave, transit.compare, briefing.leaving |
| Planned weekend work | Keep MTA alerts active in the next 3 days instead of dropping them | transit.weekend |
| Name aliases | Optional `aliases` in `config.json` ("gunners", "queens" → Court Sq) | better team/direction matching |

## Testing

`intents.json` contains three test sets:

- `held_out_tests`: phrasings *not* in the examples; each must land on the right intent.
- `followup_examples`: two-turn conversations.
- `multi_intent_examples`: questions that must split.

Run any matcher (rules alone, embeddings, Qwen, Gemma) against them and compare
the accuracy, on the Mac first, then on the Pi.

`data/misheard.json` holds what whisper really wrote on BMO, what was meant and
where it should land, plus questions near them that must keep working; the
`Misheard` tests run all of them. To find new ones:
`/usr/bin/python3 scripts/questions-from-log.py --pi` (or log files) lists every
question BMO answered that isn't in it yet.
