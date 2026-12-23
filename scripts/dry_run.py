#!/usr/bin/env python3
"""Replay a past India session end to end from cached data and print PASS/FAIL per stage.

    python3 scripts/daily.py morning --dry-run        # the same replay, from the morning command
    python3 scripts/dry_run.py

Stages: scan -> news -> entry -> exit -> size -> risk -> ticket -> paper -> journal,
on the bundled INFY 5-minute chart of 15 Dec 2026 and the bundled NSE
announcements file. Everything runs offline in a temporary folder: no data
provider, no broker and no network is touched, and nothing in your own
trader/ folder is read or written. A stage that fails is printed as FAIL and
the stages that need it are printed as SKIP. Exit code 0 only when every
stage passed.

It checks that the pipeline works, not that the trade is a good one: the
replay uses a large test budget so that sizing always has room, and the
INFY setup is cost-dominated at a Rs 50,000 budget.
"""

import csv
import datetime
import gzip
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import smoke_india as smoke  # noqa: E402

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
STAGES = ("scan", "news", "entry", "exit", "size", "risk", "ticket", "paper", "journal")
NEEDS = {"entry": "scan", "exit": "entry", "size": "exit", "risk": "size", "ticket": "risk",
         "paper": "exit", "journal": "paper"}


def bars_after(chart_path, date, after_hhmm):
    """The fixture's complete 5-minute bars on `date` that close after `after_hhmm`, as CSV rows."""
    with gzip.open(chart_path, "rt", encoding="utf-8") as stream:
        res = json.load(stream)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        start = datetime.datetime.fromtimestamp(ts, IST)
        end = start + datetime.timedelta(minutes=5)
        if start.date().isoformat() != date or end.strftime("%H:%M") <= after_hhmm:
            continue
        if end.strftime("%H:%M") > "15:30":
            continue
        values = [q[k][i] for k in ("open", "high", "low", "close")]
        if any(v is None for v in values):
            continue   # a gap stays a gap: never filled
        rows.append([end.strftime("%Y-%m-%dT%H:%M:%S")] + values)
    return rows


