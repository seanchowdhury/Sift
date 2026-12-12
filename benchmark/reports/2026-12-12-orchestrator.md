# Sift benchmark

## Summary

| Mapping | PRs | Recall | Inline recall | Candidate recall | Posted | Precision | Unmatched/PR (inline) | USD total | USD/PR | Median s | p90 s | Err | Skip | Incomplete |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| claude-code-only | 16 | 38% | 38% | 46% | 21 | 86% | 0.19 (0.19) | 1.05 | 0.066 | 21 | 28 | 0 | 0 | 0 |
| codex-only | 16 | 48% | 48% | 60% | 26 | 88% | 0.19 (0.19) | 8.95 | 0.559 | 30 | 42 | 0 | 0 | 0 |
| pr-agent+claude-code | 16 | 46% | 46% | 62% | 25 | 88% | 0.19 (0.19) | 3.29 | 0.206 | 37 | 46 | 0 | 0 | 0 |
| pr-agent-deep | 16 | 44% | 44% | 60% | 25 | 88% | 0.19 (0.19) | 2.25 | 0.141 | 32 | 38 | 0 | 0 | 0 |

Recall counts a known issue as found when a posted finding (inline or in the summary) describes it. Candidate recall counts issues any finder candidate described, before the verifier. Reviews that failed or were skipped count as finding nothing. "Unmatched" means a posted finding the judge could not tie to a known issue. It is not proof of a false positive, because the known issues may be incomplete. Precision is matched posted findings over posted findings, so two findings on one issue both count as matched.

## By stage

| Mapping | Candidates/PR | Candidate hit rate | Finder USD/PR | Verifier kept (matched) | Verifier rejected (unmatched) | Verifier no answer | Verifier USD/PR |
|---|---|---|---|---|---|---|---|
| claude-code-only | 1.6 | 85% | 0.028 | 91% | 0% | 0.0% | 0.037 |
| codex-only | 2.2 | 81% | 0.500 | 100% | 43% | 0.0% | 0.059 |
| pr-agent+claude-code | 4.6 | 66% | 0.000 | 88% | 48% | 0.0% | 0.110 |
| pr-agent-deep | 3.2 | 65% | 0.068 | 91% | 56% | 0.0% | 0.072 |

The finder columns describe what the finder proposed, before any verification. The verifier columns split its verdicts by whether the judge tied the candidate to a known issue; `unsure` counts as rejected, because Sift does not post it.

## Orchestration

| Mapping | USD per known bug found | Unique recall per harness | Agreed posted | Precision of agreed | Verifier calls saved by the merge |
|---|---|---|---|---|---|
| claude-code-only | $0.06 | claude-code 20 | 0 | n/a | 0 |
| codex-only | $0.39 | codex 29 | 0 | n/a | 0 |
| pr-agent+claude-code | $0.15 | claude-code 2, pr-agent 8 | 9 | 100% | 26 |
| pr-agent-deep | $0.11 | pr-agent 26 | 0 | n/a | 16 |

Unique recall counts known issues that candidates from one harness alone described, among the candidates the verifier confirmed. An agreed finding was reported by two or more harnesses, and its precision is the share of those that describe a known issue. Each candidate the merge folded into another is one verifier call saved. USD per known bug is the mapping's total cost over the known issues its posted findings described.

## Per case

### Ghost#5

https://github.com/agentic-review-benchmarks/Ghost/pull/5

- `Ghost#5/1` Potential undefined return value breaks type contract (apps/signup-form/src/utils/helpers.tsx:40-46)
- `Ghost#5/2` Loading state not reset in minimal mode success case (apps/signup-form/src/components/pages/form-page.tsx:27-30)
- `Ghost#5/3` Email trimming creates validation and display inconsistency (apps/signup-form/src/components/pages/form-view.tsx:54-56)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | none | 0 |
| codex-only | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | none | 0 |
| pr-agent+claude-code | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | `Ghost#5/3` | 0 |
| pr-agent-deep | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | `Ghost#5/3` | 0 |

