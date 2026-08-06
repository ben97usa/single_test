# CLAUDE.md — C4A14/T6T Single-Test Automation

## 1. Purpose

This repository contains production test-engineering automation for running a failed C4A14/T6T single test from the correct PXE through RScmCli and serial consoles.

The current reference implementation is `single_test_runner_v21.py` (the filename may differ if the source was pasted or renamed). It performs these major operations:

1. Parse a Location ID and map it to the correct physical rack, slot, and PXE group.
2. Run `jumpin <physical-rack>-<rm> rm` and wait for `RScmCli#`.
3. Run `show system info -i <physical-slot>` and capture the unit serial number.
4. Start the HOST serial session and try to reach `root@quanta`.
5. If HOST is in UEFI Shell, run `pci` and classify known PCI topology failures.
6. If HOST is unavailable, connect to BMC port 2200 and read the A1 register.
7. Find the most recent failed test from HOST logs or archived RACKLOG logs.
8. Start `./startup_m3 -s`, parse the live menu, select the correct current index, and run one test.
9. Capture the complete `[FAIL]` line and classify the result.
10. Write per-node logs and an append-only TSV summary suitable for Excel.
11. Optionally run nodes in parallel, then retry eligible incomplete results sequentially once.

This automation controls real lab equipment. Reliability, traceability, and backward compatibility are more important than shorter or more clever code.

## 2. Working protocol for every task

Before changing code:

1. Read this file completely.
2. Read the user-requested file and only the functions relevant to the task. Use search before reading unrelated code.
3. Restate the requested behavior, affected functions, assumptions, and non-goals in a short plan.
4. Inspect `git status` and `git diff`. Never discard or overwrite unrelated user changes.
5. If requirements, rack behavior, prompts, credentials, expected output, or failure classification are unclear, ask before coding. Never guess hardware behavior.
6. For a narrowly scoped request, make the smallest safe patch. Do not rewrite or reorganize unrelated working logic.

After changing code:

1. Run syntax checks and focused offline tests.
2. Review the complete diff for accidental behavior changes.
3. Report exactly which files/functions changed, what was tested, and what still requires PXE/rack validation.
4. Do not claim a hardware path is verified unless it was actually tested on the appropriate PXE/rack.

## 3. Non-negotiable safety rules

- Do not run `jumpin`, `start serial session`, `startup_m3`, `mount`, `i2cget`, `i2cdump`, service restart, firmware update, power-cycle, reset, delete, or other rack-affecting commands unless the user explicitly asks for live execution and confirms the target.
- Default all development and validation to offline parsing tests, mocks, captured logs, and `--dry-run`.
- Never invent a Location ID, physical rack, physical slot, RM number, PXE host, device address, register, password, test index, command, or expected result.
- Never broaden a command from one selected node to a rack or paired rack without explicit user approval.
- Never add destructive recovery, reboot, firmware flashing, DC/AC cycling, FRU writes, SDR clearing, or service modifications as an automatic fallback.
- Keep shell commands non-interactive where possible, explicitly scoped, timeout-bounded, and logged.
- Quote user-controlled shell path arguments. Never build arbitrary shell commands directly from unvalidated input.
- Never expose passwords or internal share credentials in terminal summaries, exception messages, tests, documentation examples, or commits. Do not introduce new hard-coded secrets.
- Existing credentials are legacy compatibility data. Do not silently change or remove them in a feature patch. A credential migration must be a separate approved task with a backward-compatible rollout plan.
- Do not add telemetry, external uploads, or network destinations without explicit approval.

## 4. Invariants that must remain compatible

### Location and PXE mapping

- Accepted node format is `Qxx1yy`, for example `Q03116` or `Q04101`.
- UUT slot range is 1–18.
- Odd virtual rack: physical rack is unchanged; physical slot is 1–18.
- Even virtual rack: physical rack is the preceding odd rack; physical slot is `30 + UUT slot`, producing 31–48.
- PXE58 physical racks are `{1, 3, 5, 7, 9, 11, 13, 15}`.
- PXE50 physical racks are `{21, 23, 25, 27, 29, 31, 33, 35}`.
- Slots 19–30 are invalid.
- Preserve input order and remove duplicate locations without silently adding empty rack slots.
- `--pair` and physical 31–48 input semantics must remain backward compatible.

Any mapping change requires explicit user confirmation plus table-driven tests covering odd rack, even rack, both PXE groups, boundary slots, invalid slots, and unsupported racks.

### Console state machine

