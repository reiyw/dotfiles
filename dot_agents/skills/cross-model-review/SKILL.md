---
name: cross-model-review
description: Have a different model review a change through T3 Code's delegate_task, then verify and act on its findings. Use when the user asks for a review by another model (別モデルにレビュー, cross-model review, セカンドオピニオン), or when instructions require one before a pull request.
---

# Cross-model review

The reviewer follows `evidence-oriented-code-review`. This skill covers the requester's side: choosing the reviewer, briefing it, and handling what comes back. It needs T3 Code's `delegate_task`; if that tool is missing, tell the user and stop.

## 1. Choose the reviewer

Unless the user names one, use the first of these whose model wrote no substantial part of the change:

1. `{providerInstanceId: "codex", model: "gpt-6.2-sol", options: {reasoningEffort: "high"}}`
2. `{providerInstanceId: "antigravity", model: "gemini-4-neon", options: {thought_level: "high"}}`

Count a model family as one: a change by any GPT model rules out the first. If both are ruled out, ask the user. A change written by a person rules out neither.

Tell who wrote it from your own model if you wrote it; otherwise from commit trailers (`Co-Authored-By`), the PR body's generator line, or the T3 thread that made it (`t3_thread_read`). If none of these tells you, ask the user who wrote it rather than guess: a wrong guess can pick the author's own model. If the chosen provider or model is not available in `orchestrator_capabilities`, say so and ask; do not switch on your own.

## 2. Pick the checkout

- Committed change: `isolation: "worktree"`. The reviewer gets its own checkout from your commit, so a stray edit cannot touch yours. No push is needed: it starts from your local commit.
- Uncommitted change: `isolation: "shared"`. A worktree would not contain it. The brief's no-edit rule is then the only guard, since T3 has no read-only runtime mode.

## 3. Write the brief

The reviewer sees only the `task` text. Write it in English, with these parts:

```
Review this change. Follow <absolute path of $HOME>/.agents/skills/evidence-oriented-code-review/SKILL.md; read it first.

Target: <repository> in your checkout (worktree) or at <path> (shared), <base>...<head> (SHAs), or the working tree on top of <sha>. PR: <URL, if any>.
Intent: <what the change is meant to do, from the user's request or the PR description; 1-5 sentences>.
Policies: <AGENTS.md / CLAUDE.md paths that apply>.
<Optional> Failure model / non-goals: <one line, e.g. "normal lifecycle only; crash atomicity against SIGKILL between arbitrary syscalls is a non-goal">.
Constraints:
- Do not modify files, commit, push, comment, or take any external action.
- Do not start builds or test suites (Bazel, cargo, npm test, ...); they compete with the requester for memory and disk. Read-only commands (git, rg, reading files, reading CI logs) are fine. Name any run that would settle a candidate under Unresolved.
- Work alone; do not start subagents.
<Re-review only: the previously reviewed head (<prev_head>), prior findings by ID, what changed since (commit SHAs), the objections with their evidence, accepted trade-offs, and the prior review's Dismissed lines.>
```

Paste full SHAs from `git rev-parse`; do not type or shorten them. Give the facts, not your suspicions: do not say where you think bugs are or that the change is fine, so the reviewer is not anchored on your reading. Expand `$HOME` yourself; the reviewer may not. With a worktree, do not give paths in your own checkout: the reviewer would read your working tree instead of the commit.

Call `delegate_task` with `role: "review"`, the target and isolation above, a short `title` (`Review: <topic>`), and the default async mode. Follow the tool's `next`; do not poll.

## 4. Handle the result

The reviewer can be wrong in the same confident tone as when it is right. Check each item yourself with the same evidence bar (can it occur? what shows it cannot?):

- **Confirmed findings**: fix them yourself when small and inside the change's scope. Ask the user before a fix that changes design or scope.
- **Findings you reject**: keep the counterevidence (`path:line`, a command's output); it goes to the user and to any re-review.
- **Accepted risks (won't fix)**: a finding that can occur, but only outside the failure model or with a fix out of proportion to the realistic risk (a write-ahead log, a rollback state machine, a hand-written parser), is not fixed on your own. Each such fix tends to open failure windows of its own for the next round to find. Accept it yourself when the brief's failure model already excludes it; otherwise ask the user. Pass it to any re-review as an accepted trade-off.
- **Unresolved items**: run the named command if it is cheap and safe on this machine, otherwise pass it on to the user.
- **Pre-existing issues**: report them; do not fix them in this change unless asked.
- Skim **Dismissed** for anything whose counterevidence does not hold.

To re-review after fixes, start a new `delegate_task` with the re-review part of the brief filled in; never send it to the old child with `t3_thread_send`. Re-review when you changed behavior in response to a blocking finding, or when the user asks; a fixed typo does not need one. Each fix can draw new findings on itself; if a second re-review still has blocking findings, report them to the user instead of starting a third.

Report to the user in their language: the reviewer used, the outcome, what you fixed, what you rejected and why, what you accepted as risk, and what remains open.
