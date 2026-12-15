#!/usr/bin/env python3
import json
import re
import sys

sys.dont_write_bytecode = True
from resolve_base import Stop, base_point, current_branch, gh_json, open_pr_number, run, stacked_base_ref  # noqa: E402

PR_URL = re.compile(r"https://github\.com/[^/]+/[^/]+/pull/(\d+)(?:[/?#].*)?")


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
    number = open_pr_number(branch)
    if number is not None:
        return resolve_pr(number)
    return resolve_branch(branch)


def parse_pr_number(arg):
    if arg.isdigit():
        return int(arg)
    match = PR_URL.fullmatch(arg)
    if match is None:
        raise Stop(1, f"PR の番号か URL ではない: {arg}\n")
    return int(match.group(1))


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
    head_oid = run("git", "rev-parse", "HEAD").strip()
    return target(
        pr=None,
        title=None,
        body=None,
        own=True,
        base_ref=stacked_base_ref(head_oid),
        head_ref=branch,
        head_oid=head_oid,
        notes_name=branch.replace("/", "-") + "-design-notes.md",
    )


def target(*, pr, title, body, own, base_ref, head_ref, head_oid, notes_name):
    return {
        "pr": pr,
        "title": title,
        "body": body,
        "own": own,
        "base_ref": base_ref,
        "base_oid": base_point(base_ref, head_ref, head_oid),
        "head_ref": head_ref,
        "head_oid": head_oid,
        "notes_name": notes_name,
    }


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
