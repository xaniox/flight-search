# Review policy

How every pull request is reviewed, by humans and contextless review agents.
Repository rules, definition of done and git practice: [AGENTS.md](../AGENTS.md).

## Purpose and core principle

Reviews optimise for shipping safe, maintainable software, not theoretical
perfection.

- Do not report speculative, vanishingly unlikely edge cases without
  evaluating their actual risk.
- Every finding must include an explicit Likelihood, Severity and derived Risk
  Score from the matrix below.
- Report a concrete problem with a recommended fix; do not repeat the diff or
  raise preferences the project checks already enforce.
- A finding on tests or behaviour follows ADR 0019. A finding that removes or
  merges tests names where each of their contracts stays guarded.

## Evaluation dimensions

### Likelihood

Probability of occurrence in real-world usage.

- **Very likely:** likely to happen under normal usage or common edge cases.
- **Likely:** possible under specific, realistic conditions or less common
  workflows.
- **Unlikely:** unlikely; requires unusual timing, rare inputs, or non-standard
  configurations.
- **Negligible:** purely theoretical; practically impossible in this system's
  operational context.

### Severity

Impact if the finding occurs.

- **Critical:** data loss, security vulnerability (auth bypass, RCE,
  injection), complete outage, or irreversible corruption.
- **High:** major feature breakage, severe performance degradation, or
  significant incorrect state or behaviour for users.
- **Medium:** partial or degraded functionality with a workaround, minor data
  inconsistency, or notable maintainability or reliability debt.
- **Low:** minor bug in a non-critical path, cosmetic issue, small
  inefficiency, or trivial code-style concern.
- **Negligible:** purely subjective preference, nitpick, or theoretical
  cleanliness improvement with no functional impact.

## Risk matrix (Likelihood × Severity)

The cell where the finding's Likelihood row and Severity column meet is its
Risk Score. The Risk Score alone decides the merge gate.

| Likelihood \ Severity | Negligible | Low | Medium | High | Critical |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Very likely** | Low | Medium | High | Critical | Critical |
| **Likely** | Negligible | Low | Medium | High | Critical |
| **Unlikely** | Negligible | Low | Low | Medium | High |
| **Negligible** | Negligible | Negligible | Low | Low | Medium |

## Action and merge-gate rules

- **Critical and High (Blocker):** must be fixed and verified before the pull
  request can be merged.
- **Medium (Conditional blocker):** requires either a fix in the current pull
  request or an explicit, justified human deferral, such as a pull request
  comment with a short rationale and an optional follow-up issue. Agents must
  not endlessly re-flag a human-deferred Medium finding.
- **Low and Negligible (Acceptable / non-blocking):** acceptable as-is; do not
  block the pull request. May be noted briefly as optional follow-ups or
  suggestions, or omitted to avoid noise.

## Loop-prevention rules for contextless review agents

- In subsequent review rounds, evaluate only new changes and previously
  unaddressed Critical, High or non-deferred Medium findings.
- Never escalate a previously classified Low or Negligible issue into a
  blocker unless new evidence materially changes its Likelihood or Severity;
  state that evidence and re-score the finding.
- Respect explicit human deferrals on Medium findings; do not re-report them
  as blockers.
- Do not re-report a finding already fixed in the pull request; verify the
  fix instead.
- When no blocking finding remains, say so or approve.

## Required finding format

Every finding uses this format in review comments and agent output:

```text
### [RISK_SCORE] Short descriptive title
- **Location:** `path/to/file.ext:line`
- **Likelihood:** Very likely | Likely | Unlikely | Negligible — brief justification
- **Severity:** Critical | High | Medium | Low | Negligible — brief justification
- **Action:** Block (must fix) | Fix or human deferral | Non-blocking (optional)
- **Issue & Fix:** Concise explanation of the concrete problem and recommended fix.
```

`RISK_SCORE` is the matrix cell value: `Critical`, `High`, `Medium`, `Low` or
`Negligible`.
