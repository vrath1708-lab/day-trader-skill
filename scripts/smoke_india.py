#!/usr/bin/env python3
"""Run the India workflow offline using a captured Yahoo NSE chart fixture."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Sequence, Tuple


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
CHART = os.path.join(FIXTURES, "trader-india", "INFY.NS-60d5m.json.gz")
NEWS_FIXTURES = os.path.join(FIXTURES, "trader-news")
DATE = "2026-12-15"
TRADE_TIME = DATE + " 11:30"   # the 11:25 bar has just closed above the range high
NEWS_TIME = DATE + " 16:00"


def run_script(
    cwd: str,
    script: str,
    args: Sequence[str],
    allowed_codes: Tuple[int, ...] = (0,),
) -> Tuple[int, str, str]:
    command = [sys.executable, os.path.join(ROOT, script)] + list(args)
    result = subprocess.run(
        command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        universal_newlines=True)
    if result.returncode not in allowed_codes:
        raise RuntimeError(
            "%s failed (%d)\nstdout:\n%s\nstderr:\n%s" %
            (script, result.returncode, result.stdout, result.stderr))
    return result.returncode, result.stdout, result.stderr


def json_output(result: Tuple[int, str, str], script: str) -> Dict[str, Any]:
    try:
        doc = json.loads(result[1])
    except ValueError as exc:
        raise RuntimeError("%s did not print valid JSON: %s\n%s" %
                           (script, exc, result[1]))
    if not isinstance(doc, dict):
        raise RuntimeError("%s did not print a JSON object" % script)
    return doc


def write_json(path: str, doc: Dict[str, Any]) -> None:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(doc, stream, indent=2)
        stream.write("\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    if argv:
        print("usage: python scripts/smoke_india.py", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="day-trader-india-smoke-") as work:
        trader = os.path.join(work, "trader")
        os.makedirs(trader)
        config_path = os.path.join(trader, "config.json")
        config = {
            "market": "IN",
            "universe_file": os.path.join(ROOT, "trader-scanner", "nse_nifty50.csv"),
            "budget": 500000,
            "cash_buffer_pct": 0,
            "max_position_pct": 50,
            "max_open_positions": 3,
            "max_order_inr": 250000,
            "min_order_inr": 1,
            "max_loss_per_trade_inr": 500,
            "max_daily_loss_inr": 1000,
            "min_reward_risk": 1,
            "require_stop": True,
            "paper": True,
            "broker": "ticket_only",
        }
        write_json(config_path, config)

        scan = json_output(run_script(work, "trader-scanner/scan.py", [
            "orb", "--config", config_path, "--offline", CHART, "--now", TRADE_TIME,
            "--symbols", "INFY", "--min-price", "0", "--json",
        ], allowed_codes=(0, 1)), "trader-scanner")
        left_out = [hit for hit in scan.get("left_out_for_costs", []) if hit.get("symbol") == "INFY"]
        if not left_out and not any(hit.get("symbol") == "INFY" for hit in scan.get("hits", [])):
            raise RuntimeError("trader-scanner did not find the fixture's INFY opening-range breakout")
        if left_out:
            # The India cost filter: on this tight range costs are >= max_cost_share of the or-mid risk.
            print("scanner: INFY matched the opening-range setup (left out for costs: %.1f%% of the or-mid "
                  "risk; the chain goes on to show the warnings)" % (left_out[0]["cost_check"]["cost_share"] * 100))
        else:
            print("scanner: INFY matched the opening-range setup")

        offline_news = os.path.join(work, "news-fixtures")
        os.makedirs(offline_news)
        shutil.copyfile(os.path.join(NEWS_FIXTURES, "nse-announcements.xml"),
                        os.path.join(offline_news, "nse-announcements.xml"))
        news_result = run_script(work, "trader-news/news.py", [
            "--tickers", "INFY", "--config", config_path, "--offline", offline_news,
            "--hours", "48", "--now", NEWS_TIME, "--no-sec", "--json",
        ], allowed_codes=(0, 1))
        news = json_output(news_result, "trader-news")
        if not any(item.get("source") == "NSE" and "INFY" in item.get("touches", [])
                   for item in news.get("items", [])):
            raise RuntimeError("trader-news did not match the real NSE INFY announcement fixture")
        print("news: matched the NSE announcement fixture; SEC was disabled")

        entry = json_output(run_script(work, "trader-entry/entry.py", [
            "check", "INFY", "--config", config_path, "--offline", CHART,
            "--now", TRADE_TIME, "--write", "--json",
        ]), "trader-entry")
        if entry.get("symbol") != "INFY" or entry.get("status") != "triggered":
            raise RuntimeError("trader-entry did not return a triggered bare NSE symbol")
        print("entry: INFY triggered at %s" % entry["trigger"]["time"])

        exit_plan = json_output(run_script(work, "trader-exit/exit.py", [
            "plan", "--config", config_path, "--now", TRADE_TIME,
            "--stop", "or-mid", "--target", "1R", "--write", "--json",
        ]), "trader-exit")
        if exit_plan.get("symbol") != "INFY":
            raise RuntimeError("trader-exit did not preserve the NSE symbol")
        print("exit: stop and target saved in INR")

        replay = json_output(run_script(work, "trader-timemachine/timemachine.py", [
            "run", "--config", config_path, "--plan", os.path.join(trader, "plan.json"),
            "--offline", CHART, "--now", TRADE_TIME, "--replays", "25", "--write", "--json",
        ]), "trader-timemachine")
        if not replay.get("mc") or replay.get("mc", {}).get("quantity") != 1:
            raise RuntimeError("trader-timemachine did not produce its India replay result")
        print("timemachine: produced gross and net results for the India profile")

        budget = json_output(run_script(work, "trader-budget/size.py", [
            "--config", config_path, "--plan", os.path.join(trader, "plan.json"),
            "--now", TRADE_TIME, "--write", "--json",
        ]), "trader-budget")
        if not budget.get("orders"):
            raise RuntimeError("trader-budget did not create an order proposal")
        print("budget: sized %s whole shares" % budget["orders"][0]["qty"])

        risk = json_output(run_script(work, "trader-risk/check.py", [
            "--config", config_path, "--now", TRADE_TIME, "--json",
        ]), "trader-risk")
        if any(result.get("verdict") != "PASS" for result in risk.get("results", [])):
            raise RuntimeError("trader-risk did not pass the smoke proposal")
        print("risk: exact order passed the configured INR checks")

        ticket = json_output(run_script(work, "trader-broker/ticket.py", [
            "show", "--config", config_path, "--now", TRADE_TIME, "--index", "1", "--json",
        ]), "trader-broker show")
        if not ticket.get("ticket_only") or ticket.get("ticket", {}).get("symbol") != "INFY":
            raise RuntimeError("trader-broker did not produce an India ticket-only result")
        _, approval, _ = run_script(work, "trader-broker/ticket.py", [
            "approve", "--config", config_path, "--now", TRADE_TIME,
            "--index", "1", "--reply", "yes",
        ])
        if "No order has been sent" not in approval:
            raise RuntimeError("ticket approval did not confirm that no order was sent")
        print("broker: approved manual MIS ticket; no order was sent")

    print("India smoke test passed (offline; no broker connection or order submission).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
