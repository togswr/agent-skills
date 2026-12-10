import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "resolve_target.py"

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


class ResolveTargetTest(unittest.TestCase):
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

        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "gh"
        fake.write_text(FAKE_GH)
        fake.chmod(0o755)
        self.responses_path = tmp / "gh-responses.json"
        self.responses = {}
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

    def publish_pr(self, number, branch):
        self.git("push", "-q", "origin", f"{branch}:refs/heads/{branch}", f"{branch}:refs/pull/{number}/head")

    def gh(self, args, stdout: object = "", exit=0, stderr=""):
        if not isinstance(stdout, str):
            stdout = json.dumps(stdout)
        self.responses[json.dumps(args)] = {"stdout": stdout, "stderr": stderr, "exit": exit}
        self.responses_path.write_text(json.dumps(self.responses))

    def gh_prs_of_branch(self, branch, numbers):
        self.gh(["pr", "list", "--head", branch, "--state", "open", "--json", "number"],
                [{"number": number} for number in numbers])

    def gh_branch_without_pr(self, branch, open_prs):
        self.gh_prs_of_branch(branch, [])
        self.gh(["repo", "view", "--json", "defaultBranchRef"], {"defaultBranchRef": {"name": "develop"}})
        self.gh(OPEN_PRS, [
            {"number": number, "headRefName": head_ref, "headRefOid": head_oid}
            for number, head_ref, head_oid in open_prs
        ])

    def gh_pr(self, number, *, base_ref, head_ref, head_oid, author):
        self.gh(["pr", "view", str(number), "--json", "number,title,body,author,baseRefName,headRefName,headRefOid"], {
            "number": number,
            "title": f"PR {number}",
            "body": f"body {number}",
            "author": {"login": author},
            "baseRefName": base_ref,
            "headRefName": head_ref,
            "headRefOid": head_oid,
        })
        self.gh(["api", "user", "--jq", ".login"], "me\n")

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.work, capture_output=True, text=True, env=self.env)

    def assert_resolved(self, result, expected):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout), expected)

    def assert_stopped(self, result, code, stderr):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", stderr))

    def branch_target(self, *, base_ref, base_oid, head_ref, head_oid):
        return {
            "pr": None,
            "title": None,
            "body": None,
            "own": True,
            "base_ref": base_ref,
            "base_oid": base_oid,
            "head_ref": head_ref,
            "head_oid": head_oid,
            "notes_name": head_ref.replace("/", "-") + "-design-notes.md",
        }

    def test_branch_without_pr_on_draft_pr_branch_uses_that_branch_as_base(self):
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.publish_pr(10, "feature/lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(10, "feature/lower", lower)])

        result = self.run_script()

        self.assert_resolved(result, self.branch_target(
            base_ref="feature/lower", base_oid=lower, head_ref="feature/upper", head_oid=upper))
        self.assertEqual(json.loads(result.stdout)["notes_name"], "feature-upper-design-notes.md")

    def test_lower_pr_advanced_after_branching_is_still_used_as_base(self):
        self.branch("feature/lower", "develop")
        branch_point = self.commit("lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.git("checkout", "-q", "feature/lower")
        advanced = self.commit("lower-advanced")
        self.publish_pr(10, "feature/lower")
        self.git("checkout", "-q", "feature/upper")
        self.gh_branch_without_pr("feature/upper", [(10, "feature/lower", advanced)])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="feature/lower", base_oid=branch_point, head_ref="feature/upper", head_oid=upper))

    def test_branch_without_pr_from_default_branch_uses_default_branch_as_base(self):
        self.branch("feature/upper", "develop")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="develop", base_oid=self.init, head_ref="feature/upper", head_oid=upper))

    def test_unrelated_pr_from_default_branch_does_not_become_base(self):
        self.branch("feature/other", "develop")
        other = self.commit("other")
        self.publish_pr(11, "feature/other")
        self.branch("feature/upper", "develop")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(11, "feature/other", other)])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="develop", base_oid=self.init, head_ref="feature/upper", head_oid=upper))

    def test_pr_whose_head_commit_is_missing_locally_does_not_become_base(self):
        self.branch("feature/upper", "develop")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(12, "feature/fork", "f" * 40)])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="develop", base_oid=self.init, head_ref="feature/upper", head_oid=upper))

    def test_lower_pr_under_current_branch_is_chosen_over_sibling_pr_on_same_lower_pr(self):
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.publish_pr(10, "feature/lower")
        self.branch("feature/sibling", "feature/lower")
        sibling = self.commit("sibling")
        self.publish_pr(11, "feature/sibling")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(10, "feature/lower", lower), (11, "feature/sibling", sibling)])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="feature/lower", base_oid=lower, head_ref="feature/upper", head_oid=upper))

    def test_pr_stacked_on_current_branch_does_not_become_base(self):
        self.branch("feature/upper", "develop")
        upper = self.commit("upper")
        self.push("feature/upper")
        self.branch("feature/top", "feature/upper")
        top = self.commit("top")
        self.publish_pr(13, "feature/top")
        self.git("checkout", "-q", "feature/upper")
        self.gh_branch_without_pr("feature/upper", [(13, "feature/top", top)])

        self.assert_resolved(self.run_script(), self.branch_target(
            base_ref="develop", base_oid=self.init, head_ref="feature/upper", head_oid=upper))

    def test_current_branch_with_pr_uses_base_of_that_pr_without_argument(self):
        self.branch("feature/lower", "develop")
        lower = self.commit("lower")
        self.publish_pr(20, "feature/lower")
        self.branch("feature/upper", "feature/lower")
        upper = self.commit("upper")
        self.publish_pr(21, "feature/upper")
        self.gh_prs_of_branch("feature/upper", [21])
        self.gh_pr(21, base_ref="feature/lower", head_ref="feature/upper", head_oid=upper, author="me")

        self.assert_resolved(self.run_script(), {
            "pr": 21,
            "title": "PR 21",
            "body": "body 21",
            "own": True,
            "base_ref": "feature/lower",
            "base_oid": lower,
            "head_ref": "feature/upper",
            "head_oid": upper,
            "notes_name": "pr21-design-notes.md",
        })

    def test_pr_number_by_another_author_is_not_own(self):
        other = self.publish_other_pr(30)

        self.assert_resolved(self.run_script("30"), {
            "pr": 30,
            "title": "PR 30",
            "body": "body 30",
            "own": False,
            "base_ref": "develop",
            "base_oid": self.init,
            "head_ref": "feature/other",
            "head_oid": other,
            "notes_name": "pr30-design-notes.md",
        })

    def test_pr_url_gives_same_result_as_pr_number(self):
        self.publish_other_pr(30)

        by_number = self.run_script("30")
        by_url = self.run_script("https://github.com/example/repo/pull/30")

        self.assert_resolved(by_url, json.loads(by_number.stdout))

    def publish_other_pr(self, number):
        self.branch("feature/other", "develop")
        other = self.commit("other")
        self.publish_pr(number, "feature/other")
        self.git("checkout", "-q", "develop")
        self.gh_pr(number, base_ref="develop", head_ref="feature/other", head_oid=other, author="someone")
        return other

    def test_candidates_whose_branch_points_are_not_ancestors_of_each_other_stop_with_exit_2(self):
        self.branch("feature/a", "develop")
        a = self.commit("a")
        self.publish_pr(40, "feature/a")
        self.branch("feature/b", "develop")
        b = self.commit("b")
        self.publish_pr(41, "feature/b")
        self.branch("feature/upper", "feature/a")
        self.git("merge", "-q", "--no-edit", "feature/b")
        self.gh_branch_without_pr("feature/upper", [(40, "feature/a", a), (41, "feature/b", b)])

        self.assert_stopped(self.run_script(), 2, "base の候補が 1 つに決まらない:\n#40 feature/a\n#41 feature/b\n")

    def test_candidates_with_same_branch_point_stop_with_exit_2(self):
        self.branch("feature/shared", "develop")
        self.commit("shared")
        self.push("feature/shared")
        self.branch("feature/a", "feature/shared")
        a = self.commit("a")
        self.publish_pr(40, "feature/a")
        self.branch("feature/b", "feature/shared")
        b = self.commit("b")
        self.publish_pr(41, "feature/b")
        self.branch("feature/upper", "feature/shared")
        self.commit("upper")
        self.gh_branch_without_pr("feature/upper", [(40, "feature/a", a), (41, "feature/b", b)])

        self.assert_stopped(self.run_script(), 2, "base の候補が 1 つに決まらない:\n#40 feature/a\n#41 feature/b\n")

    def test_default_branch_without_argument_stops_with_exit_3(self):
        self.gh_branch_without_pr("develop", [])

        self.assert_stopped(self.run_script(), 3, "develop に develop から先のコミットが無い\n")

    def test_detached_head_without_argument_stops_with_exit_3(self):
        self.git("checkout", "-q", "--detach")

        self.assert_stopped(self.run_script(), 3, "HEAD がブランチを指していない\n")

    def test_gh_failure_stops_with_exit_1(self):
        self.branch("feature/upper", "develop")
        self.commit("upper")
        self.gh(["pr", "list", "--head", "feature/upper", "--state", "open", "--json", "number"],
                exit=1, stderr="HTTP 502\n")

        self.assert_stopped(self.run_script(), 1, (
            "コマンドが失敗した: gh pr list --head feature/upper --state open --json number\nHTTP 502\n"))


if __name__ == "__main__":
    unittest.main()
