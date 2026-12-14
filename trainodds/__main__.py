import argparse
import webbrowser
from pathlib import Path

ROOT = Path(__file__).parent.parent
DATA, EXAMPLES = ROOT / "data", ROOT / "examples"


def need_months(count: int) -> None:
    if len(list((DATA / "stops").glob("*.parquet"))) < count:
        raise SystemExit(f"This needs at least {count} months. Get them with: python -m trainodds update")


def main() -> None:
    parser = argparse.ArgumentParser(prog="trainodds", description="Which train should I take?")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "update", "prepare", "train", "backtest"],
                        help="run: open the page; update: download new months; prepare: get months ready that you downloaded yourself; "
                             "train: train the model; backtest: check whether past advice came true")
    parser.add_argument("--port", type=int, default=8321)
    parser.add_argument("--demo", action="store_true", help="use the small example data")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--yes", action="store_true", help="update: don't ask before downloading")
    options = parser.parse_args()

    if options.command == "update":
        from .update import update
        if update(DATA, options.yes):
            print("Done. If the page is open, restart TrainOdds to see the new data.")
    elif options.command == "prepare":
        from .prepare import prepare
        prepare(DATA)
    elif options.command == "train":
        from .model import train
        need_months(4)
        for row in train(DATA)["comparison"]:
            print("{days:>4} days of history: counting {counting:.4f}, model {model:.4f}, both {both:.4f}".format(**row))
    elif options.command == "backtest":
        from .backtest import backtest
        need_months(6)
        result = backtest(DATA)
        print(f"Advice given without {' and '.join(result['tested_on'])}, and what happened in these months:")
        for row in result["arrive"]:
            print("  Arrival, {goal:.0%} wanted: said {said:.1%}, was {was:.1%} ({advice} times)".format(**row))
        for row in result["leave"]:
            print("  Departure, there in time on {goal:.0%} of the days: was {was:.1%} ({advice} times)".format(**row))
        for row in result["trains"]:
            print("  All trains up to {goal:.0%}: said {said:.1%}, was {was:.1%} ({advice} trains)".format(**row))
    else:
        from .server import serve
        demo = options.demo or not list((DATA / "stops").glob("*.parquet"))
        try:
            server = serve(EXAMPLES if demo else DATA, options.port, demo)
        except OSError:
            raise SystemExit(f"Port {options.port} is in use. Maybe TrainOdds is already running? "
                             f"Otherwise try --port {options.port + 1}.") from None
        address = f"http://localhost:{options.port}"
        print(f"TrainOdds is running at {address}{' with example data' if demo else ''}. Stop it with Ctrl+C.", flush=True)
        if not options.no_browser:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
