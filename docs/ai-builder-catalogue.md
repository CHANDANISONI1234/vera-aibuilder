# AI-Builder listing

| Field | Value |
|---|---|
| Model name | vera-verifier |
| Category | Symbolic, Model Node |
| Docker image | `ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0` |
| Protobuf file | `model.proto` |
| License file | `license.json` |
| Publisher | Nex0 Oy |
| Author | Ujjwal Soni |
| Tags | rule checking, guardrails, workflow approval, scheduling, dispatch, logistics, compliance, Z3 |

## Description

If your agents or workflows do real things, like creating shifts, assigning jobs or messaging customers, some of those steps should never run without a check. vera-verifier is that check. Put it in front of the step, and before anything happens it tells you whether the action may go ahead.

**What you send it**

- the action and its parameters (e.g. `set_shift` with `hours: 13`)
- the facts you know (e.g. hours already worked this week)
- your rules, each marked `block` (never allowed) or `ask` (a person has to approve)

**What you get back**

- `allow`: every rule holds
- `block`: a block rule is broken, and the answer names which
- `needs_approval`: an ask rule is broken; send it to a person
- `undecided`: a needed fact or parameter is missing; nothing runs on a guess
- `error`: the request could not be checked

Every answer has a short explanation you can show users.

**A quick example**

The shift-guard pipeline has two rules: no handyman shift longer than 12 hours (block), and shifts over 10 hours need a manager's approval (ask). 8 h gives `allow`, 11 h `needs_approval`, 13 h `block`, and no hours `undecided`.

**Why the answer never changes**

Rules are checked by the VERA engine with the Z3 solver, not a language model. Same request, same answer. About 10–15 ms plus network.

**Trying it out**

The node calls our hosted engine at https://engine.nex0.tech with a shared evaluation key: 30 checks/min and 2,000/day across all evaluation users. We don't store request content. For your own key or higher limits, write to Ujjwal at ujjwal.soni@nex0.tech and set it as `VERA_API_KEY`.

**Message format**

- Input `CheckActionRequest`: `request_id`, `action_type`, `params_json`, `facts_json`, `rules_json`
- Output `CheckActionResponse`: `decision`, `reason_code`, `explanation`, `blocking_rule_ids`, `approval_rule_ids`, `engine_verdicts_json`, `error_code`, `error_message`, `rule_set_hash`, `latency_ms`

**Code and licence**

https://github.com/CHANDANISONI1234/vera-aibuilder. The node is Apache-2.0; the VERA engine it calls is a hosted Nex0 service.
