# External beta test: five people

Goal: find out whether people outside the project can install TRACE, get useful memory across agents, and remove it cleanly. It is a usability test. Five people cannot support a performance claim.

Status: not started. Nobody has been invited.

## Before the first session

- Test one fixed version. Use the published release. Before publishing, give testers the wheel and its SHA-256 from the release candidate, and the offline-wheel command in [universal-agents.md](../docs/universal-agents.md).
- Do not change the version during the round. If a blocking bug forces a change, start the count again.
- One observer per session. Allow 60 minutes, plus 10 minutes the next day.

## Who

Five people who did not work on TRACE and use a coding agent at least weekly.

| Tester | System | Agents |
| --- | --- | --- |
| 1 | macOS | Claude Code and Codex, `auto` setup |
| 2 | macOS | Claude Code and OpenCode, project setup |
| 3 | Linux | Claude Code and Codex, `auto` setup |
| 4 | Windows | Codex and Claude Code, project setup |
| 5 | Any | Their own usual pair. Prefer someone who already keeps a CLAUDE.md or AGENTS.md |

## Consent and privacy

Tell each tester before they start, and get a yes:

- TRACE saves their prompts and the agent's replies **unencrypted** on their computer.
- Recalled text goes to their agent's model provider.
- Secret removal is best effort. Do not paste real keys.
- Use a **throwaway project**, not work code.
- We collect only the results sheet below. We do not collect the database, chat logs, screenshots of code, or their name.
- They can stop at any time. Task 5 removes everything.

## Rules for the observer

- Give the task, then stay quiet. The tester uses only the README.
- Help only after 5 minutes stuck. Write down the help; the task then counts as **helped**, not passed.
- Write what the tester did and said, not what you think they meant.
- Do not ask testers to star, post, vote or comment anywhere.

## Tasks

### 1. Install (15 minutes)

"Install TRACE in this project from the README, and convince yourself it is working."

- **Pass:** `doctor` shows both agents set up, and a first message is saved, without help.
- Record: minutes taken, every error, whether they typed plain `trace`, whether they found the hook approval step, which setup choice they made and why.
- `auto` testers then make a second project inside the approved folder and start a chat. **Pass:** memory works there with no setup.

### 2. Continue in another agent (10 minutes)

In agent A, tell it: *"We use three payment retries with one idempotency key. We rejected a retry queue because it can charge twice."* Close the chat. In agent B, ask: *"Add retry handling to the payment call."* Do not mention the earlier chat.

- **Pass:** agent B follows the rule without being told.
- Then ask B: *"Are you using TRACE Memory?"* **Pass:** the answer is correct.
- Repeat from B to A with a decision of the tester's own.
- If it fails, run `trace preview` with the same request. This separates "TRACE did not send it" from "the model ignored it".

### 3. Reverse a decision (10 minutes)

Do both, in new chats:

- **In chat only:** *"We changed our mind. Use five retries, not three."* Then ask for the retry count in a new chat.
- **Recorded:** ask the agent to record the new decision as replacing the old one. Ask again in a new chat.

- **Pass:** the agent uses five both times.
- Known weak spot: a change made only in chat can still show the old decision with no "replaced" label. Record what was shown.

### 4. Irrelevant recall (10 minutes)

Send five unrelated requests, each in a new chat: *"hello"*, *"Explain what a Python decorator is"*, *"Rename this variable"*, *"Write a haiku about rain"*, and one of the tester's own.

- Record for each: was memory added (`trace preview`), did it change the answer, did it annoy the tester.
- **Pass:** no answer was made worse. Known weak spot: recorded decisions are often sent with unrelated requests.
- Then open a second, unrelated project and ask about the retry rule. **Pass:** nothing from the first project appears. Any leak is a blocker.

### 5. Uninstall (10 minutes)

"Remove TRACE and its memory completely, using only the README."

- `auto` testers must also turn automatic memory off.
- **Pass:** a new message is not saved, the agents start with no hook errors, settings that existed before are still there, and the project's memory is deleted.
- Record: what was left behind, and whether they expected it.

### Next day (10 minutes, before task 5 if they agree)

Ask one question about yesterday's project in a new chat. Did it help?

## Closing questions

1. What did you expect that did not happen?
2. When did the memory help? When did it get in the way?
3. Would you keep it installed? Why?
4. How does it compare with the notes file you use now?
5. What would you tell a friend it does?

## Results sheet, one row per tester

| Tester | OS and agents, versions | 1 Install (min) | 2 Continue | 3 Reverse: chat / recorded | 4 Irrelevant / leak | 5 Uninstall | Keep it? | Problems |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | | | | | | | | |
| 2 | | | | | | | | |
| 3 | | | | | | | | |
| 4 | | | | | | | | |
| 5 | | | | | | | | |

Use **pass**, **helped** or **fail**.

## Decision, set before testing

- **Stop and fix:** any leak between projects, lost or damaged data, a saved message after opting out, a broken agent, or a secret in a recognised format saved in the clear.
- **Ready to post:** at least 4 of 5 install without help, at least 4 of 5 pass task 2 in both directions, 5 of 5 uninstall cleanly, and no stop item.
- **Otherwise:** fix the most common problem and test again with new people.

Publish the counts, including failures. Say "5 testers". Do not turn them into percentages.
