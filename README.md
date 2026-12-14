# TrainOdds

Can I trust my train, or should I take the earlier one? TrainOdds answers this
for any route in Germany. It goes through more than a year of real delays and
works out when you would have arrived on each of those days.

You enter when you want to arrive, and it tells you the latest train that is
reliable enough for you, and how much time the safer choice costs you.

![The question, the advice and all trains that would be in time](docs/images/question.png)

Everything runs on your own computer. Your routes are only remembered in
your browser. They are only sent somewhere if you click the link to bahn.de.

## What it can answer

- **Which train should I take**, and how much later could I leave if I accepted the risk of getting late?
- **Where should I change?** The app finds the best stations itself, for up to two
  changes.
- **What if it goes wrong?** How late you usually are then, and why.
- **When will I really arrive**, for example on 9 of 10 days?
- **Is there a pattern?** By day of the week, by month, over the last 60 days and after a bad day, with a note on whether it could be mere chance.

![One train in detail: arrival times, days of the week, months and every single day](docs/images/details.png)

## Run it

Requires Python 3.11 or newer.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt
```

```bash
.venv/bin/python -m trainodds
```

This opens the page in your browser. At first it uses the small example data
in `examples/`: all trains between Frankfurt, Cologne and Bonn. The page doesn't
need an internet connection.


### All of Germany

```bash
.venv/bin/python -m trainodds update
```

This looks up which months are published in
[piebro/deutsche-bahn-data](https://huggingface.co/datasets/piebro/deutsche-bahn-data).
The first time, it gets
the last twelve months, about 360 MB each. 
They are checked, made smaller and
sorted by station, which needs about 270 MB per month in the end.

Run the same command once a month. It only gets what is new. This is also the way
to get the new timetable, which starts every December.

After that, the app uses your data by itself. Two more commands are optional:

| Command | What it does | Time |
|---|---|---|
| `python -m trainodds train` | Trains the model that helps out with new trains. Needs four months | 1–2 minutes |
| `python -m trainodds backtest` | Checks whether the advice comes true, see below. Needs six months | 3 minutes |

Use `--demo` to see the example data and `--port` for another port. If you
downloaded files yourself, put them into `data/` and run
`python -m trainodds prepare`.

## Using it

| Setting | What it does |
|---|---|
| Arrival | Finds the latest train that gets you there in time |
| Departure | Finds the train that gets you there first, counting the real delays |
| Acceptable delay | How many minutes late are still fine |
| Reliability | On how many days it has to work |
| From, To | Can be several stations, such as Köln Hbf and Köln Messe/Deutz |
| Changes | Up to two, or direct trains only. You also set how long you need to change |
| + Save this route | Keeps all settings under a name, such as "To work" |

**Click a train** to see the journey step by step: how punctual each train is, how
often each change works, and which part is the weak point. A link opens the same route
and time on bahn.de.

**Earlier trains**, **Later trains** and **Whole day** show the delays of all other
trains, whatever time you picked. This takes a few seconds, and up to 20 on an S-Bahn
line with hundreds of trains a day.

![The whole day from Frankfurt to Cologne](docs/images/day.png)

## How it works

**It replays every past day.** You go to the platform for your train. If it is
cancelled or very late, you take whatever promises to be there first, going only by
the delays known at that moment. What counts is when you would have
arrived, not how late the train was.

**It finds the changes.** The app searches the last week of the timetable for all
connections with up to two changes and keeps the stations that are part of the best
ones. One more change has to save at least 10 minutes. If you miss a connection, you
wait at that station for the next train that really came.

**A model helps out with new trains.** 5 of 5 days on time doesn't mean 100%. So a
model adds what it has learned from tens of thousands of other routes, and counts as
much as 12 days of experience. After about 100 days it makes almost no difference. It
isn't used for routes with a change or for the example data.

**Differences can be luck.** Fridays are only called worse than Mondays if chance
would produce such a difference in fewer than 1 of 20 cases (chi-squared test or
Fisher's exact test).

**The data has gaps.** A train nobody reported as late counts as on time, reports that
can't be true are corrected, and some hours are missing, mostly in July 2026.

### Does the advice come true?

The app gave its advice for 2,000 random direct routes without knowing the last two
months. This is what really happened in them:

| Reliability | Arrival: the app promised | In time | Departure: there by the promised time |
|---|---|---|---|
| 8 of 10 days | 94.7% | 94.6% | 81.1% |
| 9 of 10 days | 96.5% | 96.4% | 90.2% |
| 19 of 20 days | 97.8% | 97.7% | 95.1% |
| 49 of 50 days | 99.0% | 98.9% | 97.9% |

For an arrival time, the promise is usually higher than what you asked for, because the
next train would be too late. These are averages: for the few trains that are late very
often, the app was off by 4 to 5 percentage points.

A one-time test with changes, on about 200 random routes, gave a similar picture: for
9 of 10 days, the app promised 94.5%, and 93.6% came true.

## What it can't know

- Today's disruptions. Always check the live timetable as well.
- The new timetable. It changes every December, so the first weeks after that
  still show the old trains until there is new data.
- What you would really have done, such as taking another route or working from home.

## Tests

```bash
.venv/bin/python -m unittest
```

They use small invented timetables where the right answer is known: cancelled
trains, where to change, missed connections, trains around midnight, several stations
in one city, the advice, the list of the whole day, the statistics, interrupted
downloads, and wrong input to the server. This takes a few seconds and needs no
internet connection.

## Project layout

| Path | Contents |
|---|---|
| `trainodds/update.py` | Downloads new months |
| `trainodds/prepare.py` | Makes the downloaded files small and quick to search |
| `trainodds/legs.py` | Finds all trains between two places |
| `trainodds/routes.py` | Finds out where to change |
| `trainodds/replay.py` | Goes through the past days |
| `trainodds/model.py` | The model and its test |
| `trainodds/backtest.py` | Checks whether past advice came true |
| `trainodds/service.py` | Puts the answer together and gives the advice |
| `trainodds/server.py` | The web server, only reachable from your own computer |
| `trainodds/web/` | The page, without any libraries |
| `examples/` | Trains between Frankfurt, Cologne and Bonn, November 2025 to November 2026 |
| `tests/` | Tests |

## Credits

The delays come from Deutsche Bahn
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) and were collected by
Piet Brömmel in [deutsche-bahn-data](https://github.com/piebro/deutsche-bahn-data).
The files in `examples/` are a small, rearranged part of them, under the same
license. This project isn't connected to Deutsche Bahn.

## License

TrainOdds is free software, licensed under the
[GNU General Public License v3.0](LICENSE). You may use, change and share it;
if you distribute a program based on it, that program must also be released
under the GPLv3 with its source code.