### Ghost#6

https://github.com/agentic-review-benchmarks/Ghost/pull/6

- `Ghost#6/1` Job scheduler will never schedule on first invocation (ghost/core/core/server/services/member-welcome-emails/jobs/index.js:15-15)
- `Ghost#6/2` Incorrect logical operator allows unwanted welcome email triggers (ghost/core/core/server/services/members/members-api/repositories/MemberRepository.js:342-342)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| codex-only | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| pr-agent+claude-code | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| pr-agent-deep | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |

### aspnetcore#2

https://github.com/agentic-review-benchmarks/aspnetcore/pull/2

- `aspnetcore#2/1` Incorrect boolean operator in regex validation (src/Components/test/E2ETest/ServerExecutionTests/WebSocketCompressionTests.cs:107-110)
- `aspnetcore#2/2` Disposal order causing potential race condition (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:210-214)
- `aspnetcore#2/3` Race condition from premature TaskCompletionSource recreation (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:406-417)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | none | `aspnetcore#2/1`, `aspnetcore#2/2`, `aspnetcore#2/3` | `aspnetcore#2/1` | 0 |
| codex-only | none | `aspnetcore#2/1`, `aspnetcore#2/2`, `aspnetcore#2/3` | `aspnetcore#2/1`, `aspnetcore#2/3` | 0 |
| pr-agent+claude-code | none | `aspnetcore#2/1`, `aspnetcore#2/2`, `aspnetcore#2/3` | `aspnetcore#2/1`, `aspnetcore#2/3` | 0 |
| pr-agent-deep | `aspnetcore#2/3` | `aspnetcore#2/1`, `aspnetcore#2/2` | `aspnetcore#2/1` | 0 |

### aspnetcore#3

https://github.com/agentic-review-benchmarks/aspnetcore/pull/3

- `aspnetcore#3/1` Case-insensitive path comparison on Unix breaks certificate directory detection (src/Shared/CertificateGeneration/UnixCertificateManager.cs:373-376)
- `aspnetcore#3/2` Using display path instead of actual path breaks certificate directory validation (src/Shared/CertificateGeneration/UnixCertificateManager.cs:364-365)
- `aspnetcore#3/3` Incorrect event level causes important certificate warnings to be suppressed in non-verbose mode (src/Tools/dotnet-dev-certs/src/Program.cs:132-135)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `aspnetcore#3/2` | `aspnetcore#3/1`, `aspnetcore#3/3` | none | 1 |
| codex-only | `aspnetcore#3/1`, `aspnetcore#3/2`, `aspnetcore#3/3` | none | none | 1 |
| pr-agent+claude-code | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 1 |
| pr-agent-deep | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 1 |

### cal.com#15

https://github.com/agentic-review-benchmarks/cal.com/pull/15

