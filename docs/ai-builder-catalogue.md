# AI-Builder listing

## On-boarding

| Field | Value |
|---|---|
| Model name | VERA Verifier |
| Docker image URI | `ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0` |
| Protobuf file | `model.proto` |
| License file | `license.json` |

## Short description

Checks a planned action against your business rules before it runs, and says allow, block, needs approval or undecided.

## Description

VERA Verifier checks one action before it is carried out. We built it for dispatch and scheduling work, where an agent or a workflow creates shifts, assigns jobs or sends messages, and some of those steps must never happen without a check.

You send the action with its parameters (for example `set_shift` with `hours: 13`), the facts you know (for example the hours a worker has already worked this week) and your rules. A rule is either `block` (the action is not allowed) or `ask` (a person has to approve it). The answer is one of:

- `allow`: all rules hold
- `block`: a block rule is broken; the rule is named in the answer
- `needs_approval`: an ask rule is broken; send the action to a person
- `undecided`: a fact or parameter that a rule needs is missing; nothing runs on a guess
- `error`: the request could not be checked

The rules are checked by the VERA engine with the Z3 solver, so the same request always gets the same answer. A check takes about 10 to 15 ms plus network time.

Example from the shift-guard pipeline in the repository. Rules: "no handyman shift longer than 12 hours" (block) and "shifts over 10 hours need a manager's approval" (ask). An 8-hour shift is allowed, 11 hours needs approval, 13 hours is blocked, and a shift without hours is undecided.

## Inputs and outputs

- `CheckActionRequest`: `request_id`, `action_type`, `params_json`, `facts_json`, `rules_json`
- `CheckActionResponse`: `decision`, `reason_code`, `explanation`, `blocking_rule_ids`, `approval_rule_ids`, `engine_verdicts_json`, `error_code`, `error_message`, `rule_set_hash`, `latency_ms`

## Access

The node calls the VERA engine at https://engine.nex0.tech. The image includes a shared evaluation key: 30 checks per minute and 2,000 per day across all evaluation users. For your own key, write to hello@nex0.tech and set it as `VERA_API_KEY`. The engine does not store request content.

Source code and documentation: https://github.com/CHANDANISONI1234/vera-aibuilder

## Tags

rule checking, guardrails, workflow approval, scheduling, dispatch, logistics, compliance, Z3

## License

Apache-2.0. The VERA engine it calls is a hosted Nex0 service.
