import json
import os
import re
import unittest

from _load import ROOT

# v2, the day-trading pack and its research/simulation skills
SKILLS = ["trader-scanner", "trader-news", "trader-entry", "trader-exit", "trader-timemachine",
          "trader-risk", "trader-budget", "trader-broker", "trader-alerts", "trader-analyst",
          "trader-pelosi", "trader-swing", "trader-paper", "trader-journal"]
ABOUT = ("14 Claude skills for trading Indian markets (NSE first, BSE where supported): scan charts, track news, "
         "time entries and exits, plan swing trades with Indian costs, paper trade and keep a journal.")
README_ABOUT = ABOUT
# skills on the way to an order carry the safety block
ORDER_PATH = ["trader-scanner", "trader-entry", "trader-exit", "trader-timemachine", "trader-budget",
              "trader-pelosi", "trader-risk", "trader-broker", "trader-alerts"]
V1_ONLY = ["trader-copycat", "trader-screener", "trader-tax", "trader-rebalance"]


def frontmatter(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return (m.group(1) if m else ""), text


def ignored_root_names():
    """Root entries the project's .gitignore names with a leading slash (local, never committed)."""
    import fnmatch
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
        pats = [ln.strip()[1:].rstrip("/") for ln in fh
                if ln.strip().startswith("/") and "/" not in ln.strip()[1:].rstrip("/")]
    return set(n for n in os.listdir(ROOT) if any(fnmatch.fnmatch(n, p) for p in pats))


def every_text_file():
    skip_root = ignored_root_names()
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")
                   and not (base == ROOT and d in skip_root)]
        if base == ROOT:
            files = [f for f in files if f not in skip_root]
        for f in files:
            if f.endswith((".md", ".py", ".json", ".csv", ".txt", ".xml")) or f == "LICENSE":
                yield os.path.join(base, f)


