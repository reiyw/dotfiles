---
name: pr-snooze
description: Hide this T3 Code thread from the sidebar until its linked pull request has activity, by watching the PR and snoozing the thread, then waking the thread when the watch fires. Use when the user asks to hide or snooze a thread until something happens on its PR (PRに動きがあるまで隠して, PRが動くまでスヌーズ).
---

# Snooze until PR activity

T3 Code has no such snooze of its own. A PR watch wakes the agent, but T3 does not count that wake as a new message, so the thread stays hidden until you unsnooze it. The second half of this skill is therefore as necessary as the first.

It needs T3 Code's `watch_pull_request` and `t3_thread_organize`; if they are missing, tell the user and stop.

## Hide

1. Pick the PRs: the ones the user names, otherwise every PR in `list_thread_pull_requests` that is not known to be merged or closed (its `state` can be `null` for a PR linked a moment ago). If there is none, say so and stop.
2. Call `watch_pull_request` for each PR. Its description says to end the turn afterwards; here, go on to the next steps in the same turn.
   - `watching: false` means the PR is already merged or closed: drop it, and stop if none is left.
   - If a call fails, do not snooze, since nothing would bring the thread back for that PR. Call `unwatch_pull_request` for the watches this run started (`wasWatching: false`), report the failure and stop.
3. Only now read each PR's current state. The watch is silent about comments from before it started and about problems it finds on its first read, so a check made before step 2 could miss something that the watch then never reports. Note failing checks, conflicts, and unanswered reviews and comments, ordinary conversation comments included; if mergeability is still unknown, read it again. Do not start fixing them.
4. Call `t3_thread_organize` with `action: "snooze"` and `snoozedUntil: "9999-12-31T23:59:59.000Z"`, which T3 shows as indefinite. If the user gave a deadline, use that instead. If the call fails, undo the new watches as in step 2, report the failure and stop.
5. End the turn with one or two lines: which PRs the thread is snoozed for, and anything noted in step 3. Do not ask a question, since a pending question brings the thread back.

Do not settle or archive the thread to hide it: both end the watch.

## When the watch wakes you

If the wake is only about a PR the thread is not snoozed for (one that was already being watched), handle it, leave the thread snoozed, and skip the steps below. Otherwise, including when a wake covers several PRs or says the watch stopped:

1. Before anything else, call `t3_thread_organize` with `action: "unsnooze"`.
2. Tell the user what happened on the PR, then handle it under the instructions that already apply to the PR. If it was merged or closed, add that T3 may move the thread to Settled after this turn, depending on the user's settings.
3. Leave the thread visible. Snooze it again only when the user asks.
