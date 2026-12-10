#!/usr/bin/env python3
import json
import re
import subprocess
import sys

PR_URL = re.compile(r"https://github\.com/[^/]+/[^/]+/pull/(\d+)(?:[/?#].*)?")


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def main(argv):
    try:
        target = resolve(argv)
    except Stop as stop:
        sys.stderr.write(stop.message)
        return stop.code
    print(json.dumps(target, ensure_ascii=False))
    return 0


def resolve(argv):
    if len(argv) > 1:
        raise Stop(1, "引数は PR の番号か URL を 1 つだけ渡す\n")
    if argv:
        return resolve_pr(parse_pr_number(argv[0]))
    branch = current_branch()
    prs = gh_json("pr", "list", "--head", branch, "--state", "open", "--json", "number")
    if prs:
        return resolve_pr(prs[0]["number"])
    return resolve_branch(branch)


def parse_pr_number(arg):
    if arg.isdigit():
        return int(arg)
    match = PR_URL.fullmatch(arg)
    if match is None:
        raise Stop(1, f"PR の番号か URL ではない: {arg}\n")
    return int(match.group(1))


def current_branch():
    result = subprocess.run(["git", "symbolic-ref", "-q", "--short", "HEAD"], capture_output=True, text=True)
    if result.returncode != 0:
        raise Stop(3, "HEAD がブランチを指していない\n")
    return result.stdout.strip()


def resolve_pr(number):
    pr = gh_json("pr", "view", str(number), "--json", "number,title,body,author,baseRefName,headRefName,headRefOid")
    me = run("gh", "api", "user", "--jq", ".login").strip()
    run("git", "fetch", "-q", "origin", pr["baseRefName"], f"pull/{number}/head")
    return target(
        pr=number,
        title=pr["title"],
        body=pr["body"],
        own=pr["author"]["login"] == me,
        base_ref=pr["baseRefName"],
        head_ref=pr["headRefName"],
        head_oid=pr["headRefOid"],
        notes_name=f"pr{number}-design-notes.md",
    )


def resolve_branch(branch):
    default = gh_json("repo", "view", "--json", "defaultBranchRef")["defaultBranchRef"]["name"]
    run("git", "fetch", "-q", "origin")
    head_oid = run("git", "rev-parse", "HEAD").strip()
    return target(
        pr=None,
        title=None,
        body=None,
        own=True,
        base_ref=lower_pr_branch(default, head_oid) or default,
        head_ref=branch,
        head_oid=head_oid,
        notes_name=branch.replace("/", "-") + "-design-notes.md",
    )


def lower_pr_branch(default, head_oid):
    candidates = []
    for pr in gh_json("pr", "list", "--state", "open", "--json", "number,headRefName,headRefOid", "--limit", "1000"):
        branch_point = merge_base(head_oid, pr["headRefOid"])
        if branch_point not in (None, head_oid) and not is_ancestor(branch_point, f"origin/{default}"):
            candidates.append((pr, branch_point))
    if not candidates:
        return None
    deepest = [(pr, point) for pr, point in candidates
               if all(other_point == point or is_ancestor(other_point, point) for _, other_point in candidates)]
    if len(deepest) > 1:
        deepest = [(pr, point) for pr, point in deepest if pr["headRefOid"] == point]
    if len(deepest) == 1:
        return deepest[0][0]["headRefName"]
    raise Stop(2, "base の候補が 1 つに決まらない:\n"
               + "".join(f"#{pr['number']} {pr['headRefName']}\n" for pr, _ in candidates))


def merge_base(a, b):
    result = subprocess.run(["git", "merge-base", a, b], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def is_ancestor(ancestor, descendant):
    cmd = ["git", "merge-base", "--is-ancestor", ancestor, descendant]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise command_failed(cmd, result)
    return result.returncode == 0


def target(*, pr, title, body, own, base_ref, head_ref, head_oid, notes_name):
    base_oid = run("git", "merge-base", f"origin/{base_ref}", head_oid).strip()
    if base_oid == head_oid:
        raise Stop(3, f"{head_ref} に {base_ref} から先のコミットが無い\n")
    return {
        "pr": pr,
        "title": title,
        "body": body,
        "own": own,
        "base_ref": base_ref,
        "base_oid": base_oid,
        "head_ref": head_ref,
        "head_oid": head_oid,
        "notes_name": notes_name,
    }


def gh_json(*args):
    return json.loads(run("gh", *args))


def run(*cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise command_failed(cmd, result)
    return result.stdout


def command_failed(cmd, result):
    return Stop(1, f"コマンドが失敗した: {' '.join(cmd)}\n{result.stderr}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
