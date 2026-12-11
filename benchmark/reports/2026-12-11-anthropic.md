# Sift benchmark

## Summary

| Mapping | PRs | Recall | Inline recall | Candidate recall | Posted | Precision | Unmatched/PR (inline) | USD total | USD/PR | Median s | p90 s | Err | Skip | Incomplete |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| haiku-sonnet | 16 | 29% | 29% | 40% | 16 | 88% | 0.12 (0.12) | 0.37 | 0.023 | 25 | 33 | 0 | 0 | 0 |
| sonnet-haiku | 16 | 35% | 35% | 60% | 19 | 95% | 0.06 (0.06) | 1.05 | 0.066 | 24 | 32 | 0 | 0 | 3 |
| sonnet-opus | 16 | 38% | 38% | 58% | 23 | 83% | 0.25 (0.25) | 2.11 | 0.132 | 27 | 41 | 0 | 0 | 0 |
| sonnet-sonnet | 16 | 35% | 35% | 56% | 21 | 81% | 0.25 (0.25) | 1.67 | 0.105 | 28 | 38 | 0 | 0 | 1 |

Recall counts a known issue as found when a posted finding (inline or in the summary) describes it. Candidate recall counts issues any finder candidate described, before the verifier. Reviews that failed or were skipped count as finding nothing. "Unmatched" means a posted finding the judge could not tie to a known issue. It is not proof of a false positive, because the known issues may be incomplete. Precision is matched posted findings over posted findings, so two findings on one issue both count as matched.

## Cost by role

| Mapping | finder USD | verifier USD |
|---|---|---|
| haiku-sonnet | 0.058 | 0.307 |
| sonnet-haiku | 1.015 | 0.034 |
| sonnet-opus | 1.017 | 1.096 |
| sonnet-sonnet | 1.065 | 0.608 |

## Errors, skips and incomplete reviews

- sonnet-haiku on aspnetcore#3: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on dify#6: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on redis#5: incomplete, 2 finding(s) could not be verified
- sonnet-sonnet on aspnetcore#2: incomplete, 2 finding(s) could not be verified

## Per case

### Ghost#5

https://github.com/agentic-review-benchmarks/Ghost/pull/5

- `Ghost#5/1` Potential undefined return value breaks type contract (apps/signup-form/src/utils/helpers.tsx:40-46)
- `Ghost#5/2` Loading state not reset in minimal mode success case (apps/signup-form/src/components/pages/form-page.tsx:27-30)
- `Ghost#5/3` Email trimming creates validation and display inconsistency (apps/signup-form/src/components/pages/form-view.tsx:54-56)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `Ghost#5/1` | `Ghost#5/2`, `Ghost#5/3` | `Ghost#5/2` | 0 |
| sonnet-haiku | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | `Ghost#5/3` | 0 |
| sonnet-opus | `Ghost#5/1`, `Ghost#5/2` | `Ghost#5/3` | `Ghost#5/3` | 0 |
| sonnet-sonnet | `Ghost#5/1` | `Ghost#5/2`, `Ghost#5/3` | `Ghost#5/2` | 0 |

### Ghost#6

https://github.com/agentic-review-benchmarks/Ghost/pull/6

- `Ghost#6/1` Job scheduler will never schedule on first invocation (ghost/core/core/server/services/member-welcome-emails/jobs/index.js:15-15)
- `Ghost#6/2` Incorrect logical operator allows unwanted welcome email triggers (ghost/core/core/server/services/members/members-api/repositories/MemberRepository.js:342-342)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| sonnet-haiku | `Ghost#6/1` | `Ghost#6/2` | `Ghost#6/2` | 0 |
| sonnet-opus | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| sonnet-sonnet | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |

### aspnetcore#2

https://github.com/agentic-review-benchmarks/aspnetcore/pull/2

- `aspnetcore#2/1` Incorrect boolean operator in regex validation (src/Components/test/E2ETest/ServerExecutionTests/WebSocketCompressionTests.cs:107-110)
- `aspnetcore#2/2` Disposal order causing potential race condition (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:210-214)
- `aspnetcore#2/3` Race condition from premature TaskCompletionSource recreation (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:406-417)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#2/1` | `aspnetcore#2/2`, `aspnetcore#2/3` | none | 0 |
| sonnet-haiku | `aspnetcore#2/1`, `aspnetcore#2/3` | `aspnetcore#2/2` | none | 0 |
| sonnet-opus | `aspnetcore#2/1`, `aspnetcore#2/3` | `aspnetcore#2/2` | none | 0 |
| sonnet-sonnet | `aspnetcore#2/1` | `aspnetcore#2/2`, `aspnetcore#2/3` | `aspnetcore#2/3` | 0 |

