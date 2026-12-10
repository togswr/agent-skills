---
name: pr-review-comment
description: GitHub PRの特定行にpending reviewのインラインコメントを追加し、ユーザー指示後にsubmitする。ユーザーが PR の特定行へのインラインコメントか review の submit を明示的に依頼した場合と、reviewing-pr-design が PR へのコメントを渡した場合に使用する。
compatibility: gh CLI（認証済み）が必須。対象 PR のリポジトリをカレントにして実行する。
---

# PR Review Comment

## 目的

GitHub PR の特定ファイル・行にレビューコメントを pending review として追加し、最終的に一括 submit する。
ユーザーが PR の特定行へのインラインコメントか review の submit を明示的に依頼した場合と、reviewing-pr-design が PR へのコメントを渡した場合に使用する。

## 標準ワークフロー

### 1. PR の node id の取得

```bash
# 番号を省くと、現在のブランチの PR を指す
gh pr view <番号> --json id --jq .id
```

以降の手順では、この値を `<PR_NODE_ID>` と書く。

### 2. pending review の node id の取得

自分の pending review を探す。

```bash
gh api graphql -f pr=<PR_NODE_ID> --jq '.data.node.reviews.nodes[0].id // empty' -f query='
query($pr: ID!) {
  node(id: $pr) {
    ... on PullRequest { reviews(states: PENDING, first: 1) { nodes { id } } }
  }
}'
```

出力が空なら、pending review を作る。
`event` を渡さずに作った review は pending のまま残る。

```bash
gh api graphql -f pr=<PR_NODE_ID> --jq '.data.addPullRequestReview.pullRequestReview.id' -f query='
mutation($pr: ID!) {
  addPullRequestReview(input: {pullRequestId: $pr}) { pullRequestReview { id } }
}'
```

得た値を `<REVIEW_NODE_ID>` と書き、手順 3 と手順 4 で使う。

### 3. コメントの追加（GraphQL API）

REST API は pending review がある状態で新しいコメントを追加できないので、GraphQL API の `addPullRequestReviewThread` を使う。

本文は scratchpad の Markdown ファイルに書き、`-F body=@<本文のファイル>` で渡す。
本文をクエリの文字列へ直接埋め込むと、改行を含む本文で GraphQL が構文エラーを返す。

```bash
gh api graphql -f review=<REVIEW_NODE_ID> -f path=<ファイルパス> -F line=<行番号> -F body=@<本文のファイル> -f query='
mutation($review: ID!, $path: String!, $line: Int!, $startLine: Int, $body: String!) {
  addPullRequestReviewThread(input: {
    pullRequestReviewId: $review, path: $path, line: $line, startLine: $startLine, side: RIGHT, body: $body
  }) { thread { id } }
}'
```

複数行にまたがるコメントは、`-F startLine=<開始行>` を足し、`line` に終了行を渡す。

diff の外の行は行コメントにできない。
diff の外の行を指定すると、エラーを出さずに `thread` が `null` で返り、コメントは載らない。
`thread` が `null` のときは `subjectType: FILE` のファイルへのコメントにし、`path` と `body` を渡して `line` は渡さない。

```bash
gh api graphql -f review=<REVIEW_NODE_ID> -f path=<ファイルパス> -F body=@<本文のファイル> -f query='
mutation($review: ID!, $path: String!, $body: String!) {
  addPullRequestReviewThread(input: {
    pullRequestReviewId: $review, path: $path, subjectType: FILE, body: $body
  }) { thread { id } }
}'
```

### 4. Review の Submit（ユーザー指示時のみ）

ユーザーから「submit して」「レビューを送って」「Approve して」のような指示があった場合だけ実行する。
指示なしに submit しない。

submit の前に、手順 2 のうち探す部分だけを実行し、作る部分は実行しない。

pending review が見つかれば、その node id を GraphQL の `submitPullRequestReview` に渡す。

```bash
gh api graphql -f review=<REVIEW_NODE_ID> -f event=COMMENT -F body=@<サマリのファイル> -f query='
mutation($review: ID!, $event: PullRequestReviewEvent!, $body: String) {
  submitPullRequestReview(input: {pullRequestReviewId: $review, event: $event, body: $body}) { pullRequestReview { url } }
}'
```

pending review が無ければ、`gh pr review` で送る。

```bash
gh pr review <番号> --comment --body-file <サマリのファイル>
```

review の種別は、`event` の値と `gh pr review` の旗で次のように指定する。

| 種別 | `event` | `gh pr review` の旗 |
|---|---|---|
| コメントのみ（承認でも却下でもない） | `COMMENT` | `--comment` |
| 承認 | `APPROVE` | `--approve` |
| 変更要求 | `REQUEST_CHANGES` | `--request-changes` |

## 注意事項

- **行番号は PR diff の RIGHT side の行番号**（ファイルの実際の行番号）を指定する
- `side: RIGHT` は変更後のファイル、`side: LEFT` は変更前のファイルに対するコメント
- diff の外の行は、手順 3 のファイルへのコメントの形で書く
- コメント本文には Markdown が使用可能
- pending review のコメントは submit するまで他のユーザーには見えない
