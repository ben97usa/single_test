# V22 Implementation Plan — C4A14/T6T Single-Test Automation Successor

Status: **Phases 1–9 complete (analysis, characterization tests, full v22/ package + cli entry
point, 220 offline tests passing). Awaiting Phase 10/11: hardware dry-run and pilot-node
validation on the correct PXE before any production cutover.** single_test_runner.py (V21)
remains unchanged and is still the trusted production script.

Baseline analyzed: `single_test_runner.py` (1657 lines), whose internal docstring and
in-code version comments (V6, V7/V8, V11, V15–V19, V21) identify it as `single_test_runner_v21.py`.
The file on disk is named `single_test_runner.py`; there is no separate `*_v21.py` file in this
directory. This plan treats the current `single_test_runner.py` as the V21 baseline. **It will not
be renamed, moved, or edited.** All V22 work happens in new files alongside it.

---

## 1. Understanding of the existing workflow

### 1.1 Location / rack / PXE mapping
- `normalize_location`, `parse_location`: `Qxx1yy` → `NodePlan`. UUT slot must be 1–18.
  Odd virtual rack → physical rack unchanged, physical slot = UUT slot (1–18).
  Even virtual rack → physical rack = virtual − 1, physical slot = 30 + UUT slot (31–48).
  Physical rack must be in `PXE58_PHYSICAL_RACKS` (`{1,3,5,7,9,11,13,15}`) or
  `PXE50_PHYSICAL_RACKS` (`{21,23,25,27,29,31,33,35}`); anything else raises `ValueError`.
- `parse_range_list`, `parse_rack_slot_spec`, `build_rack_locations`: turn `--rack`/`--uut-slots`/`--pair`
  into an ordered, de-duplicated list of `Qxx1yy` locations. Supports `1-18`, physical `31-48`,
  mixed lists, and `all`. Preserves input order; never invents empty slots.
- `detect_pxe_group`: hostname heuristic (`202-58`/`58-l10`/`pxe58` → PXE58, `202-50`/`50-pxe`/`pxe50`
  → PXE50, else `UNKNOWN`). `UNKNOWN` is never treated as a verified match (`run_one_node` only
  raises `SKIP_WRONG_PXE` when detected group is known and mismatched).

### 1.2 RScmCli / system info
- `run_one_node` spawns `/bin/bash -lc "jumpin <rack>-<rm> rm"`, waits for `RSCM_PROMPT_RE`
  (`RScmCli#`), distinguishing `pexpect.TIMEOUT` → `JUMPIN_TIMEOUT` vs `pexpect.EOF` → `JUMPIN_EOF`.
- Sends `show system info -i <slot>`, parses SN via `parse_sn_from_system_info`
  (`SerialNumber:`, `Serial Number:`, `CSN`, `QCISN` patterns; falls back to `UNKNOWN_SN`).

### 1.3 HOST serial session state machine
- Sends `start serial session -i <slot>`, then loops on a 9-way `child.expect` covering:
  HOST root prompt, `login:`, `password:`, UEFI `Shell>`, continuation prompt (`\n>`, recovered via
  Ctrl-C), explicit `start serial session ... failed`, network errors, `pexpect.TIMEOUT`
  (press ENTER every `--host-enter-interval` sec to wake an idle console — intentional),
  and `pexpect.EOF`.
- Landing in `Shell>` invokes the UEFI PCI diagnostic path (`check_uefi_shell_pci`) **before**
  falling back to BMC — this ordering is a stated invariant.
- If HOST is never reached, `child` is closed and `check_bmc_2200` is invoked as a **diagnostic-only**
  fallback (not automatic recovery).

### 1.4 UEFI Shell PCI diagnostic
- `check_uefi_shell_pci` runs `pci`, `parse_uefi_pci_entries` extracts `(Seg,Bus,Dev,Func)` rows,
  `_direct_seg_jump`/`analyze_uefi_shell_pci` classify: `06→08` direct jump → `MISSING_6_8`
  (action: reseat MCIO cable 6-8), `16→18` direct jump → `GP_RISER` (action: reseat GP/GP riser),
  otherwise `SHELL_PCI_OK` or `SHELL_PCI_FAIL` (unparseable output).

### 1.5 BMC 2200 fallback
- `check_bmc_2200` re-spawns `jumpin`, waits for `RScmCli#`, sends
  `start serial session -i <slot> -p 2200`, loops on root/user shell prompt, `sudo -i`,
  `login:`→`root`, `password:`→`args.bmc_password`, stray `RScmCli#` (wake), landing in `Shell>`
  (wrong session type), explicit failure text, `TIMEOUT` (periodic ENTER), `EOF`.