### aspnetcore#3

https://github.com/agentic-review-benchmarks/aspnetcore/pull/3

- `aspnetcore#3/1` Case-insensitive path comparison on Unix breaks certificate directory detection (src/Shared/CertificateGeneration/UnixCertificateManager.cs:373-376)
- `aspnetcore#3/2` Using display path instead of actual path breaks certificate directory validation (src/Shared/CertificateGeneration/UnixCertificateManager.cs:364-365)
- `aspnetcore#3/3` Incorrect event level causes important certificate warnings to be suppressed in non-verbose mode (src/Tools/dotnet-dev-certs/src/Program.cs:132-135)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#3/2` | `aspnetcore#3/1`, `aspnetcore#3/3` | none | 0 |
| sonnet-haiku | `aspnetcore#3/2` | `aspnetcore#3/1`, `aspnetcore#3/3` | none | 0 |
| sonnet-opus | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 1 |
| sonnet-sonnet | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 0 |

### cal.com#15

https://github.com/agentic-review-benchmarks/cal.com/pull/15

- `cal.com#15/1` Type mismatch in Slot.userIds changes number[] to string[] (packages/platform/atoms/booker/types.ts:17-23)
- `cal.com#15/2` Type inconsistency in SlotInfo.fromUser.id changes number to string (packages/platform/atoms/booker/types.ts:115-128)
- `cal.com#15/3` Type mismatch in availability.days changes number[] to string[] (packages/platform/atoms/hooks/schedules/types.ts:16-30)
- `cal.com#15/4` Zod schema validation replaced with unsafe manual validation (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3`, `cal.com#15/4` | `cal.com#15/1` | 0 |
| sonnet-haiku | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |
| sonnet-opus | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |
| sonnet-sonnet | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |

### cal.com#7

https://github.com/agentic-review-benchmarks/cal.com/pull/7

- `cal.com#7/1` Generic calendar suffix filtering includes disabled providers (packages/features/calendar-subscription/adapters/AdaptersFactory.ts:67-70)
- `cal.com#7/2` Empty suffix array incorrectly bypasses generic calendar filtering (packages/features/selectedCalendar/repositories/SelectedCalendarRepository.ts:41-47)
- `cal.com#7/3` Incomplete class rename breaks all imports and causes runtime failures (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |
| sonnet-haiku | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/1`, `cal.com#7/3` | 0 |
| sonnet-opus | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |
| sonnet-sonnet | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |

### dify#6

https://github.com/agentic-review-benchmarks/dify/pull/6

- `dify#6/1` Incorrect EHLO hostname parameter in opportunistic TLS mode (api/libs/smtp.py:33-36)
- `dify#6/2` Empty string fallback breaks SMTP local_hostname default behavior (api/libs/smtp.py:25-25)
- `dify#6/3` Redundant empty string to None conversion defeats purpose of hostname override (api/libs/smtp.py:28-30)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | none | 0 |
| sonnet-haiku | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |
| sonnet-opus | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |
| sonnet-sonnet | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |

### dify#9

https://github.com/agentic-review-benchmarks/dify/pull/9

- `dify#9/1` Query parameter naming collision between plugin page and marketplace (web/app/components/plugins/marketplace/atoms.ts:22-24)
- `dify#9/2` Inverted logic for search mode activation based on category collections (web/app/components/plugins/marketplace/atoms.ts:35-45)
- `dify#9/3` Reverted query parameter change breaks plugin page tab navigation (web/app/components/plugins/plugin-page/context.tsx:71-73)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-haiku | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-opus | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-sonnet | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 1 |

### firefox-ios#13

https://github.com/agentic-review-benchmarks/firefox-ios/pull/13

- `firefox-ios#13/1` Incorrect logical operator in tearDown causing theme reset to be skipped for all iPad tests (firefox-ios/firefox-ios-tests/Tests/XCUITests/OnboardingTests.swift:27-35)
- `firefox-ios#13/2` Insufficient timeout for paste permission dialog causing test flakiness (firefox-ios/firefox-ios-tests/Tests/XCUITests/BaseTestCase.swift:468-473)
- `firefox-ios#13/3` Long-press duration too short to trigger context menu in bookmark sharing test (firefox-ios/firefox-ios-tests/Tests/XCUITests/ShareLongPressTests.swift:243-249)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |
| sonnet-haiku | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |
| sonnet-opus | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 1 |
| sonnet-sonnet | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |

### firefox-ios#4

https://github.com/agentic-review-benchmarks/firefox-ios/pull/4

- `firefox-ios#4/1` Missing clipboard verification after copy operation (firefox-ios/firefox-ios-tests/Tests/XCUITests/ClipBoardTests.swift:66-71)
- `firefox-ios#4/2` Incorrect UI element verification for light theme selection (firefox-ios/firefox-ios-tests/Tests/XCUITests/DisplaySettingsTests.swift:51-54)
- `firefox-ios#4/3` Navigation timing issue in settings toggle verification (firefox-ios/firefox-ios-tests/Tests/XCUITests/HomePageSettingsUITest.swift:155-156)
- `firefox-ios#4/4` Public methods lack required documentation comments (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/2` | 0 |
| sonnet-haiku | `firefox-ios#4/2` | `firefox-ios#4/1`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/3` | 0 |
| sonnet-opus | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |
| sonnet-sonnet | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |

### prefect#5

https://github.com/agentic-review-benchmarks/prefect/pull/5

- `prefect#5/1` Incorrect string matching for path prefix detection causes false positives (src/integrations/prefect-gcp/prefect_gcp/cloud_storage.py:734-735)
- `prefect#5/2` Incorrect parameter name prevents timeout configuration in test harness (src/integrations/prefect-gcp/tests/conftest.py:19-19)
- `prefect#5/3` Test constructs invalid path with double slashes (src/integrations/prefect-gcp/tests/test_cloud_storage.py:158-158)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 2 |
| sonnet-haiku | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 1 |
| sonnet-opus | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 1 |
| sonnet-sonnet | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 2 |

### prefect#8

https://github.com/agentic-review-benchmarks/prefect/pull/8

- `prefect#8/1` Wrong static subpath used for V2 UI (src/prefect/server/api/server.py:462-469)
- `prefect#8/2` Path mismatch for V2 UI static files (src/prefect/__init__.py:67-72)
- `prefect#8/3` Experimental V2 UI enabled by default (src/prefect/settings/models/server/ui.py:22-25)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#8/3` | `prefect#8/1`, `prefect#8/2` | none | 0 |
| sonnet-haiku | `prefect#8/1` | `prefect#8/2`, `prefect#8/3` | `prefect#8/2`, `prefect#8/3` | 0 |
| sonnet-opus | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | none | 0 |
| sonnet-sonnet | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | none | 0 |

### redis#5

https://github.com/agentic-review-benchmarks/redis/pull/5

- `redis#5/1` Incorrect memory calculation for QUICKLIST due to wrong denominator (src/object.c:1234-1239)
- `redis#5/2` Variable shadowing breaks sampling consistency for STREAM objects (src/object.c:1318-1319)
- `redis#5/3` Double-counting last listpack in STREAM memory calculation (src/object.c:1326-1336)
- `redis#5/4` Unused variable 'elecount' causes build failure with -Werror (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 0 |
| sonnet-haiku | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 0 |
| sonnet-opus | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |
| sonnet-sonnet | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |

### redis#9

https://github.com/agentic-review-benchmarks/redis/pull/9

- `redis#9/1` HINCRBYFLOAT removes field expiration time locally on master (src/t_hash.c:2559-2559)
- `redis#9/2` Incorrect argument count in rewriteClientCommandVector causes malformed replication (src/t_hash.c:2571-2572)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-haiku | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-opus | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-sonnet | `redis#9/1`, `redis#9/2` | none | none | 0 |

### tauri#10

https://github.com/agentic-review-benchmarks/tauri/pull/10

- `tauri#10/1` Cookie deletion incorrectly calls SetCookie instead of DeleteCookie (crates/tauri-runtime-wry/src/lib.rs:1712-1722)
- `tauri#10/2` Window size applied before position in window_features causing incorrect window placement (crates/tauri/src/webview/webview_window.rs:1315-1322)
- `tauri#10/3` Changed window naming pattern breaks window label consistency (examples/api/src-tauri/src/lib.rs:87-94)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-haiku | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-opus | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-sonnet | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |

### tauri#9

https://github.com/agentic-review-benchmarks/tauri/pull/9

- `tauri#9/1` Incorrect tauri version in metadata file (crates/tauri-cli/metadata-v2.json:6-6)
- `tauri#9/2` Dependency version mismatch for tauri-bundler (crates/tauri-cli/Cargo.toml:50-50)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| sonnet-haiku | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| sonnet-opus | none | `tauri#9/1`, `tauri#9/2` | `tauri#9/1` | 0 |
| sonnet-sonnet | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