- RScmCli prompt, HOST root prompt, BMC root/user prompt, login/password prompt, UEFI `Shell>`, continuation prompt, timeout, and EOF are distinct states.
- Pressing ENTER to wake an idle serial console is intentional behavior.
- HOST UEFI Shell detection must invoke the PCI diagnostic path before the generic BMC fallback.
- If HOST cannot be reached, the BMC 2200 fallback is diagnostic only unless a separate recovery task is explicitly approved.
- Every loop that waits on hardware must have a deadline and must handle both `pexpect.TIMEOUT` and `pexpect.EOF`.
- Always close spawned `pexpect` children in `finally` or equivalent cleanup.
- Do not make prompt regexes narrower without captured logs proving the new pattern.
- Do not increase parallelism, default jobs, or timeouts casually. Parallel sessions can overload the PXE/RM.

### Failed-test discovery and menu mapping

- A valid test token begins with a letter or underscore and contains an underscore. Timestamp fragments such as `ERROR:2026-...` must never become a test name.
- Preserve support for explicit `FAIL: test_name`, `ERROR: test_name`, `AssertionError`, `failed with code`, `[START]`, `[END]`, `[FAIL]`, and unittest `FAILED(...)` formats.
- Search local HOST logs first, then archived RACKLOG only when required and when a valid SN is known.
- A supplied `--test` takes precedence over automatic discovery.
- A historical menu index is only a hint. The live menu is authoritative.
- If a test name occurs more than once and no valid historical index matches, preserve the current behavior of selecting the highest numeric index and logging the duplicate warning.
- `[END]` alone is not failure and not success. A final PASS/FAIL/ERROR indicator must determine the result.
- A complete detailed `[FAIL]` line must not be truncated. Prefer it over an overall suite-level failure line.
- `runin_partnerdiag_all` remains skippable because it can run for a long time; preserve the user's explicit choice.

### Result contract

Treat result strings as a public interface consumed by screen summaries, retry logic, Excel workflows, and technicians. Do not rename, merge, or reinterpret them without explicit approval and migration notes.

Important current results include:

- `PASS`, `FAIL`, `SKIP_RUNIN`
- `SKIP_WRONG_PXE`
- `SPAWN_FAIL`, `JUMPIN_TIMEOUT`, `JUMPIN_EOF`, `HOST_FAIL`
- `NO_TEST_NAME`, `MENU_TIMEOUT`, `MENU_MAP_FAIL`, `TIMEOUT`, `UNKNOWN`, `EXCEPTION`
- `BLUE_RED`, `S15`, `BMC_A1_<value>`, `BMC_REG_FAIL`
- `MISSING_6_8`, `GP_RISER`, `SHELL_PCI_OK`, `SHELL_PCI_FAIL`

When adding a new result, update together:

1. Result-producing branch.
2. `PARALLEL_RETRYABLE_RESULTS` decision.
3. `print_results()` category and technician-facing action.
4. TSV/Excel behavior.
5. Tests for production, printing, and retry classification.
6. Documentation and example output.

Never classify an uncertain condition as `PASS`. Use an explicit diagnostic/manual-review result.

### Logs and summary output

- Preserve one detailed per-attempt log per node.
- Preserve the retry suffix so first-pass and retry logs do not overwrite each other.
- The TSV summary is append-only and may contain both attempts. The final screen summary may show the retry result.
- Preserve the existing TSV column names and order unless the user explicitly requests a schema change.
- Sanitize tabs/newlines in cells without truncating the detailed FAIL message.
- Keep copy/paste-friendly tab-separated screen tables.
- Do not silently suppress exceptions; record enough local context for a technician without exposing secrets.
- Concurrent summary writes must be made thread-safe before parallelism is increased. If modifying summary output, explicitly analyze the current shared append behavior.

## 5. Change policy

### Small fixes and new functions

- Modify only the minimum functions necessary.
- Preserve CLI defaults and interactive prompts unless changing them is part of the request.
- Do not rename public CLI flags, output columns, result strings, log filenames, or dataclass fields in an unrelated task.
- Keep parsing/classification functions pure when possible.
- Put new hardware-specific logic behind a clearly named function and an explicit branch/flag. Do not hide it inside a generic exception handler.
- Prefer adding behavior over replacing proven behavior, then remove legacy behavior only after offline and rack validation.
- Do not mix refactoring, new functionality, formatting, credential migration, and behavioral fixes in one patch.

### Refactoring or building a stronger successor

Do not rewrite V21 in place. Keep the known-working runner available while developing a successor.

Recommended staged architecture:

1. `models.py`: `NodePlan`, `RunResult`, enums/constants.
2. `mapping.py`: Location/rack/slot/PXE parsing and validation.
3. `parsers.py`: failed-test, menu, SN, FAIL-line, result, PCI, and A1 parsing.
4. `session.py`: timeout-bounded `pexpect` wrapper and console states.
5. `diagnostics.py`: UEFI PCI and BMC 2200 diagnostics.
6. `runner.py`: one-node orchestration as an explicit state machine.
7. `reporting.py`: logs, TSV, Excel-friendly terminal output, and thread-safe writes.
8. `cli.py`: arguments, interactive mode, validation, dry-run plan.
9. `tests/`: fixture-based unit and state-transition tests using sanitized captured logs.