class Replay:
    def __init__(self, work):
        self.work = work
        self.trader = os.path.join(work, "trader")
        os.makedirs(self.trader)
        self.config = os.path.join(self.trader, "config.json")
        smoke.write_json(self.config, {
            "market": "IN", "universe_file": os.path.join(smoke.ROOT, "trader-scanner", "nse_nifty50.csv"),
            "budget": 500000, "cash_buffer_pct": 0, "max_position_pct": 50, "max_open_positions": 3,
            "max_order_inr": 250000, "min_order_inr": 1, "max_loss_per_trade_inr": 500,
            "max_daily_loss_inr": 1000, "min_reward_risk": 1, "require_stop": True,
            "paper": True, "broker": "ticket_only",
        })
        self.t = smoke.TRADE_TIME
        self.plan = None

    def run(self, script, args, codes=(0,)):
        return smoke.run_script(self.work, script, args, allowed_codes=codes)

    def scan(self):
        doc = smoke.json_output(self.run("trader-scanner/scan.py", [
            "orb", "--config", self.config, "--offline", smoke.CHART, "--now", self.t,
            "--symbols", "INFY", "--min-price", "0", "--json"], (0, 1)), "scan")
        hits = [h for h in doc.get("hits", []) + doc.get("left_out_for_costs", []) if h.get("symbol") == "INFY"]
        if not hits:
            raise RuntimeError("no INFY opening-range breakout in the replay")
        cost = hits[0].get("cost_check") or {}
        return "INFY matched the opening-range rule%s" % (
            " (cost-dominated: costs %.0f%% of the risk)" % (cost["cost_share"] * 100)
            if cost.get("cost_share") is not None else "")

    def news(self):
        folder = os.path.join(self.work, "news-fixtures")
        os.makedirs(folder)
        shutil.copyfile(os.path.join(smoke.NEWS_FIXTURES, "nse-announcements.xml"),
                        os.path.join(folder, "nse-announcements.xml"))
        doc = smoke.json_output(self.run("trader-news/news.py", [
            "--tickers", "INFY", "--config", self.config, "--offline", folder, "--hours", "48",
            "--now", smoke.NEWS_TIME, "--no-sec", "--json", "--dry-run"], (0, 1)), "news")
        items = [i for i in doc.get("items", []) if "INFY" in i.get("touches", [])]
        if not items:
            raise RuntimeError("the NSE announcement for INFY was not matched")
        return "%d INFY item(s) from the cached NSE feed" % len(items)

    def entry(self):
        doc = smoke.json_output(self.run("trader-entry/entry.py", [
            "check", "INFY", "--config", self.config, "--offline", smoke.CHART, "--now", self.t,
            "--write", "--json"]), "entry")
        if doc.get("status") != "triggered":
            raise RuntimeError("entry status %r, expected triggered" % doc.get("status"))
        return "triggered at %s, %s" % (doc["trigger"]["time"], doc["trigger"].get("price"))

    def exit(self):
        doc = smoke.json_output(self.run("trader-exit/exit.py", [
            "plan", "--config", self.config, "--now", self.t, "--stop", "or-mid", "--target", "1R",
            "--write", "--json"]), "exit")
        self.plan = doc
        return "entry %s, stop %s, target %s" % (doc.get("entry"), doc.get("stop"), doc.get("target"))

    def size(self):
        doc = smoke.json_output(self.run("trader-budget/size.py", [
            "--config", self.config, "--plan", os.path.join(self.trader, "plan.json"), "--now", self.t,
            "--write", "--json"]), "size")
        if not doc.get("orders"):
            raise RuntimeError("no order proposal: %s" % (doc.get("refused") or doc.get("reason") or "refused"))
        return "%s shares" % doc["orders"][0]["qty"]

    def risk(self):
        doc = smoke.json_output(self.run("trader-risk/check.py", [
            "--config", self.config, "--now", self.t, "--json"], (0, 1)), "risk")
        bad = [r for r in doc.get("results", []) if r.get("verdict") != "PASS"]
        if bad or not doc.get("results"):
            raise RuntimeError("risk verdict %s" % ([r.get("verdict") for r in bad] or "missing"))
        return "every check passed"

    def ticket(self):
        doc = smoke.json_output(self.run("trader-broker/ticket.py", [
            "show", "--config", self.config, "--now", self.t, "--index", "1", "--json"]), "ticket")
        if not doc.get("ticket_only"):
            raise RuntimeError("the ticket is not ticket-only")
        _, out, _ = self.run("trader-broker/ticket.py", [
            "approve", "--config", self.config, "--now", self.t, "--index", "1", "--reply", "yes"])
        if "No order has been sent" not in out:
            raise RuntimeError("approval did not confirm that no order was sent")
        return "manual ticket only; no order was sent"

    def paper(self):
        p = self.plan or {}
        stamp = self.t.replace(" ", "T") + ":00"
        self.run("trader-paper/paper.py", ["init", "--config", self.config, "--now", stamp,
                                           "--capital", "500000"])
        self.run("trader-paper/paper.py", [
            "open", "--config", self.config, "--now", stamp, "--symbol", "INFY", "--qty", "1",
            "--entry", str(p["entry"]), "--stop", str(p["stop"]), "--target", str(p["target"]),
            "--setup", "orb"])
        rows = bars_after(smoke.CHART, smoke.DATE, self.t[-5:])
        if not rows:
            raise RuntimeError("no cached bars after the entry")
        path = os.path.join(self.work, "bars.csv")
        with open(path, "w", newline="", encoding="utf-8") as stream:
            w = csv.writer(stream)
            w.writerow(["time", "open", "high", "low", "close"])
            w.writerows(rows)
        doc = smoke.json_output(self.run("trader-paper/paper.py", [
            "bars", "--config", self.config, "--now", rows[-1][0], "--symbol", "INFY", "--file", path,
            "--flat-by", "15:15", "--json"]), "paper")
        if doc.get("trades"):
            t = doc["trades"][0]
            reason, net = t.get("exit_reason") or t.get("reason"), t.get("net_pnl")
        else:
            t = (doc.get("results") or [{}])[0]
            if t.get("status") != "closed":
                raise RuntimeError("the paper position did not close by the 15:15 flat-by")
            reason, net = t.get("reason"), t.get("net_pnl")
        return "closed (%s), net %s after costs for 1 share, on %d cached bars" % (reason, net, len(rows))

    def journal(self):
        doc = smoke.json_output(self.run("trader-journal/journal.py", [
            "--config", self.config, "--from", smoke.DATE, "--to", smoke.DATE, "--today", smoke.DATE,
            "--json"], (0, 1)), "journal")
        trades = doc.get("summary", {}).get("trades", doc.get("trades"))
        if isinstance(trades, list):
            trades = len(trades)
        if not trades:
            raise RuntimeError("the journal found no closed paper trade")
        return "%s trade(s) on %s" % (trades, smoke.DATE)


def run(out=print):
    """Run every stage; return (exit code, [(stage, status, text)])."""
    results, status = [], {}
    with tempfile.TemporaryDirectory(prefix="day-trader-dry-run-") as work:
        replay = Replay(work)
        out("Dry run: replaying %s (INFY, cached 5-minute bars, offline; no provider, broker or network)."
            % smoke.DATE)
        for stage in STAGES:
            need = NEEDS.get(stage)
            if need and status.get(need) != "PASS":
                status[stage], text = "SKIP", "needs %s" % need
            else:
                try:
                    text = getattr(replay, stage)()
                    status[stage] = "PASS"
                except Exception as exc:   # every failure is reported, none is hidden
                    status[stage], text = "FAIL", str(exc).strip().splitlines()[0][:300]
            results.append((stage, status[stage], text))
            out("  %-4s  %-7s %s" % (status[stage], stage, text))
    passed = sum(1 for _, s, _ in results if s == "PASS")
    out("Dry run: %d of %d stages passed.%s" % (passed, len(STAGES),
                                                "" if passed == len(STAGES) else " Fix the FAIL before trading."))
    return (0 if passed == len(STAGES) else 1), results


if __name__ == "__main__":
    sys.exit(run()[0])
