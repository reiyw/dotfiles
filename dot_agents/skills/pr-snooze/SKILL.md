---
name: pr-snooze
description: Hide this T3 Code thread from the sidebar until its linked pull request has activity, by watching the PR and snoozing the thread, then waking the thread when the watch fires. Use when the user asks to hide or snooze a thread until something happens on its PR (PRに動きがあるまで隠して, PRが動くまでスヌーズ).
---

# Snooze until PR activity

T3 Code has no such snooze of its own. A PR watch wakes the agent, but T3 does not count that wake as a new message, so the thread stays hidden until you unsnooze it. The second half of this skill is therefore as necessary as the first.

It needs T3 Code's `watch_pull_request` and `t3_thread_organize`; if they are missing, tell the user and stop.

## Hide

1. Pick the PRs: the ones the user names, otherwise every open PR in `list_thread_pull_requests`. If there is none, say so and stop.
2. Read each PR's current state. Drop any that is merged or closed, and stop if none is left. The watch reports only new events, so note failing checks, conflicts and unanswered reviews that are already there. Do not start fixing them.
3. Call `watch_pull_request` for each PR. If one fails, report it and do not snooze: nothing would bring the thread back for that PR.
4. Call `t3_thread_organize` with `action: "snooze"` and `snoozedUntil: "9999-12-31T23:59:59.000Z"`, which T3 shows as indefinite. If the user gave a deadline, use that instead.
5. End the turn with one or two lines: which PRs are watched, and anything noted in step 2. Do not ask a question, since a pending question brings the thread back.

Do not settle or archive the thread to hide it: both end the watch.

## When the watch wakes you

1. Before anything else, call `t3_thread_organize` with `action: "unsnooze"`. Do this for every wake from the watch, including one that says the watch stopped.
2. Tell the user what happened on the PR, then handle it under the instructions that already apply to the PR.
3. Leave the thread visible. Snooze it again only when the user asks.
