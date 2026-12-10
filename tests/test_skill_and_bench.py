import filecmp
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from bench.cases import build_cases, preserved, assignments, header
from bench.llm_fixer import extract_code, make_ollama_fixer
from rtllint import lint, repair_loop, rule_based_fix

ROOT = os.path.join(os.path.dirname(__file__), "..")
PLUGIN = os.path.join(ROOT, "rtl-lint-guard-plugin")
SKILL = os.path.join(PLUGIN, "skills", "rtl-lint-guard")
CHECK = os.path.join(SKILL, "scripts", "check.py")
HOOK = os.path.join(SKILL, "scripts", "hook.py")
BAD = os.path.join(ROOT, "examples", "bad_counter.v")
GOOD = os.path.join(ROOT, "examples", "good_counter.v")


def run(script, *args, stdin=None):
    return subprocess.run([sys.executable, script, *args], input=stdin, capture_output=True, text=True, timeout=30)


class SkillBundleTests(unittest.TestCase):
    def test_bundled_checker_is_identical_to_source(self):
        for name in ("__init__.py", "lint.py", "fix.py"):
            self.assertTrue(filecmp.cmp(os.path.join(ROOT, "rtllint", name),
                                        os.path.join(SKILL, "scripts", "rtllint", name), shallow=False),
                            f"skill copy of rtllint/{name} is stale; re-copy it")

    def test_skill_md_frontmatter(self):
        text = open(os.path.join(SKILL, "SKILL.md")).read()
        self.assertTrue(text.startswith("---\nname: rtl-lint-guard\ndescription: "))
        self.assertLess(len(text.split("---")[1]), 1024)

    def test_settings_and_plugin_hooks_point_at_real_hook(self):
        cfg = json.load(open(os.path.join(ROOT, ".claude", "settings.json")))
        self.assertIn("rtl-lint-guard-plugin/skills/rtl-lint-guard/scripts/hook.py",
                      cfg["hooks"]["PostToolUse"][0]["hooks"][0]["command"])
        hooks = json.load(open(os.path.join(PLUGIN, "hooks", "hooks.json")))
        cmd = hooks["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/skills/rtl-lint-guard/scripts/hook.py", cmd)
        self.assertTrue(os.path.isfile(HOOK))

    def test_plugin_manifest_meets_directory_rules(self):
        m = json.load(open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json")))
        self.assertEqual(m["name"], "rtl-lint-guard")
        self.assertFalse(m["name"].startswith(("claude-", "anthropic-", "cc-plugin-")))
        self.assertTrue(m["author"]["name"])
        words = len(open(os.path.join(PLUGIN, "README.md")).read().split())
        self.assertGreaterEqual(words, 40)
        self.assertTrue(os.path.isfile(os.path.join(PLUGIN, "LICENSE")))
        for dirpath, _, files in os.walk(PLUGIN):
            for f in files:
                self.assertLess(os.path.getsize(os.path.join(dirpath, f)), 256 * 1024)


class CheckCliTests(unittest.TestCase):
    def test_exit_codes_and_output(self):
        r = run(CHECK, BAD)
        self.assertEqual(r.returncode, 1)
        self.assertIn("[CASE_NO_DEFAULT]", r.stdout)
        r = run(CHECK, GOOD)
        self.assertEqual((r.returncode, "clean" in r.stdout), (0, True))
        self.assertEqual(run(CHECK).returncode, 2)

    def test_fix_flag_rewrites_file_and_leaves_only_human_issue(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.v")
            open(p, "w").write(open(BAD).read())
            r = run(CHECK, p, "--fix")
            self.assertEqual(r.returncode, 1)  # case default still needs a human
            self.assertEqual([v.rule for v in lint(open(p).read())], ["CASE_NO_DEFAULT"])
            self.assertIn("applied safe fixes", r.stderr)


class HookTests(unittest.TestCase):
    def event(self, path, tool="Write"):
        return json.dumps({"tool_name": tool, "tool_input": {"file_path": path}})

    def test_blocks_on_errors_with_feedback(self):
        r = run(HOOK, stdin=self.event(os.path.abspath(BAD)))
        self.assertEqual(r.returncode, 2)
        self.assertIn("rtl-lint-guard", r.stderr)
        self.assertIn("SEQ_BLOCKING", r.stderr)

    def test_clean_file_passes_silently(self):
        r = run(HOOK, stdin=self.event(os.path.abspath(GOOD)))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_warnings_only_returns_context_not_block(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "w.v")
            open(p, "w").write("module m(input clk, input d, output reg q);\nalways @(posedge clk) q <= d;\nendmodule\n")
            r = run(HOOK, stdin=self.event(p, "Edit"))
            self.assertEqual(r.returncode, 0)
            out = json.loads(r.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PostToolUse")
            self.assertIn("NO_RESET", out["additionalContext"])

    def test_ignores_other_tools_files_and_garbage(self):
        self.assertEqual(run(HOOK, stdin=self.event(os.path.abspath(BAD), "Bash")).returncode, 0)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "notes.py")
            open(p, "w").write("x = 1\n")
            self.assertEqual(run(HOOK, stdin=self.event(p)).returncode, 0)
        self.assertEqual(run(HOOK, stdin=self.event("/no/such/file.v")).returncode, 0)
        self.assertEqual(run(HOOK, stdin="not json").returncode, 0)
        self.assertEqual(run(HOOK, stdin="").returncode, 0)


class BenchTests(unittest.TestCase):
    def test_references_clean_and_broken_cases_fail(self):
        for c in build_cases():
            self.assertEqual(lint(c["reference"]), [], c["name"])
            self.assertTrue(lint(c["broken"]), c["name"])

    def test_rule_based_baseline_solves_exactly_the_mechanical_cases(self):
        for c in build_cases():
            r = repair_loop(c["broken"], fixer=rule_based_fix)
            expect_clean = "LAST" not in c["kind"]
            self.assertEqual(r["clean"], expect_clean, c["name"])
            if r["clean"]:
                self.assertTrue(preserved(c["reference"], r["source"]), c["name"])

    def test_preserved_detects_logic_change(self):
        c = build_cases()[0]
        tampered = c["reference"].replace("q + 8'd1", "q + 8'd2")
        self.assertFalse(preserved(c["reference"], tampered))
        self.assertTrue(preserved(c["reference"], c["reference"]))
        self.assertIn(("q", "q+8'd1"), assignments(c["reference"]))
        self.assertTrue(header(c["reference"]).startswith("modulecounter"))

    def test_redundant_parentheses_do_not_count_as_a_logic_change(self):
        ref = "module m (input a, input b, output reg s);\nalways @(posedge a) s <= a + b;\nendmodule\n"
        self.assertTrue(preserved(ref, ref.replace("a + b", "(a + b)")))
        self.assertFalse(preserved(ref, ref.replace("a + b", "(a) + (b) - 1")))
        self.assertEqual(assignments("x = (a) + (b);"), {("x", "(a)+(b)")})

    def test_extract_code(self):
        self.assertEqual(extract_code("sure\n```verilog\nmodule a;\nendmodule\n```\nbye"), "module a;\nendmodule\n")
        self.assertEqual(extract_code("module a; endmodule"), "module a; endmodule\n")

    def test_ollama_fixer_with_fake_transport(self):
        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): pass
        seen = {}

        def fake(req, timeout):
            seen["body"] = json.loads(req.data)
            return Resp(json.dumps({"response": "```verilog\nmodule z;\nendmodule\n```"}).encode())

        stats = {}
        v = lint(build_cases()[0]["broken"])
        out = make_ollama_fixer("m", opener=fake, stats=stats)(build_cases()[0]["broken"], v)
        self.assertEqual(out, "module z;\nendmodule\n")
        self.assertEqual(stats["calls"], 1)
        self.assertEqual(seen["body"]["options"]["temperature"], 0)
        self.assertIn("SEQ_BLOCKING", seen["body"]["prompt"])


if __name__ == "__main__":
    unittest.main()
