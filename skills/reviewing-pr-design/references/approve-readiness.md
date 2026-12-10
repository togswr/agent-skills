# Approve の判断材料

ユーザーが「Approve していいか」と問うたときに揃える材料と手順。
判断はここで示す。

## 目次

- 揃える材料
- 手順
- 先頭コミットの手元検証
- 報告の形式

## 揃える材料

| 材料 | 何を見るか | 取り方 |
| --- | --- | --- |
| 設計レビューの残件 | PR 側で直すべき指摘が残っていないか | 直前の報告と行き先の反映結果 |
| CI | required check の結果。失敗なら原因が PR の変更か外部要因か | `gh pr checks` と失敗ジョブのログ |
| レビュー | review の一覧と mergeStateStatus | `gh pr view --json` |
| 未解決スレッド | 0 件か | GraphQL の `reviewThreads` |
| Copilot の抑制された指摘 | review 本文の「Previously missed」に残っていないか | `gh api .../pulls/N/reviews` の body |
| 先頭コミットの検証 | CI が先頭コミット（headRefOid）を最後まで検証したか | `gh run list --branch` と job の steps |

Copilot の抑制された指摘は reviews API の body にしか無く、スレッドとしては現れない。「0 new comments」でも body に指摘が残ることがあるため、body を必ず読む。

## 手順

```bash
gh pr checks <番号>
gh pr view <番号> --json reviews,reviewDecision,mergeable,mergeStateStatus,headRefOid \
  -q '.reviewDecision, .mergeable, .mergeStateStatus, .headRefOid, (.reviews[] | "\(.author.login) \(.state) \(.submittedAt)")'
gh api graphql -f query='query{repository(owner:"<owner>",name:"<repo>"){pullRequest(number:<番号>){reviewThreads(first:100){nodes{isResolved path comments(first:1){nodes{author{login} body}}}}}}}' \
  --jq '.data.repository.pullRequest.reviewThreads.nodes | map(select(.isResolved==false)) | length'
gh api repos/<owner>/<repo>/pulls/<番号>/reviews --jq '.[] | select(.user.login=="copilot-pull-request-reviewer[bot]") | .body'
```

CI が失敗していたら、失敗したジョブの steps を見て、どの step で止まりどの step が skip されたかを確かめる。

```bash
gh run list --branch <headRefName> --workflow <workflow file> --limit 5 --json headSha,conclusion,createdAt,databaseId
gh run view <run id> --job <job id> --log-failed | tail -40
gh api repos/<owner>/<repo>/actions/jobs/<job id> --jq '.steps[] | "\(.conclusion)\t\(.name)"'
```

失敗の原因が外部要因（例: レジストリの脆弱性照会 API の障害で `pnpm audit` が timeout）であれば、その後の check・test・build は skip されている。
その場合、先頭コミットは CI で検証されていないと判定し、手元で再現する。
外部要因かどうかは、その API を手元から叩いて確かめる。
次は npm のレジストリの脆弱性照会 API を叩く例。

```bash
curl -s -o /dev/null -w "%{http_code} %{time_total}s\n" -m 20 -X POST -H 'content-type: application/json' \
  -d '{"react":["18.3.1"]}' https://registry.npmjs.org/-/npm/v1/security/advisories/bulk
```

## 先頭コミットの手元検証

CI が先頭コミットを最後まで検証していないときだけ行う。作業ツリーを切り替えず、scratchpad に使い捨ての worktree を切る。

```bash
git worktree add --detach <scratchpad>/pr<番号> <headRefOid>
```

再現する手順は、CI のワークフローファイルの該当ジョブの steps をそのまま写す。ワークフローが env で渡している値（`NEXT_PUBLIC_API_ORIGIN` のような必須の環境変数）も同じ値で前置する。

```bash
git show <headRefOid>:.github/workflows/<workflow file> | awk '/<job name>:/,/<次の job name>:/'
```

他人の PR では、写した steps を実行する前に、そのコマンドの列を示して AskUserQuestion で実行してよいかを確かめる。
ワークフローファイルも steps が呼ぶスクリプトも PR の作者が書いたもので、そのまま手元で実行されるため。
実行しないと答えられたら、判断材料の表の「先頭コミットの検証」を「CI でも手元でも未検証」とする。

他人の PR かどうかは、SKILL.md の手順 1 の出力の `own` が false かで決める。
Approve の問いだけを受けて手順 1 を通していないときは、`python3 ${CLAUDE_SKILL_DIR}/scripts/resolve_target.py <番号>` を実行して `own` を得る。

外部要因で落ちている step（例: `pnpm audit`）は再現しない。
手元で再現しても情報が増えないため。

終わったら worktree を消す。

```bash
git worktree remove --force <scratchpad>/pr<番号> && git worktree prune
```

## 報告の形式

```
（結論を 1 文。Approve してよいか。マージは何を待つか）

**Approve できる根拠**

- 設計レビューの残件
- 未解決スレッドと Copilot の抑制された指摘
- 先頭コミットの検証（表）

| 手順 | 結果 |
| --- | --- |
| ... | 通過 / 失敗 |

**マージを止めているもの**

（required check の状態と原因。外部要因なら復旧後の re-run で通る見込みかどうか。bypass を使わない理由）

**私が見ていないもの**

（行単位の正しさは自動レビューとテストに預けたこと。Approve はユーザーの指示があってから送ること）
```

判定は「Approve できる」「Approve できない」のどちらかで書く。「たぶん」「おそらく」を使わない。失敗した手順があれば、その出力を報告に含める。