Migration sequence:

1. Add characterization tests against current V21 behavior.
2. Extract pure parsing and mapping functions without changing outputs.
3. Introduce typed states/results and session abstractions.
4. Add dependency injection/fake sessions for offline end-to-end tests.
5. Compare old and new plans/results against the same sanitized fixtures.
6. Run `--dry-run` on the correct PXE.
7. Pilot one explicitly selected node.
8. Expand sequentially; enable parallel mode only after sequential stability.
9. Keep a documented rollback path to V21 until the successor is accepted.

The new version must provide a compatibility mode or a documented output migration if it changes CLI or TSV schemas.

## 6. Testing requirements

At minimum, run after each Python change:

```bash
python3 -m py_compile <changed_python_files>
```

If a test suite exists, run the focused tests first and then the complete offline suite. Prefer `pytest` with sanitized text fixtures and fake `pexpect` sessions.

Required characterization coverage:

- Location normalization and odd/even physical mapping.
- Both PXE groups, boundary slots 1/18/31/48, and invalid 19–30.
- Rack list, pair, `all`, mixed slots, input order, and deduplication.
- Timestamped `ERROR:2026-...` false-positive prevention.
- Every supported failed-test log format.
- Duplicate live-menu test names and historical index hints.
- Full detailed FAIL-line selection versus overall suite failure.
- PASS, FAIL, ERROR, TIMEOUT, `[END]`-only, and UNKNOWN classification.
- UEFI PCI `06→08` and `16→18` direct-jump patterns plus normal/invalid output.
- A1 parsing from marker, `i2cget`, and `i2cdump` formats.
- Prompt timeout, EOF, login, continuation prompt, Shell, HOST, and BMC state transitions.
- Retryable versus non-retryable result classification.
- TSV header/order, cell sanitization, append behavior, and concurrent writes.
- Dry-run must not spawn a session or execute a rack command.

Tests must not contact a real PXE, RM, HOST, BMC, RACKLOG share, or external service.

## 7. Code quality requirements

- Target the Python version actually available on the PXE; confirm before introducing newer syntax or dependencies.
- Keep dependencies minimal. Do not require package installation on production PXE without approval.
- Use type hints for new public functions and dataclasses/enums for structured data.
- Prefer named constants over duplicated magic values.
- Avoid broad `except Exception` in new parsing/business logic. Around hardware boundaries, catch expected errors, attach state/context, and clean up reliably.
- Do not use `time.sleep()` as the primary synchronization method when a prompt/event can be awaited.
- Use monotonic time for new deadline logic.
- Validate ranges, paths, worker counts, and incompatible options before executing any rack command.
- Keep technician-facing messages concise, actionable, and consistent.
- Comments should explain hardware or compatibility reasons, not restate obvious code.
- Never leave temporary debug prints, dead branches, duplicate functions, or version-history comments as a substitute for source control.

## 8. Known technical risks to consider during upgrades

- Parallel workers append to one TSV file; changes in this area should add an explicit lock or a single-writer reporting path.
- Many result strings and action messages are repeated literals; centralization is useful but must preserve exact output compatibility.
- `run_one_node()` owns many responsibilities and is hard to test. Extract it incrementally behind characterization tests.
- Shell commands for local logs and RACKLOG are complex and depend on command echo/prompt behavior. Preserve captured-log fixtures before changing them.
- Password/share configuration currently needs a separate secure migration design; do not combine that migration with normal feature work.
- Early FAIL exit intentionally trades complete post-failure dump capture for throughput. Preserve the flag, wait, log marker, and cleanup behavior.
- PXE detection can return `UNKNOWN`; do not silently treat UNKNOWN as verified correct PXE.

## 9. Definition of done

A task is complete only when:

- The requested behavior and non-goals are satisfied.
- Existing mapping, session, result, retry, and reporting contracts remain intact unless explicitly changed.
- Syntax checks and relevant offline tests pass.
- No unrelated diff or secret exposure was introduced.
- Hardware validation requirements and untested assumptions are stated clearly.
- The final response includes changed files/functions, test commands and results, and the safest next validation step.

## 10. Standard task request format

The user may use this template for future Claude Code tasks:

```text
Read CLAUDE.md first.

Task:
<one precise change>

Current behavior/evidence:
<log lines, prompt, command output, or example>

Expected behavior:
<exact result, output, or action>

Constraints:
- Preserve all unrelated working logic.
- Do not run commands on a real rack.
- Do not change CLI/output/result contracts unless listed above.

Before coding:
1. Locate the relevant functions.
2. Explain the root cause and smallest safe patch.
3. Ask if any hardware behavior is uncertain.

After coding:
1. Run syntax and focused offline tests.
2. Review git diff.
3. Summarize changes, tests, and remaining rack validation.
```