- On success, runs a combined `i2cget`/`i2cdump` command wrapped in `__A1_BEGIN__`/`__A1_END__`
  markers (chosen specifically so serial echo doesn't false-match) and reads it back.
- `parse_a1_register` handles marker value, bare hex line, and `i2cdump` `a0:` row formats.
  `a1 == "0f"` → `S15`; other values → `BMC_A1_<value>`; unparseable → `BMC_REG_FAIL`;
  unreachable → `BLUE_RED`.

### 1.6 Failed-test discovery
- Local HOST logs first: greps `/test/console.log`, `/test/C4A14/log/M3_testlog.log`,
  `/test/C4A14/log/*.log` for FAIL/ERROR/AssertionError/START/END markers into a temp file, then
  `cat`s it back (chosen over direct grep-over-serial to avoid huge/echo-corrupted captures).
- `extract_failed_test`: valid test token = starts with letter/underscore, contains `_`. Explicitly
  guards against `ERROR:2026-07-11 ...` timestamp lines being parsed as a test name. Prefers
  explicit `FAIL:`/`ERROR:` lines, then `AssertionError:` / `failed with code`, then falls back to
  the START/END marker nearest (within 3000 chars, or 500 chars for same-name) a bare
  `[FAIL]`/`FAILED(...)`/`AssertionError:` marker.
- Archived RACKLOG fallback: only triggered when local logs found nothing **and** SN is known.
  Mounts `//10.0.3.254/RACKLOG` (CIFS, hard-coded username/password — see §3 Risks) at
  `/mnt/test_log`, searches `quanta/qmf/c4a14/l10/*/<sn_lowercase>/*.log` newest-first, greps the
  same failure patterns, re-runs `extract_failed_test` on the combined text.
- An explicit `--test` always takes precedence over auto-discovery, though `--log-file` is still
  consulted for an old-index hint.

### 1.7 startup_m3 menu and single-test execution
- `cd <workdir>`; sends `--startup-cmd` (default `./startup_m3 -s`).
- `collect_until_menu_prompt` waits for `MENU_PROMPT_RE` while live-printing any `[FAIL]` lines seen
  before the menu appears (covers pre-menu failures such as RM info validation).
- `parse_menu` extracts `(index) test_name` pairs. `choose_test_index`: use the historical index hint
  only if it's still present in the *live* menu; if the name maps to exactly one index, use it;
  if duplicated with no valid hint, **select the highest numeric index** and log
  `DUPLICATE_USED_HIGHEST` (a deliberate, documented compatibility behavior, not a bug).
- `runin_partnerdiag_all` is skipped by default (`--skip-runin-partnerdiag-all`, default True) →
  `SKIP_RUNIN`, because it can run for a very long time.
- Sends the chosen index; watches for menu-prompt-return, `[FAIL]`, `AssertionError:`,
  `FAILED(...)`, `ERROR:`, `[END]`, EOF, or TIMEOUT. `[END]` alone never means success or failure —
  it only starts a short window in which a following ERROR/FAILED summary is checked.
- **Early-fail-exit** (`--early-fail-exit`, default True): once a FAIL/ERROR pattern is seen, wait
  `--early-fail-wait` (default 15s) then move on rather than waiting out a multi-minute HMC/NV debug
  dump. This is an intentional throughput/completeness trade-off that must be preserved.

### 1.8 Result classification
- `extract_result`: prefers the full untruncated `[FAIL]` line (`extract_full_fail_line`, which
  strips everything before `[FAIL]` and prefers a detailed line over a `===...FAT test FAIL===`
  suite-level line) over any truncated fallback. FAIL beats PASS beats TIMEOUT beats UNKNOWN.
  `[END]` with no PASS/FAIL/ERROR summary → `UNKNOWN`, never `PASS`.

### 1.9 Reporting
- One per-attempt log file per node (`log_dir/<timestamp>_<loc>_Q<rack>_S<slot>[_<attempt>].log`);
  the attempt suffix (e.g. `_retry`) is what keeps first-pass and retry logs from overwriting each
  other.
- `append_summary`: single-writer-assumed, append-mode TSV, writes header only if file doesn't
  exist yet, sanitizes `\r`/`\n` in every cell, **does not truncate** `fail_message`.
- `print_results`: buckets results into single/bmc-manual/shell-manual/blue-red/host-fail/needs-review
  tables, tab-separated for copy/paste into Excel. `--full-output` adds a full detail dump.

### 1.10 Parallel execution and retry
- `--parallel` + `--jobs` runs nodes with a `ThreadPoolExecutor`, one `run_one_node` call per node
  (each opens its own `pexpect.spawn` and its own log file — no shared mutable session state).
- After a parallel pass, `--retry-parallel-failures` (default True) re-runs only results whose
  `result` is in `PARALLEL_RETRYABLE_RESULTS` **sequentially, once**, reusing the first pass's
  parsed `test_name` when available. The **final screen summary shows the retry result**; the TSV
  keeps both attempts (via the log/attempt-suffix mechanism).
- A separate, hidden legacy `--host-retry`/`--host-retry-timeout` switch (kept for CLI compatibility,
  suppressed from `--help`) retries only `HOST_FAIL` results.

### 1.11 CLI / interactive mode
- `argparse`-based with a mutually exclusive location-source group (`--loc`, `--locs`, `--loc-file`,
  `--rack`), falling back to an interactive wizard (`interactive_fill_args`) when none is given.
- Full flag list, defaults, and hidden flags are enumerated in `make_arg_parser()`
  (single_test_runner.py:1449-1516); notably `--bmc-password` defaults to a literal password
  visible in `--help` output (see §3).

---

## 2. Risks, hard-coded values, and things that cannot be safely assumed

| # | Finding | Location | Notes |
|---|---|---|---|
| 1 | **Hard-coded BMC password** as a visible `argparse` default | `--bmc-password` arg | Appears in `--help` output and in `ps`/process listings if passed explicitly. Existing behavior — CLAUDE.md requires credential migration to be a separate approved task, not bundled into V22. **Update:** migrated in V22 — `--bmc-password` now reads `BMC_PASSWORD` from the environment with no hard-coded fallback (v22/cli.py); V21 is unchanged and still hard-codes its default. |
| 2 | **Hard-coded RACKLOG username/password** built directly into a shell string sent via `pexpect` | RACKLOG mount command in `run_one_node` | The command is echoed by the serial console and captured by `child.logfile = lf`, so the password is written in cleartext into every per-node log file that reaches this code path. Same "preserve, don't silently migrate" constraint applies. **Update:** migrated in V22 — reads `RACKLOG_USERNAME`/`RACKLOG_PASSWORD` from the environment (v22/runner.py); V21 is unchanged. |
| 3 | **`run_one_node` is a ~450-line monolithic function** mixing: PXE check, jumpin, SN parse, HOST state machine, UEFI/BMC dispatch, log discovery (local + RACKLOG), menu parsing, test execution/watch loop, cleanup, and TSV write | single_test_runner.py:821-1275 | Matches CLAUDE.md §8 known risk. Cannot be unit tested as a whole; must be decomposed behind characterization tests, not rewritten from scratch. |
| 4 | **Import-time hard exit if `pexpect` is missing** (`sys.exit(2)` at module import) | single_test_runner.py:44-50 | Confirmed on this dev machine: `pexpect` is not installed here, so `import single_test_runner` currently exits immediately — meaning even the *pure* parsing functions cannot be unit-tested today without installing `pexpect` first. V22 must isolate parsing/mapping code in modules that do not import `pexpect` at all. |
| 5 | **TSV write is not thread-safe under `--parallel`** | `append_summary`, called from multiple `ThreadPoolExecutor` workers | Each `open(path, "a")` + `csv.writer.writerow` is not protected by a lock. Small rows are likely atomic on POSIX (< `PIPE_BUF`), but `fail_message` is explicitly *not* length-limited, so a long FAIL line from one worker can interleave with another worker's row. Explicitly flagged as a risk in CLAUDE.md §8. Must be fixed with a lock/single-writer path in V22, without changing the TSV schema. |
| 6 | **Broad `except Exception`** in several places: `check_bmc_2200`'s wait loop, `run_one_node`'s outer `try/except Exception as exc: result = "EXCEPTION"`, and multiple best-effort cleanup blocks | throughout | Some are appropriate hardware-boundary catches (cleanup, best-effort prompt sync); the outer `run_one_node` catch-all can mask a genuine programming bug as a hardware `EXCEPTION` result. V22 should narrow these to expected exception types where the boundary is a hardware/session call, while keeping a final safety-net catch only around the true hardware I/O boundary. |
| 7 | **Physical constants embedded as string/number literals scattered through functions** rather than named module constants: RACKLOG UNC path `//10.0.3.254/RACKLOG`, RACKLOG search path `quanta/qmf/c4a14/l10`, i2c bus `8` / address `0x0b` / register `0xa1`, mount point `/mnt/test_log`, default `--workdir` `/test/C4A14` | multiple | These are real hardware addresses, not guesses — V22 must preserve them exactly, just centralize as named constants for clarity/testability. **None of these values may be changed without explicit user confirmation**, per CLAUDE.md §3. |
| 8 | **`time.sleep(1)` after sending `quit`** in cleanup | single_test_runner.py:1247 | Acceptable per CLAUDE.md (not the primary synchronization mechanism, just a best-effort settle delay before `close(force=True)`), but should be called out explicitly rather than silently carried over. |
| 9 | **Hardware behaviors that must not be assumed / re-derived**, only preserved as observed: root-with-no-password HOST login flow; exact BMC prompt regexes (`BMC_PROMPT_RE`, `BMC_USER_PROMPT_RE`); the `06→08`/`16→18` UEFI PCI direct-jump semantics and their reseat actions; the `A1==0x0f → S15` mapping; the `DUPLICATE_USED_HIGHEST` menu tie-break; the specific grep patterns used against HOST logs. | multiple | None of these can be verified without rack access. V22 characterization tests will freeze *current* behavior from captured/sanitized text fixtures, not attempt to "improve" the classification logic. |
| 10 | **`--host-retry` is a suppressed/hidden legacy flag** with its own retry path separate from the newer `--retry-parallel-failures` mechanism | single_test_runner.py:1497-1500, 1630-1646 | Must be preserved for CLI backward compatibility even though it's undocumented in `--help`. |

---

## 3. Proposed architecture and file structure

Per CLAUDE.md §5's recommended staged architecture, applied under a new subdirectory so V21 stays
completely untouched at the top level:

```
SINGLE_TEST/
  single_test_runner.py          # UNCHANGED — V21, kept as rollback
  CLAUDE.md
  docs/
    V22_IMPLEMENTATION_PLAN.md    # this file
  v22/
    __init__.py
    models.py          # NodePlan, RunResult, Result enum/constants, PARALLEL_RETRYABLE_RESULTS
    mapping.py          # normalize_location, parse_location, parse_range_list,
                         # parse_rack_slot_spec, build_rack_locations, detect_pxe_group
                         # (NO pexpect import — pure, testable without pexpect installed)
    parsers.py          # extract_failed_test, parse_menu, choose_test_index,
                         # parse_sn_from_system_info, parse_sf_value, clean_one_line/full_line,
                         # extract_full_fail_line, extract_result, parse_uefi_pci_entries,
                         # _direct_seg_jump, analyze_uefi_shell_pci, parse_a1_register
                         # (NO pexpect import — pure, testable without pexpect installed)
    session.py          # Session protocol/interface wrapping pexpect.spawn (timeout-bounded
                         # send/expect), the ONLY module that imports pexpect at module level
    diagnostics.py       # check_uefi_shell_pci, check_bmc_2200 (use session.py abstraction,
                         # so a fake session can drive them in tests)
    runner.py            # run_one_node decomposed into an explicit state machine
                         # (jumpin -> system_info -> host_connect -> [uefi|bmc|log_discovery]
                         #  -> menu -> execute_test -> classify -> cleanup), each state a
                         # separately testable function/method
    reporting.py         # append_summary (with a write lock / single-writer queue),
                         # print_results, per-node log file naming — same TSV schema
    cli.py               # make_arg_parser, interactive_fill_args, parse_location_list_text,
                         # read_multiline_locations, main()
  tests/
    fixtures/            # sanitized captured console/log text, no real credentials/SNs
    test_mapping.py
    test_parsers.py
    test_reporting.py
    test_runner_state_machine.py   # uses a fake Session, no real pexpect/subprocess
    test_cli.py
```

Entry point: a small `single_test_runner_v22.py` at the top level (thin wrapper calling
`v22.cli.main()`) so the invocation command stays a single, discoverable file name, mirroring how
V21 is invoked today.

### Why this split
- `mapping.py` and `parsers.py` contain every function that is pure text-in/text-out logic today.
  None of them need `pexpect` — separating them from `session.py` means they (and their tests) work
  on *any* machine, including this Windows dev box where `pexpect` isn't installed.
- `session.py` is the single seam where a fake/mock implementation gets substituted in tests,
  addressing CLAUDE.md §8's point that `run_one_node` is hard to test because it's tied directly to
  real `pexpect.spawn`.
- `runner.py`'s state machine gives each HOST/BMC/menu/test-execution phase its own testable unit
  instead of one 450-line function, while the *sequence and decisions* stay identical to V21.
- `reporting.py` isolates the TSV write path so a lock (or single-writer queue) can be added in one
  place without touching business logic — directly addressing the parallel-write race in CLAUDE.md §8.

---

## 4. Compatibility requirements (carried into every phase)

- CLI flags, defaults, and hidden/suppressed flags identical to V21, including the legacy
  `--host-retry` path.
- TSV column names, order, and cell-sanitization behavior identical (`Time, PXE Host, PXE Group, RM,
  Location, Physical Rack, Physical Slot, UUTSN, MBSN, Test Item, Test Index, Single Test Result,
  Fail Message, Action, Log File`).
- All current result strings preserved verbatim, including PXE-group/BMC/Shell-PCI/exception results,
  and `PARALLEL_RETRYABLE_RESULTS` membership unchanged unless explicitly revisited with the user.
- Full, untruncated `[FAIL]` line capture and live-print behavior preserved.
- `runin_partnerdiag_all` skip-by-default behavior preserved.
- Odd/even rack mapping, PXE58/PXE50 rack sets, and slot validity ranges preserved exactly.
- Sequential-retry-after-parallel behavior (including "final summary shows retry result, TSV keeps
  both attempts") preserved.
- Per-node log naming/attempt-suffix scheme preserved.
- No new runtime dependencies beyond what V21 already requires (`pexpect`); test-only dependencies
  are addressed as an open question in §6.

---

## 5. Testing strategy

- **No test may contact a real PXE, RM, HOST, BMC, or RACKLOG share.** All tests run against sanitized
  text fixtures and a fake `Session` object.
- Test runner: **`unittest`** (Python stdlib, already available, requires no install) is proposed as
  the default so Phase 1's "no new dependencies without approval" rule is trivially satisfied. `pytest`
  is not currently installed in this dev environment; if you'd like `pytest` instead, that needs an
  explicit approval since installing it is a new dependency (see open question in §6).
- **Characterization tests first**: before any extraction, write tests that call the *current*
  `single_test_runner.py` pure functions (`extract_failed_test`, `parse_menu`, `choose_test_index`,
  `extract_result`, `parse_location`, etc.) directly and lock in today's outputs on fixture text. These
  require `pexpect` to be installed in the test environment purely because of the module-level import
  guard (finding #4 above) — worth flagging since it means characterization tests can't run on this
  machine until `pexpect` is installed here, or until the fixture-driving harness imports the target
  functions from the new `v22/mapping.py`/`v22/parsers.py` copies instead and diffs outputs.
- Required coverage (from CLAUDE.md §6), mapped to modules:
  - `mapping.py`: odd/even mapping, both PXE groups, boundary slots 1/18/31/48, invalid 19–30, rack
    list/pair/all/mixed/order/dedup.
  - `parsers.py`: timestamped `ERROR:2026-...` false-positive prevention; every supported failed-test
    log format; duplicate live-menu names plus historical index hint; full detailed `[FAIL]` line vs.
    overall suite failure; PASS/FAIL/ERROR/TIMEOUT/`[END]`-only/UNKNOWN classification; UEFI `06→08`
    and `16→18` patterns plus normal/invalid `pci` output; A1 parsing from all three source formats.
  - `session.py`/`runner.py` (via fake `Session`): prompt timeout, EOF, login, continuation prompt,
    Shell, HOST, BMC state transitions; retryable vs. non-retryable result classification.
  - `reporting.py`: TSV header/order, cell sanitization, append behavior, and a concurrency test that
    spins up multiple threads writing rows simultaneously and asserts no row corruption.
  - `cli.py`: `--dry-run` must not spawn a session or execute a rack command (assert on a fake/spy
    session that no `spawn`/`sendline` ever occurs).
- Comparison testing: once `v22` mirrors a given behavior, run both V21's function and V22's
  equivalent against the same fixture and assert equal output, before wiring that piece into the
  new orchestrator.

---

## 6. Implementation phases

Following CLAUDE.md §5's migration sequence:

1. **Phase 1 (this document)** — analysis, inventory, risk list, architecture proposal. No code
   changes. *(Complete — awaiting approval.)*
2. **Phase 2** — scaffold `v22/` package structure and `tests/` layout (empty modules + `__init__.py`
   only); no logic moved yet. Confirm `unittest` vs `pytest` decision first.
3. **Phase 3** — extract `mapping.py` verbatim from V21 (copy, not rewrite) + characterization tests
   proving identical output to V21 across all required coverage in §5.
4. **Phase 4** — extract `parsers.py` verbatim + characterization tests (this is the largest and
   highest-risk parsing surface: `extract_failed_test`, `extract_result`, `analyze_uefi_shell_pci`,
   `parse_a1_register`).
5. **Phase 5** — design `session.py`'s `Session` protocol/interface and a fake implementation for
   tests; no behavior change, just the seam.
6. **Phase 6** — build `diagnostics.py` (`check_uefi_shell_pci`, `check_bmc_2200`) against the
   `Session` interface; test with fake sessions replaying sanitized transcripts.
7. **Phase 7** — decompose `runner.py`'s state machine from `run_one_node`, one phase at a time
   (jumpin → system info → HOST connect → discovery → menu → execute → classify → cleanup), each
   with its own fake-session test, then an end-to-end fake-session test reproducing a full V21 run.
8. **Phase 8** — build `reporting.py` with a thread-safe single-writer TSV path (lock or queue) and
   a concurrency test; verify header/columns/sanitization match V21 byte-for-byte on the same inputs.
9. **Phase 9** — build `cli.py` + `single_test_runner_v22.py` entry point; verify `--dry-run` output
   matches V21's `--dry-run` output for the same inputs, and that no `--help` flag is missing/renamed.
10. **Phase 10** — full offline regression: run the whole `tests/` suite; run V22's `--dry-run` for
    every required coverage case in §5 side-by-side with V21's `--dry-run`.
11. **Phase 11 (requires your explicit go-ahead, on the correct PXE)** — real `--dry-run` on the
    correct PXE (still no rack commands). Then a single explicitly-selected pilot node, sequential
    only. Then sequential expansion. Parallel mode enabled only after sequential stability, matching
    CLAUDE.md's migration sequence.

Each phase ends with: `python -m py_compile` on changed files, the relevant test subset, a diff
review, and a short report of what's proven offline vs. what still needs rack validation — per
CLAUDE.md §2's after-changes checklist.

---

## 7. Open questions requiring your confirmation before Phase 2

1. **Test framework**: use stdlib `unittest` (no install needed, works today), or approve installing
   `pytest` (and, separately, `pexpect` on this dev machine so characterization tests can import the
   V21 module directly)?
2. **Entry point naming**: is `single_test_runner_v22.py` (thin wrapper over `v22/cli.py`) the name
   you want, or a different name/location?
3. **Package location**: `v22/` as a subdirectory of `SINGLE_TEST/` as proposed, or do you want the
   new modules under a differently named directory (e.g. `src/`, `v22_runner/`)?
4. **Credential handling in V22**: keep the exact same hard-coded credential defaults (`--bmc-password`,
   RACKLOG username/password) byte-for-byte as legacy compatibility data (my assumption per CLAUDE.md
   §3/§8), with any credential migration deferred to a separate, later, explicitly-approved task?
   **Resolved:** approved as a follow-up task before pushing this repo to GitHub — V22 now reads both
   from `BMC_PASSWORD`/`RACKLOG_USERNAME`/`RACKLOG_PASSWORD` environment variables with no hard-coded
   fallback; V21 is untouched and keeps its original hard-coded defaults (and is excluded from the
   GitHub repo via `.gitignore` for that reason).
5. **`run_one_node` decomposition depth**: confirm you want the state-machine split proposed in §3/§6
   (one function per phase), rather than a lighter-touch refactor that just extracts pure parsing but
   leaves orchestration mostly monolithic.
6. **TSV concurrency fix**: confirm a simple `threading.Lock` around the existing append-mode write is
   sufficient (my default assumption), versus a single-writer queue/thread — the lock is simpler and
   keeps the exact same file-write code path, which seems more in the spirit of "smallest safe change."
7. Anything about BMC/UEFI/RACKLOG hardware behavior you already know has changed since this V21
   copy was captured, that I should *not* assume still holds when writing characterization fixtures?

No code beyond this document and the empty `docs/` directory has been created or modified. V21
(`single_test_runner.py`) is untouched. Waiting for your go-ahead on the open questions above before
starting Phase 2.
