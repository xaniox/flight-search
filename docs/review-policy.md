# Review policy

How every pull request is reviewed, by humans and agents. It ranks below
[AGENTS.md](../AGENTS.md) and the ADRs. Judge every finding for the use
AGENTS.md sets: a private tool, run locally.

## What to report

Reviewers get this policy itself, not a summary or a yardstick of the session
that briefs them.

A finding names a concrete problem and its fix. Findings with the same cause
are one finding that lists its places. What the project checks decide is none.

- **Code, tests and checks:** report at every Risk Score. For duplicated or
  unused code and for a test that repeats another one, the cost of the next
  change is reason enough. A finding that removes or merges tests names where
  each of their contracts stays guarded (ADR 0019).
- **Texts** (docs, ADRs, comments, docstrings, help texts): report only a real
  error, a statement that is false or misleads its reader about what the tool
  does or what was decided. Text that could say more or say it better is no
  finding, and neither is a new behaviour the docs do not mention.
- **Several errors in one text** are one finding: it holds too much detail.
  Propose what to cut, not a correction for each place.
- The pull request description and commit messages are not reviewed.

## Risk Score

A **rule finding** quotes a hard constraint, an item of the definition of done,
a promise of the user docs or the core decision of an ADR and shows how the
change breaks it. It blocks without a score. That the change could do better
under such a rule is scored like any other finding.

**Likelihood** in real use: *very likely* in normal use, *likely* under
realistic conditions, *unlikely* with unusual timing, input or configuration,
*negligible* in theory only. For maintainability it means a real defect or a
costly change soon: without a named upcoming change *unlikely* at most.

**Severity** if it happens:

- **Critical:** data loss such as the cache history, or a security hole such
  as the browser server reachable beyond loopback.
- **High:** a major feature broken, request bursts that get the tool throttled,
  unplanned spend on paid fallbacks, or wrong results shown as trustworthy.
- **Medium:** degraded function with a workaround, or notable upkeep.
- **Low:** a minor bug, a cosmetic issue or a small inefficiency.
- **Negligible:** a matter of taste.

| Likelihood \ Severity | Negligible | Low | Medium | High | Critical |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Very likely** | Low | Medium | High | Critical | Critical |
| **Likely** | Negligible | Low | Medium | High | Critical |
| **Unlikely** | Negligible | Low | Low | Medium | High |
| **Negligible** | Negligible | Negligible | Low | Low | Low |

## What blocks

- **Rule findings, Critical and High** are fixed before the merge.
- **Medium** is fixed, or a human defers it with a reason in the pull request.
- **Low and Negligible** never block, nor does a finding that predates the
  change.

A review tool with its own scale maps these three to `blocking`, `important`
and `nit`.

## Later rounds

- Review only what changed since the last reviewed head, and the open findings
  that block or are Medium. A reviewer without the earlier findings reports
  only rule findings, Critical and High.
- Raise a score only on new evidence, and name it.
- A human's deferral or decision on a contested score holds.
- When nothing blocks, approve or say so.

## Format

One finding: location, Risk Score with likelihood and severity and a short
reason for each, or the quoted rule; then the problem and the fix.