- `cal.com#15/1` Type mismatch in Slot.userIds changes number[] to string[] (packages/platform/atoms/booker/types.ts:17-23)
- `cal.com#15/2` Type inconsistency in SlotInfo.fromUser.id changes number to string (packages/platform/atoms/booker/types.ts:115-128)
- `cal.com#15/3` Type mismatch in availability.days changes number[] to string[] (packages/platform/atoms/hooks/schedules/types.ts:16-30)
- `cal.com#15/4` Zod schema validation replaced with unsafe manual validation (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `cal.com#15/1` | `cal.com#15/2`, `cal.com#15/3`, `cal.com#15/4` | none | 0 |
| codex-only | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/4` | none | 0 |
| pr-agent+claude-code | `cal.com#15/1`, `cal.com#15/4` | `cal.com#15/2`, `cal.com#15/3` | none | 0 |
| pr-agent-deep | `cal.com#15/1`, `cal.com#15/4` | `cal.com#15/2`, `cal.com#15/3` | none | 0 |

### cal.com#7

https://github.com/agentic-review-benchmarks/cal.com/pull/7

- `cal.com#7/1` Generic calendar suffix filtering includes disabled providers (packages/features/calendar-subscription/adapters/AdaptersFactory.ts:67-70)
- `cal.com#7/2` Empty suffix array incorrectly bypasses generic calendar filtering (packages/features/selectedCalendar/repositories/SelectedCalendarRepository.ts:41-47)
- `cal.com#7/3` Incomplete class rename breaks all imports and causes runtime failures (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `cal.com#7/3` | `cal.com#7/1`, `cal.com#7/2` | none | 0 |
| codex-only | `cal.com#7/3` | `cal.com#7/1`, `cal.com#7/2` | none | 0 |
| pr-agent+claude-code | `cal.com#7/3` | `cal.com#7/1`, `cal.com#7/2` | none | 0 |
| pr-agent-deep | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |

### dify#6

https://github.com/agentic-review-benchmarks/dify/pull/6

- `dify#6/1` Incorrect EHLO hostname parameter in opportunistic TLS mode (api/libs/smtp.py:33-36)
- `dify#6/2` Empty string fallback breaks SMTP local_hostname default behavior (api/libs/smtp.py:25-25)
- `dify#6/3` Redundant empty string to None conversion defeats purpose of hostname override (api/libs/smtp.py:28-30)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |
| codex-only | `dify#6/1` | `dify#6/2`, `dify#6/3` | none | 0 |
| pr-agent+claude-code | `dify#6/1` | `dify#6/2`, `dify#6/3` | none | 0 |
| pr-agent-deep | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |

### dify#9

https://github.com/agentic-review-benchmarks/dify/pull/9

- `dify#9/1` Query parameter naming collision between plugin page and marketplace (web/app/components/plugins/marketplace/atoms.ts:22-24)
- `dify#9/2` Inverted logic for search mode activation based on category collections (web/app/components/plugins/marketplace/atoms.ts:35-45)
- `dify#9/3` Reverted query parameter change breaks plugin page tab navigation (web/app/components/plugins/plugin-page/context.tsx:71-73)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `dify#9/1`, `dify#9/2` | `dify#9/3` | none | 0 |
| codex-only | `dify#9/1`, `dify#9/2` | `dify#9/3` | none | 0 |
| pr-agent+claude-code | `dify#9/1`, `dify#9/2` | `dify#9/3` | none | 0 |
| pr-agent-deep | `dify#9/1`, `dify#9/2` | `dify#9/3` | none | 0 |

### firefox-ios#13

https://github.com/agentic-review-benchmarks/firefox-ios/pull/13

- `firefox-ios#13/1` Incorrect logical operator in tearDown causing theme reset to be skipped for all iPad tests (firefox-ios/firefox-ios-tests/Tests/XCUITests/OnboardingTests.swift:27-35)
- `firefox-ios#13/2` Insufficient timeout for paste permission dialog causing test flakiness (firefox-ios/firefox-ios-tests/Tests/XCUITests/BaseTestCase.swift:468-473)
- `firefox-ios#13/3` Long-press duration too short to trigger context menu in bookmark sharing test (firefox-ios/firefox-ios-tests/Tests/XCUITests/ShareLongPressTests.swift:243-249)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |
| codex-only | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 0 |
| pr-agent+claude-code | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 0 |
| pr-agent-deep | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 0 |

### firefox-ios#4

https://github.com/agentic-review-benchmarks/firefox-ios/pull/4

- `firefox-ios#4/1` Missing clipboard verification after copy operation (firefox-ios/firefox-ios-tests/Tests/XCUITests/ClipBoardTests.swift:66-71)
- `firefox-ios#4/2` Incorrect UI element verification for light theme selection (firefox-ios/firefox-ios-tests/Tests/XCUITests/DisplaySettingsTests.swift:51-54)
- `firefox-ios#4/3` Navigation timing issue in settings toggle verification (firefox-ios/firefox-ios-tests/Tests/XCUITests/HomePageSettingsUITest.swift:155-156)
- `firefox-ios#4/4` Public methods lack required documentation comments (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2` | 0 |
| codex-only | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |
| pr-agent+claude-code | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |
| pr-agent-deep | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2` | 0 |

### prefect#5

https://github.com/agentic-review-benchmarks/prefect/pull/5

- `prefect#5/1` Incorrect string matching for path prefix detection causes false positives (src/integrations/prefect-gcp/prefect_gcp/cloud_storage.py:734-735)
- `prefect#5/2` Incorrect parameter name prevents timeout configuration in test harness (src/integrations/prefect-gcp/tests/conftest.py:19-19)
- `prefect#5/3` Test constructs invalid path with double slashes (src/integrations/prefect-gcp/tests/test_cloud_storage.py:158-158)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 1 |
| codex-only | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 1 |
| pr-agent+claude-code | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 1 |
| pr-agent-deep | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 1 |

### prefect#8

https://github.com/agentic-review-benchmarks/prefect/pull/8

- `prefect#8/1` Wrong static subpath used for V2 UI (src/prefect/server/api/server.py:462-469)
- `prefect#8/2` Path mismatch for V2 UI static files (src/prefect/__init__.py:67-72)
- `prefect#8/3` Experimental V2 UI enabled by default (src/prefect/settings/models/server/ui.py:22-25)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | none | 0 |
| codex-only | `prefect#8/1`, `prefect#8/2`, `prefect#8/3` | none | none | 0 |
| pr-agent+claude-code | `prefect#8/1`, `prefect#8/2`, `prefect#8/3` | none | none | 0 |
| pr-agent-deep | `prefect#8/1`, `prefect#8/2`, `prefect#8/3` | none | none | 0 |

### redis#5

https://github.com/agentic-review-benchmarks/redis/pull/5

- `redis#5/1` Incorrect memory calculation for QUICKLIST due to wrong denominator (src/object.c:1234-1239)
- `redis#5/2` Variable shadowing breaks sampling consistency for STREAM objects (src/object.c:1318-1319)
- `redis#5/3` Double-counting last listpack in STREAM memory calculation (src/object.c:1326-1336)
- `redis#5/4` Unused variable 'elecount' causes build failure with -Werror (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |
| codex-only | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |
| pr-agent+claude-code | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |
| pr-agent-deep | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |

### redis#9

https://github.com/agentic-review-benchmarks/redis/pull/9

- `redis#9/1` HINCRBYFLOAT removes field expiration time locally on master (src/t_hash.c:2559-2559)
- `redis#9/2` Incorrect argument count in rewriteClientCommandVector causes malformed replication (src/t_hash.c:2571-2572)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `redis#9/1`, `redis#9/2` | none | none | 0 |
| codex-only | `redis#9/1`, `redis#9/2` | none | none | 0 |
| pr-agent+claude-code | `redis#9/1`, `redis#9/2` | none | none | 0 |
| pr-agent-deep | `redis#9/1`, `redis#9/2` | none | none | 0 |

### tauri#10

https://github.com/agentic-review-benchmarks/tauri/pull/10

- `tauri#10/1` Cookie deletion incorrectly calls SetCookie instead of DeleteCookie (crates/tauri-runtime-wry/src/lib.rs:1712-1722)
- `tauri#10/2` Window size applied before position in window_features causing incorrect window placement (crates/tauri/src/webview/webview_window.rs:1315-1322)
- `tauri#10/3` Changed window naming pattern breaks window label consistency (examples/api/src-tauri/src/lib.rs:87-94)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| codex-only | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| pr-agent+claude-code | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| pr-agent-deep | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |

### tauri#9

https://github.com/agentic-review-benchmarks/tauri/pull/9

- `tauri#9/1` Incorrect tauri version in metadata file (crates/tauri-cli/metadata-v2.json:6-6)
- `tauri#9/2` Dependency version mismatch for tauri-bundler (crates/tauri-cli/Cargo.toml:50-50)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| claude-code-only | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| codex-only | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| pr-agent+claude-code | `tauri#9/1` | `tauri#9/2` | none | 0 |
| pr-agent-deep | `tauri#9/1` | `tauri#9/2` | none | 0 |