class Repo(unittest.TestCase):
    def test_fourteen_skill_folders_at_the_root(self):
        found = sorted(d for d in os.listdir(ROOT)
                       if os.path.isfile(os.path.join(ROOT, d, "SKILL.md")))
        self.assertEqual(found, sorted(SKILLS))

    def test_paper_account_state_is_git_ignored(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
            ignored = fh.read().splitlines()
        self.assertIn("/trader/paper/state.json", ignored)
        self.assertIn("/trader/paper/.paper-state-*.tmp", ignored)

    def test_root_matches_the_reel(self):
        skip = ignored_root_names()  # local files such as a session handoff or trader/ data
        root = sorted(d for d in os.listdir(ROOT)
                      if not d.startswith(".git") and d != "__pycache__" and d not in skip)
        self.assertEqual(root, sorted([".claude-plugin", "LICENSE", "README.md", "market_config.py", "market_cache.py",
                                       "market_calendar_data.py", "market_context.py", "market_costs.py", "market_data.py",
                                       "market_indicators.py", "market_sectors.py", "trade_scoring.py", "trade_setup.py", "market_yahoo.py", "market_angelone.py", "scripts",
                                       "tests", "OVERNIGHT", "OVERNIGHT2", "OVERNIGHT3", "docs"] + SKILLS))

    def test_local_handoff_and_data_are_ignored(self):
        names = {"SESSION_HANDOFF.txt", "trader"}
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        for n in names:
            self.assertTrue("/" + n in lines or "/" + n + "/" in lines, n)

    def test_frontmatter_name_and_description(self):
        for s in SKILLS:
            fm, text = frontmatter(os.path.join(ROOT, s, "SKILL.md"))
            self.assertIn("name: %s\n" % s, fm + "\n", s)
            self.assertRegex(fm, r"description: ", s)
            self.assertGreater(len(fm), 200, "%s description is too thin" % s)
            self.assertGreater(len(text.splitlines()), 60, s)

    def test_order_path_skills_carry_the_safety_rule(self):
        for s in ORDER_PATH:
            _, text = frontmatter(os.path.join(ROOT, s, "SKILL.md"))
            low = " ".join(text.lower().split())
            self.assertIn("not financial advice", low, s)
            self.assertIn("yes", low, s)

    def test_plugin_manifest_points_at_the_root_skills(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as fh:
            plugin = json.load(fh)
        self.assertEqual(plugin["name"], "day-trader-skill")
        self.assertEqual(plugin["skills"], "./")
        self.assertEqual(plugin["description"], ABOUT)
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as fh:
            market = json.load(fh)
        self.assertEqual(market["name"], "day-trader-skill")
        self.assertEqual(market["plugins"][0]["name"], "day-trader-skill")
        # the India adaptation installs from its own repository and credits the original under MIT
        repo = "https://github.com/vrath1708-lab/day-trader-skill"
        self.assertEqual((plugin["homepage"], plugin["repository"], plugin["author"]["name"]),
                         (repo, repo, "vrath1708-lab"))
        self.assertEqual((market["owner"]["name"], market["plugins"][0]["homepage"]), ("vrath1708-lab", repo))
        with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as fh:
            licence = fh.read()
        self.assertIn("Copyright (c) 2026 Jake Schincariol", licence)
        self.assertIn("Copyright (c) 2026 vrath1708-lab", licence)

    def test_the_india_example_config_loads_in_rupees(self):
        import market_config
        saved = market_config.current()
        try:
            cfg = market_config.load_config(os.path.join(ROOT, "trader-budget", "config.india.example.json"))
        finally:
            market_config.configure(saved)
        self.assertEqual((cfg["market"], cfg["exchange"], cfg["broker"], cfg["paper"]), ("IN", "NSE", "ticket_only", True))
        self.assertEqual((cfg["budget"], cfg["max_loss_per_trade_inr"], cfg["flat_by"]), (50000, 500, "15:15"))
        with open(os.path.join(ROOT, "trader-budget", "config.india.example.json"), encoding="utf-8") as fh:
            self.assertFalse([k for k in json.load(fh) if k.endswith("_usd")])

    def test_readme_carries_the_reel_copy(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = " ".join(fh.read().split())
        self.assertTrue(readme.startswith("# The Day Trader skill"))
        for line in (README_ABOUT,
                     "https://github.com/vrath1708-lab/day-trader-skill install skill",
                     "/plugin marketplace add vrath1708-lab/day-trader-skill",
                     "adaptation of Jake Schincariol's",
                     "/plugin install day-trader-skill@day-trader-skill",
                     "## Fine print"):
            self.assertIn(line, readme)
        for s in SKILLS:
            self.assertIn("/" + s, readme, s)

    def test_no_em_dashes_and_no_personal_email(self):
        for path in every_text_file():
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            rel = os.path.relpath(path, ROOT)
            if not rel.startswith(os.path.join("tests", "fixtures")):  # fixtures are real data, kept as published
                self.assertNotIn("\u2014", text, rel)
            self.assertNotIn("jakeschincariol" + "@" + "gmail.com", text, rel)  # built, so this file passes too

    def test_no_v1_only_skill_is_left_behind(self):
        for path in every_text_file():
            rel = os.path.relpath(path, ROOT)
            if rel.startswith("tests" + os.sep) or rel == "README.md":
                continue  # the README points v1 users to the v1 commit
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            for old in V1_ONLY:
                self.assertNotIn(old, text, rel)

    def test_every_tool_runs_on_python_3_8(self):
        # no 3.9+ only modules or syntax in the tools (the README promises 3.8)
        for s in SKILLS:
            folder = os.path.join(ROOT, s)
            for f in os.listdir(folder):
                if not f.endswith(".py"):
                    continue
                with open(os.path.join(folder, f), encoding="utf-8") as fh:
                    src = fh.read()
                for bad in ("import zoneinfo", "from zoneinfo", ".removeprefix(", ".removesuffix(",
                            "match ", "list[", "dict[", "tuple["):
                    if bad == "match ":
                        self.assertNotRegex(src, r"(?m)^\s+match \w+.*:$", "%s/%s" % (s, f))
                    elif bad.endswith("["):
                        self.assertNotRegex(src, r"(?<![\w.])%s" % re.escape(bad), "%s/%s" % (s, f))
                    else:
                        self.assertNotIn(bad, src, "%s/%s" % (s, f))

    def test_day_trading_limits_ship_in_the_example_config(self):
        with open(os.path.join(ROOT, "trader-budget", "config.example.json")) as fh:
            cfg = json.load(fh)
        for k in ("market", "max_loss_per_trade_usd", "max_daily_loss_usd", "max_trades_per_day",
                  "max_open_positions", "min_reward_risk", "require_stop", "no_entries_after", "flat_by"):
            self.assertIn(k, cfg, k)
        self.assertIn(cfg["market"], ("US", "IN"))
        self.assertIs(cfg["require_stop"], True)
        self.assertIs(cfg.get("allow_short", False), False)
        self.assertIs(cfg.get("allow_margin", False), False)

    def test_paper_trading_is_the_default(self):
        with open(os.path.join(ROOT, "trader-budget", "config.example.json")) as fh:
            cfg = json.load(fh)
        self.assertIs(cfg["paper"], True)
        self.assertIs(cfg.get("allow_options", False), False)


class EveryScriptStartsStandalone(unittest.TestCase):
    """Each tool must run as `python trader-x/x.py` from any folder, not only under the test loader."""

    def test_help_runs_in_a_fresh_isolated_process(self):
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as cwd:
            for skill in SKILLS:
                folder = os.path.join(ROOT, skill)
                scripts = [f for f in os.listdir(folder) if f.endswith(".py")]
                self.assertEqual(len(scripts), 1, skill)
                path = os.path.join(folder, scripts[0])
                run = subprocess.run([sys.executable, "-I", path, "--help"], cwd=cwd,
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, "%s --help failed:\n%s" % (skill, run.stderr[-800:]))
                self.assertIn("usage", run.stdout.lower(), skill)

    def test_help_runs_through_a_linked_skill_folder(self):
        """Installed as links in ~/.claude/skills, a tool must still find the shared modules."""
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as skills:
            link = os.path.join(skills, "trader-paper")
            try:
                if os.name == "nt":
                    made = subprocess.run(["cmd", "/c", "mklink", "/J", link, os.path.join(ROOT, "trader-paper")],
                                          capture_output=True, text=True)
                    if made.returncode:
                        self.skipTest("cannot create a junction here")
                else:
                    os.symlink(os.path.join(ROOT, "trader-paper"), link)
            except OSError:
                self.skipTest("cannot create a link here")
            try:
                run = subprocess.run([sys.executable, "-I", os.path.join(link, "paper.py"), "--help"],
                                     cwd=skills, capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr[-800:])
            finally:
                if os.name == "nt":
                    os.rmdir(link)       # removes the junction only, never the target
                else:
                    os.unlink(link)


if __name__ == "__main__":
    unittest.main()
