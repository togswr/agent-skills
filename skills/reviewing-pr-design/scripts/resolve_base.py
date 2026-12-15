#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def main():
    parser = argparse.ArgumentParser(description="ブランチの差分を取る base を出す。")
    parser.add_argument("branch", nargs="?", help="対象のブランチ（省略時は今のブランチ）")
    parser.add_argument("--base-ref", help="base の候補が 1 つに決まらなかったとき、ユーザーが選んだ base のブランチ")
    args = parser.parse_args()
    try:
        result = resolve(args.branch, args.base_ref)
    except Stop as stop:
        sys.stderr.write(stop.message)
        return stop.code
    print(json.dumps(result, ensure_ascii=False))
    return 0


def resolve(branch, base_ref):
    head_ref = branch or current_branch()
    head_oid = run("git", "rev-parse", head_ref).strip()
    pr = None
    if base_ref is None:
        pr = open_pr_number(head_ref)
        base_ref = pr_base_ref(pr) if pr is not None else stacked_base_ref(head_oid)
    run("git", "fetch", "-q", "origin", base_ref)
    base_oid = base_point(base_ref, head_ref, head_oid)
    return {"pr": pr, "base_ref": base_ref, "base_oid": base_oid, "head_ref": head_ref, "head_oid": head_oid}


def current_branch():
    result = subprocess.run(["git", "symbolic-ref", "-q", "--short", "HEAD"], capture_output=True, text=True)
    if result.returncode != 0:
        raise Stop(3, "HEAD がブランチを指していない\n")
    return result.stdout.strip()


def open_pr_number(branch):
    prs = gh_json("pr", "list", "--head", branch, "--state", "open", "--json", "number")
    return prs[0]["number"] if prs else None


def pr_base_ref(number):
    return gh_json("pr", "view", str(number), "--json", "baseRefName")["baseRefName"]


def stacked_base_ref(head_oid):
    default = gh_json("repo", "view", "--json", "defaultBranchRef")["defaultBranchRef"]["name"]
    run("git", "fetch", "-q", "origin")
    return lower_pr_branch(default, head_oid) or default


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


def base_point(base_ref, head_ref, head_oid):
    base_oid = run("git", "merge-base", f"origin/{base_ref}", head_oid).strip()
    if base_oid == head_oid:
        raise Stop(3, f"{head_ref} に {base_ref} から先のコミットが無い\n")
    return base_oid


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
    sys.exit(main())
