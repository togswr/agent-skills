import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "resolve_base.py"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys

with open(os.environ["FAKE_GH_RESPONSES"]) as f:
    responses = json.load(f)
response = responses.get(json.dumps(sys.argv[1:]))
if response is None:
    sys.exit(f"fake gh: unexpected {sys.argv[1:]}")
sys.stdout.write(response["stdout"])
sys.stderr.write(response["stderr"])
sys.exit(response["exit"])
'''

OPEN_PRS = ["pr", "list", "--state", "open", "--json", "number,headRefName,headRefOid", "--limit", "1000"]


class ResolveBaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name).resolve()
        self.origin = tmp / "origin.git"
        self.work = tmp / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "develop", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "develop", str(self.work)], check=True)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.git("remote", "add", "origin", str(self.origin))
        self.init = self.commit("init")
        self.push("develop")
        self.git("remote", "set-head", "origin", "develop")

        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "gh"
        fake.write_text(FAKE_GH)
        fake.chmod(0o755)
        self.responses_path = tmp / "gh-responses.json"
        self.responses = {}
        self.gh(["repo", "view", "--json", "defaultBranchRef"], {"defaultBranchRef": {"name": "develop"}})
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_GH_RESPONSES": str(self.responses_path),
        }

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.work), *args], check=True, capture_output=True, text=True)
        return result.stdout.strip()

    def commit(self, name):
        (self.work / name).write_text(f"{name}\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def branch(self, name, start):
        self.git("checkout", "-q", "-b", name, start)

    def push(self, branch):
        self.git("push", "-q", "origin", branch)

    def gh(self, args, stdout: object = "", exit=0, stderr=""):
        if not isinstance(stdout, str):
            stdout = json.dumps(stdout)
        self.responses[json.dumps(args)] = {"stdout": stdout, "stderr": stderr, "exit": exit}
        self.responses_path.write_text(json.dumps(self.responses))

    def gh_open_pr(self, branch, number, base_ref):
        self.gh(["pr", "list", "--head", branch, "--state", "open", "--json", "number"], [{"number": number}])
        self.gh(["pr", "view", str(number), "--json", "baseRefName"], {"baseRefName": base_ref})

    def gh_branch_without_pr(self, branch, open_prs):
        self.gh(["pr", "list", "--head", branch, "--state", "open", "--json", "number"], [])
        self.gh(OPEN_PRS, [
            {"number": number, "headRefName": head_ref, "headRefOid": head_oid}
            for number, head_ref, head_oid in open_prs
        ])

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.work, capture_output=True, text=True, env=self.env)

    def assert_resolved(self, result, expected):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout), expected)

    def assert_stopped(self, result, code, stderr):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", stderr))

    def test_open_pr_stacked_on_another_pr_branch_uses_base_of_that_pr_even_when_only_origin_has_it(self):
        self.git("push", "-q", "origin", "develop:refs/heads/main")
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.push("feature/lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.git("branch", "-q", "-D", "feature/lower")
        self.gh_open_pr("feature/upper", 586, "feature/lower")

        self.assert_resolved(self.run_script(), {
            "pr": 586, "base_ref": "feature/lower", "base_oid": lower, "head_ref": "feature/upper", "head_oid": upper})

    def test_stacked_branch_without_pr_uses_lower_pr_branch_as_base(self):
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.push("feature/lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(10, "feature/lower", lower)])

        self.assert_resolved(self.run_script(), {
            "pr": None, "base_ref": "feature/lower", "base_oid": lower, "head_ref": "feature/upper", "head_oid": upper})

    def test_branch_from_default_branch_without_pr_uses_default_branch_as_base(self):
        self.branch("feature/upper", "develop")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [])

        self.assert_resolved(self.run_script(), {
            "pr": None, "base_ref": "develop", "base_oid": self.init, "head_ref": "feature/upper", "head_oid": upper})

    def test_branch_argument_resolves_that_branch_instead_of_current_branch(self):
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.push("feature/lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.git("checkout", "-q", "develop")
        self.gh_open_pr("feature/upper", 21, "feature/lower")

        self.assert_resolved(self.run_script("feature/upper"), {
            "pr": 21, "base_ref": "feature/lower", "base_oid": lower, "head_ref": "feature/upper", "head_oid": upper})

    def test_unpushed_local_commit_is_the_head(self):
        self.branch("feature/upper", "develop")
        self.commit("pushed")
        self.push("feature/upper")
        local = self.commit("local")
        self.gh_open_pr("feature/upper", 22, "develop")

        self.assert_resolved(self.run_script(), {
            "pr": 22, "base_ref": "develop", "base_oid": self.init, "head_ref": "feature/upper", "head_oid": local})

    def test_base_ref_option_uses_given_base_without_asking_gh(self):
        self.branch("feature/a", "develop")
        a = self.commit("a")
        self.push("feature/a")
        self.branch("feature/upper", "feature/a")
        upper = self.commit("upper")
        self.responses_path.write_text("{}")

        self.assert_resolved(self.run_script("--base-ref", "feature/a"), {
            "pr": None, "base_ref": "feature/a", "base_oid": a, "head_ref": "feature/upper", "head_oid": upper})

    def test_candidates_whose_branch_points_are_not_ancestors_of_each_other_stop_with_exit_2(self):
        self.branch("feature/a", "develop")
        a = self.commit("a")
        self.push("feature/a")
        self.branch("feature/b", "develop")
        b = self.commit("b")
        self.push("feature/b")
        self.branch("feature/upper", "feature/a")
        self.git("merge", "-q", "--no-edit", "feature/b")
        self.gh_branch_without_pr("feature/upper", [(40, "feature/a", a), (41, "feature/b", b)])

        self.assert_stopped(self.run_script(), 2, "base の候補が 1 つに決まらない:\n#40 feature/a\n#41 feature/b\n")

    def test_gh_failure_stops_with_exit_1(self):
        self.branch("feature/upper", "develop")
        self.commit("upper")
        self.gh(["pr", "list", "--head", "feature/upper", "--state", "open", "--json", "number"],
                exit=1, stderr="HTTP 502\n")

        self.assert_stopped(self.run_script(), 1, (
            "コマンドが失敗した: gh pr list --head feature/upper --state open --json number\nHTTP 502\n"))

    def test_default_branch_stops_with_exit_3(self):
        self.gh_branch_without_pr("develop", [])

        self.assert_stopped(self.run_script(), 3, "develop に develop から先のコミットが無い\n")

    def test_detached_head_stops_with_exit_3(self):
        self.git("checkout", "-q", "--detach")

        self.assert_stopped(self.run_script(), 3, "HEAD がブランチを指していない\n")


if __name__ == "__main__":
    unittest.main()
