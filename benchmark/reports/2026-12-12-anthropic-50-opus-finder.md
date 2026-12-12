# Sift benchmark

## Summary

| Mapping | PRs | Recall | Inline recall | Candidate recall | Posted | Precision | Unmatched/PR (inline) | USD total | USD/PR | Median s | p90 s | Err | Skip | Incomplete |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| haiku-sonnet | 50 | 29% | 29% | 45% | 50 | 92% | 0.08 (0.08) | 1.32 | 0.026 | 24 | 29 | 0 | 0 | 6 |
| opus-sonnet | 50 | 39% | 39% | 60% | 72 | 90% | 0.14 (0.14) | 9.49 | 0.190 | 29 | 35 | 0 | 0 | 7 |
| sonnet-haiku | 50 | 31% | 31% | 59% | 55 | 95% | 0.06 (0.06) | 3.91 | 0.078 | 23 | 29 | 0 | 0 | 8 |
| sonnet-opus | 50 | 40% | 40% | 56% | 74 | 89% | 0.16 (0.16) | 7.13 | 0.143 | 25 | 32 | 0 | 0 | 0 |
| sonnet-sonnet | 50 | 36% | 36% | 56% | 72 | 83% | 0.24 (0.24) | 5.78 | 0.116 | 25 | 32 | 0 | 0 | 6 |

Recall counts a known issue as found when a posted finding (inline or in the summary) describes it. Candidate recall counts issues any finder candidate described, before the verifier. Reviews that failed or were skipped count as finding nothing. "Unmatched" means a posted finding the judge could not tie to a known issue. It is not proof of a false positive, because the known issues may be incomplete. Precision is matched posted findings over posted findings, so two findings on one issue both count as matched.

## By stage

| Mapping | Candidates/PR | Candidate hit rate | Finder USD/PR | Verifier kept (matched) | Verifier rejected (unmatched) | Verifier no answer | Verifier USD/PR |
|---|---|---|---|---|---|---|---|
| haiku-sonnet | 2.5 | 86% | 0.004 | 77% | 47% | 4.8% | 0.022 |
| opus-sonnet | 3.7 | 87% | 0.155 | 74% | 43% | 5.4% | 0.035 |
| sonnet-haiku | 4.2 | 75% | 0.076 | 57% | 71% | 4.3% | 0.002 |
| sonnet-opus | 4.3 | 70% | 0.076 | 81% | 69% | 0.0% | 0.066 |
| sonnet-sonnet | 4.3 | 72% | 0.077 | 71% | 58% | 4.2% | 0.038 |

The finder columns describe what the finder proposed, before any verification. The verifier columns split its verdicts by whether the judge tied the candidate to a known issue; `unsure` counts as rejected, because Sift does not post it.

## Errors, skips and incomplete reviews

- haiku-sonnet on Ghost#3: incomplete, 1 finding(s) could not be verified
- haiku-sonnet on Ghost#9: incomplete, 1 finding(s) could not be verified
- haiku-sonnet on aspnetcore#1: incomplete, 1 finding(s) could not be verified
- haiku-sonnet on aspnetcore#7: incomplete, 1 finding(s) could not be verified
- haiku-sonnet on prefect#7: incomplete, 1 finding(s) could not be verified
- haiku-sonnet on redis#6: incomplete, 1 finding(s) could not be verified
- opus-sonnet on Ghost#2: incomplete, 1 finding(s) could not be verified
- opus-sonnet on Ghost#5: incomplete, 2 finding(s) could not be verified
- opus-sonnet on aspnetcore#2: incomplete, 2 finding(s) could not be verified
- opus-sonnet on aspnetcore#7: incomplete, 1 finding(s) could not be verified
- opus-sonnet on firefox-ios#4: incomplete, 1 finding(s) could not be verified
- opus-sonnet on redis#5: incomplete, 2 finding(s) could not be verified
- opus-sonnet on tauri#11: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on Ghost#9: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on aspnetcore#1: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on aspnetcore#3: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on aspnetcore#7: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on cal.com#13: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on dify#6: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on prefect#1: incomplete, 1 finding(s) could not be verified
- sonnet-haiku on redis#5: incomplete, 2 finding(s) could not be verified
- sonnet-sonnet on aspnetcore#2: incomplete, 2 finding(s) could not be verified
- sonnet-sonnet on aspnetcore#7: incomplete, 2 finding(s) could not be verified
- sonnet-sonnet on cal.com#11: incomplete, 1 finding(s) could not be verified
- sonnet-sonnet on firefox-ios#11: incomplete, 1 finding(s) could not be verified
- sonnet-sonnet on redis#2: incomplete, 1 finding(s) could not be verified
- sonnet-sonnet on tauri#1: incomplete, 2 finding(s) could not be verified

## Per case

### Ghost#11

https://github.com/agentic-review-benchmarks/Ghost/pull/11

- `Ghost#11/1` Race condition: search input cleared synchronously causes visual glitch (apps/shade/src/components/ui/filters.tsx:1049-1053)
- `Ghost#11/2` Missing handleClose call in single-select mode prevents search input cleanup (apps/shade/src/components/ui/filters.tsx:1275-1278)
- `Ghost#11/3` Memory leak: temporary selected values not cleared on filter popover close (apps/shade/src/components/ui/filters.tsx:2098-2101)
- `Ghost#11/4` autoCloseOnSelect fails to close popover in non-inline multiselect mode (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `Ghost#11/1`, `Ghost#11/2`, `Ghost#11/3`, `Ghost#11/4` | `Ghost#11/2` | 0 |
| opus-sonnet | `Ghost#11/2` | `Ghost#11/1`, `Ghost#11/3`, `Ghost#11/4` | none | 0 |
| sonnet-haiku | none | `Ghost#11/1`, `Ghost#11/2`, `Ghost#11/3`, `Ghost#11/4` | `Ghost#11/2`, `Ghost#11/4` | 0 |
| sonnet-opus | `Ghost#11/2` | `Ghost#11/1`, `Ghost#11/3`, `Ghost#11/4` | none | 0 |
| sonnet-sonnet | `Ghost#11/2` | `Ghost#11/1`, `Ghost#11/3`, `Ghost#11/4` | none | 2 |

### Ghost#2

https://github.com/agentic-review-benchmarks/Ghost/pull/2

- `Ghost#2/1` Missing optional chaining causes runtime error when openForm is undefined (apps/comments-ui/src/components/content/forms/form.tsx:311-315)
- `Ghost#2/2` Editor editability incorrectly depends on member expertise instead of name (apps/comments-ui/src/components/content/forms/form.tsx:258-265)
- `Ghost#2/3` Reply threading broken for nested comments due to incorrect in_reply_to_id (apps/comments-ui/src/components/content/forms/reply-form.tsx:24-35)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `Ghost#2/1`, `Ghost#2/2`, `Ghost#2/3` | none | none | 0 |
| opus-sonnet | `Ghost#2/2`, `Ghost#2/3` | `Ghost#2/1` | `Ghost#2/1` | 0 |
| sonnet-haiku | `Ghost#2/3` | `Ghost#2/1`, `Ghost#2/2` | `Ghost#2/1`, `Ghost#2/2` | 0 |
| sonnet-opus | `Ghost#2/1`, `Ghost#2/2`, `Ghost#2/3` | none | none | 0 |
| sonnet-sonnet | `Ghost#2/1`, `Ghost#2/2`, `Ghost#2/3` | none | none | 0 |

### Ghost#3

https://github.com/agentic-review-benchmarks/Ghost/pull/3

- `Ghost#3/1` Date filter includes today's emails instead of excluding them (ghost/core/core/server/services/email-service/DomainWarmingService.ts:101-105)
- `Ghost#3/2` High-volume threshold boundary applies wrong scaling factor at 400k (ghost/core/core/server/services/email-service/DomainWarmingService.ts:124-129)
- `Ghost#3/3` Threshold boundary values skip their designated scaling tier (ghost/core/core/server/services/email-service/DomainWarmingService.ts:131-135)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `Ghost#3/1`, `Ghost#3/2`, `Ghost#3/3` | `Ghost#3/1` | 0 |
| opus-sonnet | `Ghost#3/1`, `Ghost#3/3` | `Ghost#3/2` | `Ghost#3/2` | 0 |
| sonnet-haiku | none | `Ghost#3/1`, `Ghost#3/2`, `Ghost#3/3` | `Ghost#3/1`, `Ghost#3/2`, `Ghost#3/3` | 0 |
| sonnet-opus | `Ghost#3/1`, `Ghost#3/3` | `Ghost#3/2` | `Ghost#3/2` | 0 |
| sonnet-sonnet | `Ghost#3/3` | `Ghost#3/1`, `Ghost#3/2` | `Ghost#3/1`, `Ghost#3/2` | 0 |

### Ghost#5

https://github.com/agentic-review-benchmarks/Ghost/pull/5

- `Ghost#5/1` Potential undefined return value breaks type contract (apps/signup-form/src/utils/helpers.tsx:40-46)
- `Ghost#5/2` Loading state not reset in minimal mode success case (apps/signup-form/src/components/pages/form-page.tsx:27-30)
- `Ghost#5/3` Email trimming creates validation and display inconsistency (apps/signup-form/src/components/pages/form-view.tsx:54-56)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `Ghost#5/1` | `Ghost#5/2`, `Ghost#5/3` | `Ghost#5/2` | 0 |
| opus-sonnet | `Ghost#5/2` | `Ghost#5/1`, `Ghost#5/3` | `Ghost#5/1` | 0 |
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
| opus-sonnet | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| sonnet-haiku | `Ghost#6/1` | `Ghost#6/2` | `Ghost#6/2` | 0 |
| sonnet-opus | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |
| sonnet-sonnet | `Ghost#6/1`, `Ghost#6/2` | none | none | 0 |

### Ghost#8

https://github.com/agentic-review-benchmarks/Ghost/pull/8

- `Ghost#8/1` Inconsistent Chinese translation for 'Name' field across namespaces (ghost/i18n/locales/zh/portal.json:114-117)
- `Ghost#8/2` Missing interpolation variable in newsletter unsubscribe message (ghost/i18n/locales/zh/portal.json:6-9)
- `Ghost#8/3` Translation inconsistency for 'Enter your name' field across UI contexts (ghost/i18n/locales/zh/portal.json:68-72)
- `Ghost#8/4` Deletion of comments.json breaks comments-ui build for Chinese locale (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `Ghost#8/1`, `Ghost#8/2`, `Ghost#8/3`, `Ghost#8/4` | `Ghost#8/4` | 0 |
| opus-sonnet | `Ghost#8/2` | `Ghost#8/1`, `Ghost#8/3`, `Ghost#8/4` | `Ghost#8/4` | 0 |
| sonnet-haiku | `Ghost#8/2` | `Ghost#8/1`, `Ghost#8/3`, `Ghost#8/4` | `Ghost#8/4` | 0 |
| sonnet-opus | `Ghost#8/2` | `Ghost#8/1`, `Ghost#8/3`, `Ghost#8/4` | `Ghost#8/4` | 0 |
| sonnet-sonnet | `Ghost#8/2` | `Ghost#8/1`, `Ghost#8/3`, `Ghost#8/4` | `Ghost#8/4` | 0 |

### Ghost#9

https://github.com/agentic-review-benchmarks/Ghost/pull/9

- `Ghost#9/1` Incorrect rounding in day calculation causes off-by-one error in warmup schedule (ghost/core/core/server/services/email-service/DomainWarmingService.ts:75-75)
- `Ghost#9/2` Off-by-one error in warmup completion check extends warmup period (ghost/core/core/server/services/email-service/DomainWarmingService.ts:85-86)
- `Ghost#9/3` Using Math.floor instead of Math.round produces consistently lower warmup limits (ghost/core/core/server/services/email-service/DomainWarmingService.ts:89-95)
- `Ghost#9/4` Test-to-implementation mismatch: integration test helper uses Math.round while implementation uses Math.floor (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `Ghost#9/1`, `Ghost#9/2`, `Ghost#9/3`, `Ghost#9/4` | `Ghost#9/1`, `Ghost#9/2` | 0 |
| opus-sonnet | `Ghost#9/1`, `Ghost#9/2` | `Ghost#9/3`, `Ghost#9/4` | `Ghost#9/3` | 0 |
| sonnet-haiku | `Ghost#9/1` | `Ghost#9/2`, `Ghost#9/3`, `Ghost#9/4` | `Ghost#9/2` | 0 |
| sonnet-opus | `Ghost#9/1`, `Ghost#9/2` | `Ghost#9/3`, `Ghost#9/4` | none | 0 |
| sonnet-sonnet | `Ghost#9/1`, `Ghost#9/2` | `Ghost#9/3`, `Ghost#9/4` | none | 0 |

### aspnetcore#1

https://github.com/agentic-review-benchmarks/aspnetcore/pull/1

- `aspnetcore#1/1` Stale element reference captured before navigation in test initialization (src/Components/test/E2ETest/ServerRenderingTests/RedirectionTest.cs:28-35)
- `aspnetcore#1/2` Browser navigation uses Forward() instead of Back() breaking test flow (src/Components/test/E2ETest/ServerRenderingTests/RedirectionTest.cs:112-115)
- `aspnetcore#1/3` Navigation exception test disables the exception mechanism it's meant to test (src/Components/test/E2ETest/ServerRenderingTests/RedirectionTest.cs:287-297)
- `aspnetcore#1/4` Test methods missing required Arrange-Act-Assert pattern comments (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#1/1` | `aspnetcore#1/2`, `aspnetcore#1/3`, `aspnetcore#1/4` | `aspnetcore#1/2` | 0 |
| opus-sonnet | `aspnetcore#1/1` | `aspnetcore#1/2`, `aspnetcore#1/3`, `aspnetcore#1/4` | `aspnetcore#1/2`, `aspnetcore#1/3` | 1 |
| sonnet-haiku | `aspnetcore#1/1`, `aspnetcore#1/2` | `aspnetcore#1/3`, `aspnetcore#1/4` | `aspnetcore#1/3` | 0 |
| sonnet-opus | none | `aspnetcore#1/1`, `aspnetcore#1/2`, `aspnetcore#1/3`, `aspnetcore#1/4` | `aspnetcore#1/1`, `aspnetcore#1/2`, `aspnetcore#1/3` | 0 |
| sonnet-sonnet | none | `aspnetcore#1/1`, `aspnetcore#1/2`, `aspnetcore#1/3`, `aspnetcore#1/4` | `aspnetcore#1/1`, `aspnetcore#1/2`, `aspnetcore#1/3` | 0 |

### aspnetcore#10

https://github.com/agentic-review-benchmarks/aspnetcore/pull/10

- `aspnetcore#10/1` BackgroundQueueSize incorrectly rejects zero value despite 'non-negative' contract (src/Logging.AzureAppServices/src/BatchingLoggerOptions.cs:42-53)
- `aspnetcore#10/2` RetainedFileCountLimit allows zero value violating positive-only constraint (src/Logging.AzureAppServices/src/AzureFileLoggerOptions.cs:48-59)
- `aspnetcore#10/3` Premature null assignment in TryGetValidatableTypeInfo violates out parameter semantics (src/Validation/src/ValidationOptions.cs:44-56)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#10/1`, `aspnetcore#10/2` | `aspnetcore#10/3` | none | 0 |
| opus-sonnet | `aspnetcore#10/1`, `aspnetcore#10/2` | `aspnetcore#10/3` | `aspnetcore#10/3` | 0 |
| sonnet-haiku | `aspnetcore#10/2` | `aspnetcore#10/1`, `aspnetcore#10/3` | `aspnetcore#10/1` | 0 |
| sonnet-opus | `aspnetcore#10/1`, `aspnetcore#10/2` | `aspnetcore#10/3` | none | 0 |
| sonnet-sonnet | `aspnetcore#10/1`, `aspnetcore#10/2` | `aspnetcore#10/3` | none | 0 |

### aspnetcore#2

https://github.com/agentic-review-benchmarks/aspnetcore/pull/2

- `aspnetcore#2/1` Incorrect boolean operator in regex validation (src/Components/test/E2ETest/ServerExecutionTests/WebSocketCompressionTests.cs:107-110)
- `aspnetcore#2/2` Disposal order causing potential race condition (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:210-214)
- `aspnetcore#2/3` Race condition from premature TaskCompletionSource recreation (src/SignalR/server/StackExchangeRedis/test/RedisEndToEnd.cs:406-417)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#2/1` | `aspnetcore#2/2`, `aspnetcore#2/3` | none | 0 |
| opus-sonnet | `aspnetcore#2/1` | `aspnetcore#2/2`, `aspnetcore#2/3` | `aspnetcore#2/3` | 0 |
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
| opus-sonnet | `aspnetcore#3/2` | `aspnetcore#3/1`, `aspnetcore#3/3` | `aspnetcore#3/3` | 1 |
| sonnet-haiku | `aspnetcore#3/2` | `aspnetcore#3/1`, `aspnetcore#3/3` | none | 0 |
| sonnet-opus | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 1 |
| sonnet-sonnet | `aspnetcore#3/2`, `aspnetcore#3/3` | `aspnetcore#3/1` | none | 0 |

### aspnetcore#5

https://github.com/agentic-review-benchmarks/aspnetcore/pull/5

- `aspnetcore#5/1` Incorrect type conversion in generic component parameter assertion (src/Components/Server/test/Circuits/ServerComponentDeserializerTest.cs:121-124)
- `aspnetcore#5/2` Incorrect sequence validation for multiple generic components (src/Components/Server/test/Circuits/ServerComponentDeserializerTest.cs:142-144)
- `aspnetcore#5/3` Generic type parameter mismatch in component marker validation (src/Components/Endpoints/test/EndpointHtmlRendererTest.cs:833-838)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `aspnetcore#5/1`, `aspnetcore#5/2`, `aspnetcore#5/3` | `aspnetcore#5/3` | 0 |
| opus-sonnet | none | `aspnetcore#5/1`, `aspnetcore#5/2`, `aspnetcore#5/3` | `aspnetcore#5/2`, `aspnetcore#5/3` | 0 |
| sonnet-haiku | none | `aspnetcore#5/1`, `aspnetcore#5/2`, `aspnetcore#5/3` | `aspnetcore#5/3` | 0 |
| sonnet-opus | none | `aspnetcore#5/1`, `aspnetcore#5/2`, `aspnetcore#5/3` | `aspnetcore#5/3` | 0 |
| sonnet-sonnet | none | `aspnetcore#5/1`, `aspnetcore#5/2`, `aspnetcore#5/3` | `aspnetcore#5/3` | 0 |

### aspnetcore#7

https://github.com/agentic-review-benchmarks/aspnetcore/pull/7

- `aspnetcore#7/1` Inverted renderer type check prevents circuit restart (src/Components/Web.JS/src/Rendering/JSRootComponents.ts:126-130)
- `aspnetcore#7/2` Missing parameter update causes stale data on circuit restart (src/Components/Web.JS/src/Rendering/JSRootComponents.ts:132-137)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `aspnetcore#7/1` | `aspnetcore#7/2` | `aspnetcore#7/2` | 0 |
| opus-sonnet | `aspnetcore#7/1` | `aspnetcore#7/2` | `aspnetcore#7/2` | 0 |
| sonnet-haiku | `aspnetcore#7/1` | `aspnetcore#7/2` | `aspnetcore#7/2` | 0 |
| sonnet-opus | `aspnetcore#7/1` | `aspnetcore#7/2` | `aspnetcore#7/2` | 0 |
| sonnet-sonnet | `aspnetcore#7/1` | `aspnetcore#7/2` | `aspnetcore#7/2` | 0 |

### cal.com#11

https://github.com/agentic-review-benchmarks/cal.com/pull/11

- `cal.com#11/1` Incorrect requestReschedule flag for seat cancellation webhooks (packages/features/bookings/lib/handleSeats/cancel/cancelAttendeeSeat.ts:162-168)
- `cal.com#11/2` Missing id field in Person object for reschedule webhooks (packages/trpc/server/routers/viewer/bookings/requestReschedule.handler.ts:130-141)
- `cal.com#11/3` Incorrect default value for requestReschedule in webhook payload builder (packages/features/webhooks/lib/factory/versioned/v2021-10-20/BookingPayloadBuilder.ts:37-50)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `cal.com#11/1`, `cal.com#11/3` | `cal.com#11/2` | none | 0 |
| opus-sonnet | `cal.com#11/1`, `cal.com#11/3` | `cal.com#11/2` | none | 1 |
| sonnet-haiku | `cal.com#11/1` | `cal.com#11/2`, `cal.com#11/3` | `cal.com#11/3` | 0 |
| sonnet-opus | `cal.com#11/1`, `cal.com#11/3` | `cal.com#11/2` | none | 1 |
| sonnet-sonnet | `cal.com#11/1`, `cal.com#11/3` | `cal.com#11/2` | none | 1 |

### cal.com#12

https://github.com/agentic-review-benchmarks/cal.com/pull/12

- `cal.com#12/1` Double-wrapping data structure causes matching members to be ignored (apps/web/modules/event-types/hooks/useTeamMembersWithSegment.tsx:25-30)
- `cal.com#12/2` Search filter ignored causing all members to be displayed (apps/web/modules/event-types/components/EditWeightsForAllTeamMembers.tsx:303-310)
- `cal.com#12/3` Unused isPending variable causes no loading state during data fetch (apps/web/modules/event-types/components/EditWeightsForAllTeamMembers.tsx:128-134)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `cal.com#12/1`, `cal.com#12/2`, `cal.com#12/3` | none | 0 |
| opus-sonnet | `cal.com#12/2` | `cal.com#12/1`, `cal.com#12/3` | none | 0 |
| sonnet-haiku | none | `cal.com#12/1`, `cal.com#12/2`, `cal.com#12/3` | `cal.com#12/2` | 0 |
| sonnet-opus | none | `cal.com#12/1`, `cal.com#12/2`, `cal.com#12/3` | `cal.com#12/2` | 0 |
| sonnet-sonnet | none | `cal.com#12/1`, `cal.com#12/2`, `cal.com#12/3` | `cal.com#12/2` | 0 |

### cal.com#13

https://github.com/agentic-review-benchmarks/cal.com/pull/13

- `cal.com#13/1` Container created on every function call breaks singleton pattern (packages/features/di/containers/FeaturesRepository.ts:4-8)
- `cal.com#13/2` Incorrect token in moduleLoader breaks DI resolution (packages/features/di/modules/FeaturesRepository.ts:19-22)
- `cal.com#13/3` FeatureOptInService creates isolated containers breaking dependency sharing (packages/features/di/containers/FeatureOptInService.ts:6-10)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `cal.com#13/2` | `cal.com#13/1`, `cal.com#13/3` | none | 0 |
| opus-sonnet | `cal.com#13/2` | `cal.com#13/1`, `cal.com#13/3` | none | 0 |
| sonnet-haiku | none | `cal.com#13/1`, `cal.com#13/2`, `cal.com#13/3` | `cal.com#13/2` | 0 |
| sonnet-opus | `cal.com#13/2` | `cal.com#13/1`, `cal.com#13/3` | none | 0 |
| sonnet-sonnet | `cal.com#13/2` | `cal.com#13/1`, `cal.com#13/3` | none | 0 |

### cal.com#15

https://github.com/agentic-review-benchmarks/cal.com/pull/15

- `cal.com#15/1` Type mismatch in Slot.userIds changes number[] to string[] (packages/platform/atoms/booker/types.ts:17-23)
- `cal.com#15/2` Type inconsistency in SlotInfo.fromUser.id changes number to string (packages/platform/atoms/booker/types.ts:115-128)
- `cal.com#15/3` Type mismatch in availability.days changes number[] to string[] (packages/platform/atoms/hooks/schedules/types.ts:16-30)
- `cal.com#15/4` Zod schema validation replaced with unsafe manual validation (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3`, `cal.com#15/4` | `cal.com#15/1` | 0 |
| opus-sonnet | `cal.com#15/1`, `cal.com#15/4` | `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/2` | 0 |
| sonnet-haiku | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |
| sonnet-opus | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |
| sonnet-sonnet | `cal.com#15/4` | `cal.com#15/1`, `cal.com#15/2`, `cal.com#15/3` | `cal.com#15/1` | 0 |

### cal.com#16

https://github.com/agentic-review-benchmarks/cal.com/pull/16

- `cal.com#16/1` Incorrect permission level on recordings endpoint (apps/api/v2/src/ee/bookings/2024-08-13/controllers/bookings.controller.ts:214-217)
- `cal.com#16/2` Missing await on async service call returns Promise instead of data (apps/api/v2/src/ee/bookings/2024-08-13/controllers/bookings.controller.ts:226-232)
- `cal.com#16/3` Incorrect guard execution order breaks authorization (apps/api/v2/src/ee/bookings/2024-08-13/controllers/bookings.controller.ts:235-238)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `cal.com#16/2`, `cal.com#16/3` | `cal.com#16/1` | none | 0 |
| opus-sonnet | `cal.com#16/1`, `cal.com#16/2`, `cal.com#16/3` | none | none | 0 |
| sonnet-haiku | `cal.com#16/1`, `cal.com#16/2` | `cal.com#16/3` | `cal.com#16/3` | 0 |
| sonnet-opus | `cal.com#16/1`, `cal.com#16/2`, `cal.com#16/3` | none | none | 1 |
| sonnet-sonnet | `cal.com#16/1`, `cal.com#16/2`, `cal.com#16/3` | none | none | 0 |

### cal.com#7

https://github.com/agentic-review-benchmarks/cal.com/pull/7

- `cal.com#7/1` Generic calendar suffix filtering includes disabled providers (packages/features/calendar-subscription/adapters/AdaptersFactory.ts:67-70)
- `cal.com#7/2` Empty suffix array incorrectly bypasses generic calendar filtering (packages/features/selectedCalendar/repositories/SelectedCalendarRepository.ts:41-47)
- `cal.com#7/3` Incomplete class rename breaks all imports and causes runtime failures (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |
| opus-sonnet | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |
| sonnet-haiku | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/1`, `cal.com#7/3` | 0 |
| sonnet-opus | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |
| sonnet-sonnet | none | `cal.com#7/1`, `cal.com#7/2`, `cal.com#7/3` | `cal.com#7/3` | 0 |

### cal.com#9

https://github.com/agentic-review-benchmarks/cal.com/pull/9

- `cal.com#9/1` Missing router import causes undefined variable error in BookerWebWrapper (apps/web/modules/bookings/components/BookerWebWrapper.tsx:4-4)
- `cal.com#9/2` Incorrect priority sorting in sortHosts breaks round-robin host assignment (packages/lib/bookings/hostGroupUtils.ts:51-53)
- `cal.com#9/3` Missing module resolution in dynamic import causes team assignment tab to fail (apps/web/modules/event-types/components/EventTypeWebWrapper.tsx:61-61)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `cal.com#9/2` | `cal.com#9/1`, `cal.com#9/3` | none | 0 |
| opus-sonnet | `cal.com#9/2` | `cal.com#9/1`, `cal.com#9/3` | `cal.com#9/1` | 0 |
| sonnet-haiku | `cal.com#9/2` | `cal.com#9/1`, `cal.com#9/3` | `cal.com#9/3` | 0 |
| sonnet-opus | `cal.com#9/2` | `cal.com#9/1`, `cal.com#9/3` | none | 0 |
| sonnet-sonnet | `cal.com#9/2` | `cal.com#9/1`, `cal.com#9/3` | none | 0 |

### dify#11

https://github.com/agentic-review-benchmarks/dify/pull/11

- `dify#11/1` Swapped answer price unit values causing incorrect billing calculations (api/core/agent/base_agent_runner.py:324-326)
- `dify#11/2` Type mismatch in total_price initialization breaks Decimal arithmetic (api/core/agent/base_agent_runner.py:327-328)
- `dify#11/3` Tool responses replaced with tool inputs in agent history organization (api/core/agent/base_agent_runner.py:499-505)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `dify#11/1`, `dify#11/3` | `dify#11/2` | none | 0 |
| opus-sonnet | `dify#11/1`, `dify#11/3` | `dify#11/2` | none | 0 |
| sonnet-haiku | `dify#11/1`, `dify#11/3` | `dify#11/2` | none | 0 |
| sonnet-opus | `dify#11/1`, `dify#11/3` | `dify#11/2` | none | 0 |
| sonnet-sonnet | `dify#11/1`, `dify#11/3` | `dify#11/2` | none | 0 |

### dify#2

https://github.com/agentic-review-benchmarks/dify/pull/2

- `dify#2/1` JSON schema not normalized before storage (web/app/components/app/configuration/config-var/config-modal/index.tsx:136-139)
- `dify#2/2` JSON schema cleared for all variable types, not just jsonObject (web/app/components/app/configuration/config-var/config-modal/index.tsx:253-257)
- `dify#2/3` JSON schema validation uses non-normalized value (web/app/components/app/configuration/config-var/config-modal/index.tsx:311-317)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `dify#2/1`, `dify#2/2`, `dify#2/3` | none | 1 |
| opus-sonnet | none | `dify#2/1`, `dify#2/2`, `dify#2/3` | none | 1 |
| sonnet-haiku | none | `dify#2/1`, `dify#2/2`, `dify#2/3` | `dify#2/1` | 1 |
| sonnet-opus | none | `dify#2/1`, `dify#2/2`, `dify#2/3` | `dify#2/1` | 1 |
| sonnet-sonnet | none | `dify#2/1`, `dify#2/2`, `dify#2/3` | none | 1 |

### dify#5

https://github.com/agentic-review-benchmarks/dify/pull/5

- `dify#5/1` Missing null check for max_length causes runtime error in batch validation (web/app/components/share/text-generation/index.tsx:257-268)
- `dify#5/2` Inconsistent maxLength handling for paragraph inputs in chat interface (web/app/components/app/configuration/debug/chat-user-input.tsx:93-100)
- `dify#5/3` Number input type changed to text breaks numeric validation (web/app/components/app/configuration/prompt-value-panel/index.tsx:165-174)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `dify#5/1`, `dify#5/2`, `dify#5/3` | `dify#5/3` | 0 |
| opus-sonnet | `dify#5/3` | `dify#5/1`, `dify#5/2` | `dify#5/1` | 0 |
| sonnet-haiku | `dify#5/3` | `dify#5/1`, `dify#5/2` | `dify#5/1` | 0 |
| sonnet-opus | `dify#5/3` | `dify#5/1`, `dify#5/2` | `dify#5/1` | 0 |
| sonnet-sonnet | `dify#5/3` | `dify#5/1`, `dify#5/2` | `dify#5/1` | 0 |

### dify#6

https://github.com/agentic-review-benchmarks/dify/pull/6

- `dify#6/1` Incorrect EHLO hostname parameter in opportunistic TLS mode (api/libs/smtp.py:33-36)
- `dify#6/2` Empty string fallback breaks SMTP local_hostname default behavior (api/libs/smtp.py:25-25)
- `dify#6/3` Redundant empty string to None conversion defeats purpose of hostname override (api/libs/smtp.py:28-30)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | none | 0 |
| opus-sonnet | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | none | 0 |
| sonnet-haiku | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |
| sonnet-opus | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |
| sonnet-sonnet | none | `dify#6/1`, `dify#6/2`, `dify#6/3` | `dify#6/1` | 0 |

### dify#8

https://github.com/agentic-review-benchmarks/dify/pull/8

- `dify#8/1` Devtools rendered before application children causes layout issues (web/context/query-client.tsx:19-23)
- `dify#8/2` Missing error logging in TanStack devtools lazy import (web/app/components/devtools/tanstack/loader.tsx:6-12)
- `dify#8/3` console.error violates Frontend Code Must Not Use console Statements rule (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `dify#8/1`, `dify#8/2`, `dify#8/3` | none | 0 |
| opus-sonnet | none | `dify#8/1`, `dify#8/2`, `dify#8/3` | none | 0 |
| sonnet-haiku | none | `dify#8/1`, `dify#8/2`, `dify#8/3` | none | 0 |
| sonnet-opus | none | `dify#8/1`, `dify#8/2`, `dify#8/3` | none | 0 |
| sonnet-sonnet | none | `dify#8/1`, `dify#8/2`, `dify#8/3` | none | 0 |

### dify#9

https://github.com/agentic-review-benchmarks/dify/pull/9

- `dify#9/1` Query parameter naming collision between plugin page and marketplace (web/app/components/plugins/marketplace/atoms.ts:22-24)
- `dify#9/2` Inverted logic for search mode activation based on category collections (web/app/components/plugins/marketplace/atoms.ts:35-45)
- `dify#9/3` Reverted query parameter change breaks plugin page tab navigation (web/app/components/plugins/plugin-page/context.tsx:71-73)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| opus-sonnet | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-haiku | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-opus | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 0 |
| sonnet-sonnet | `dify#9/2` | `dify#9/1`, `dify#9/3` | `dify#9/1` | 1 |

### firefox-ios#1

https://github.com/agentic-review-benchmarks/firefox-ios/pull/1

- `firefox-ios#1/1` Incorrect localized string reference in SettingsTextFormatter (focus-ios/Blockzilla/UIComponents/UIConstants.swift:423-425)
- `firefox-ios#1/2` Inconsistent format specifier documentation in RolloutsSettingMessage comment (firefox-ios/Shared/Strings.swift:6257-6261)
- `firefox-ios#1/3` Linter exclusion points to wrong message key version (.github/l10n/linter_config_ios.json:6-10)
- `firefox-ios#1/4` SettingsTextFormatter class missing final keyword (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `firefox-ios#1/1`, `firefox-ios#1/2`, `firefox-ios#1/3`, `firefox-ios#1/4` | none | 0 |
| opus-sonnet | none | `firefox-ios#1/1`, `firefox-ios#1/2`, `firefox-ios#1/3`, `firefox-ios#1/4` | `firefox-ios#1/2` | 0 |
| sonnet-haiku | none | `firefox-ios#1/1`, `firefox-ios#1/2`, `firefox-ios#1/3`, `firefox-ios#1/4` | `firefox-ios#1/1`, `firefox-ios#1/2` | 0 |
| sonnet-opus | none | `firefox-ios#1/1`, `firefox-ios#1/2`, `firefox-ios#1/3`, `firefox-ios#1/4` | none | 0 |
| sonnet-sonnet | none | `firefox-ios#1/1`, `firefox-ios#1/2`, `firefox-ios#1/3`, `firefox-ios#1/4` | `firefox-ios#1/1` | 0 |

### firefox-ios#10

https://github.com/agentic-review-benchmarks/firefox-ios/pull/10

- `firefox-ios#10/1` Test completes without waiting for async image download (BrowserKit/Tests/SiteImageViewTests/SVGImageProcessorTests.swift:12-37)
- `firefox-ios#10/2` Closure wrapper loses @Sendable annotation causing concurrency safety violation (firefox-ios/Client/Frontend/Home/Homepage/SectionHeader/LabelButtonHeaderView.swift:95-115)
- `firefox-ios#10/3` Async test assertion never verified due to missing expectation (BrowserKit/Tests/WebEngineTests/WKUIHandlerTests.swift:35-43)
- `firefox-ios#10/4` Unsafe concurrency annotation on non-thread-safe static property (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `firefox-ios#10/1`, `firefox-ios#10/2`, `firefox-ios#10/3`, `firefox-ios#10/4` | `firefox-ios#10/1` | 0 |
| opus-sonnet | none | `firefox-ios#10/1`, `firefox-ios#10/2`, `firefox-ios#10/3`, `firefox-ios#10/4` | `firefox-ios#10/1`, `firefox-ios#10/3` | 0 |
| sonnet-haiku | none | `firefox-ios#10/1`, `firefox-ios#10/2`, `firefox-ios#10/3`, `firefox-ios#10/4` | `firefox-ios#10/1`, `firefox-ios#10/3` | 0 |
| sonnet-opus | none | `firefox-ios#10/1`, `firefox-ios#10/2`, `firefox-ios#10/3`, `firefox-ios#10/4` | `firefox-ios#10/1`, `firefox-ios#10/3` | 0 |
| sonnet-sonnet | none | `firefox-ios#10/1`, `firefox-ios#10/2`, `firefox-ios#10/3`, `firefox-ios#10/4` | `firefox-ios#10/1`, `firefox-ios#10/3` | 0 |

### firefox-ios#11

https://github.com/agentic-review-benchmarks/firefox-ios/pull/11

- `firefox-ios#11/1` Incorrect stack view reference in divider width calculation (BrowserKit/Sources/ToolbarKit/AddressToolbar/BrowserAddressToolbar.swift:418-420)
- `firefox-ios#11/2` Duplicate browserActionStack reference causing missing trailing page action animations (BrowserKit/Sources/ToolbarKit/AddressToolbar/BrowserAddressToolbar.swift:329-332)
- `firefox-ios#11/3` Incorrect skeleton bar constraint references causing toolbar layout failure (firefox-ios/Client/Frontend/Browser/Toolbars/AddressToolbarContainer.swift:448-449)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `firefox-ios#11/2`, `firefox-ios#11/3` | `firefox-ios#11/1` | `firefox-ios#11/1` | 0 |
| opus-sonnet | `firefox-ios#11/2`, `firefox-ios#11/3` | `firefox-ios#11/1` | `firefox-ios#11/1` | 0 |
| sonnet-haiku | `firefox-ios#11/2`, `firefox-ios#11/3` | `firefox-ios#11/1` | `firefox-ios#11/1` | 0 |
| sonnet-opus | `firefox-ios#11/2`, `firefox-ios#11/3` | `firefox-ios#11/1` | `firefox-ios#11/1` | 0 |
| sonnet-sonnet | `firefox-ios#11/3` | `firefox-ios#11/1`, `firefox-ios#11/2` | `firefox-ios#11/1`, `firefox-ios#11/2` | 0 |

### firefox-ios#13

https://github.com/agentic-review-benchmarks/firefox-ios/pull/13

- `firefox-ios#13/1` Incorrect logical operator in tearDown causing theme reset to be skipped for all iPad tests (firefox-ios/firefox-ios-tests/Tests/XCUITests/OnboardingTests.swift:27-35)
- `firefox-ios#13/2` Insufficient timeout for paste permission dialog causing test flakiness (firefox-ios/firefox-ios-tests/Tests/XCUITests/BaseTestCase.swift:468-473)
- `firefox-ios#13/3` Long-press duration too short to trigger context menu in bookmark sharing test (firefox-ios/firefox-ios-tests/Tests/XCUITests/ShareLongPressTests.swift:243-249)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |
| opus-sonnet | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 1 |
| sonnet-haiku | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |
| sonnet-opus | none | `firefox-ios#13/1`, `firefox-ios#13/2`, `firefox-ios#13/3` | `firefox-ios#13/1` | 1 |
| sonnet-sonnet | `firefox-ios#13/1` | `firefox-ios#13/2`, `firefox-ios#13/3` | none | 0 |

### firefox-ios#3

https://github.com/agentic-review-benchmarks/firefox-ios/pull/3

- `firefox-ios#3/1` Incorrect async Task wrapper breaks MainActor isolation in onboarding action handler (firefox-ios/Client/Coordinators/Launch/LaunchCoordinator.swift:271-280)
- `firefox-ios#3/2` Missing concurrency annotations on JavaScript alert callback violates Swift 6 requirements (firefox-ios/Client/Frontend/Browser/BrowserViewController/Extensions/BrowserViewController+WebViewDelegates.swift:200-204)
- `firefox-ios#3/3` Missing @Sendable annotation on completionHandler breaks WKUIDelegate contract (firefox-ios/Client/Frontend/Browser/BrowserViewController/WebEngineIntegration/BrowserWebUIDelegate.swift:38-50)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `firefox-ios#3/1`, `firefox-ios#3/2`, `firefox-ios#3/3` | `firefox-ios#3/3` | 0 |
| opus-sonnet | `firefox-ios#3/3` | `firefox-ios#3/1`, `firefox-ios#3/2` | `firefox-ios#3/1` | 0 |
| sonnet-haiku | none | `firefox-ios#3/1`, `firefox-ios#3/2`, `firefox-ios#3/3` | none | 0 |
| sonnet-opus | `firefox-ios#3/3` | `firefox-ios#3/1`, `firefox-ios#3/2` | none | 0 |
| sonnet-sonnet | none | `firefox-ios#3/1`, `firefox-ios#3/2`, `firefox-ios#3/3` | `firefox-ios#3/3` | 0 |

### firefox-ios#4

https://github.com/agentic-review-benchmarks/firefox-ios/pull/4

- `firefox-ios#4/1` Missing clipboard verification after copy operation (firefox-ios/firefox-ios-tests/Tests/XCUITests/ClipBoardTests.swift:66-71)
- `firefox-ios#4/2` Incorrect UI element verification for light theme selection (firefox-ios/firefox-ios-tests/Tests/XCUITests/DisplaySettingsTests.swift:51-54)
- `firefox-ios#4/3` Navigation timing issue in settings toggle verification (firefox-ios/firefox-ios-tests/Tests/XCUITests/HomePageSettingsUITest.swift:155-156)
- `firefox-ios#4/4` Public methods lack required documentation comments (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/2` | 0 |
| opus-sonnet | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |
| sonnet-haiku | `firefox-ios#4/2` | `firefox-ios#4/1`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/3` | 0 |
| sonnet-opus | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |
| sonnet-sonnet | none | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3`, `firefox-ios#4/4` | `firefox-ios#4/1`, `firefox-ios#4/2`, `firefox-ios#4/3` | 0 |

### prefect#1

https://github.com/agentic-review-benchmarks/prefect/pull/1

- `prefect#1/1` Incorrect deployment filtering breaks full-name matching (src/prefect/_sdk/fetcher.py:396-397)
- `prefect#1/2` Missing type validation for work pool job variables schema (src/prefect/_sdk/fetcher.py:180-182)
- `prefect#1/3` Removed strict zip validation enables silent data corruption (src/prefect/_sdk/fetcher.py:220-220)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `prefect#1/1`, `prefect#1/2`, `prefect#1/3` | `prefect#1/1`, `prefect#1/2` | 0 |
| opus-sonnet | `prefect#1/1` | `prefect#1/2`, `prefect#1/3` | `prefect#1/2` | 0 |
| sonnet-haiku | none | `prefect#1/1`, `prefect#1/2`, `prefect#1/3` | `prefect#1/1`, `prefect#1/2`, `prefect#1/3` | 0 |
| sonnet-opus | `prefect#1/1` | `prefect#1/2`, `prefect#1/3` | none | 0 |
| sonnet-sonnet | `prefect#1/1` | `prefect#1/2`, `prefect#1/3` | `prefect#1/2`, `prefect#1/3` | 0 |

### prefect#12

https://github.com/agentic-review-benchmarks/prefect/pull/12

- `prefect#12/1` Incorrect falsy value handling for run_count displays wrong value for zero (ui-v2/src/components/task-runs/task-run-details/task-run-details.tsx:86-89)
- `prefect#12/2` Missing type coercion for retries value causes potential type inconsistency (ui-v2/src/components/task-runs/task-run-details/task-run-details.tsx:160-165)
- `prefect#12/3` Incorrect truthy check for retry_jitter_factor hides valid zero values (ui-v2/src/components/task-runs/task-run-details/task-run-details.tsx:176-183)
- `prefect#12/4` Missing test file for new use-state-favicon hook violates repository testing rules (location not recorded)
- `prefect#12/5` Flow run link displays empty or undefined text when flow_run_name is missing (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#12/3` | `prefect#12/1`, `prefect#12/2`, `prefect#12/4`, `prefect#12/5` | none | 0 |
| opus-sonnet | `prefect#12/3`, `prefect#12/5` | `prefect#12/1`, `prefect#12/2`, `prefect#12/4` | none | 1 |
| sonnet-haiku | `prefect#12/5` | `prefect#12/1`, `prefect#12/2`, `prefect#12/3`, `prefect#12/4` | none | 0 |
| sonnet-opus | `prefect#12/3` | `prefect#12/1`, `prefect#12/2`, `prefect#12/4`, `prefect#12/5` | none | 0 |
| sonnet-sonnet | `prefect#12/5` | `prefect#12/1`, `prefect#12/2`, `prefect#12/3`, `prefect#12/4` | none | 1 |

### prefect#5

https://github.com/agentic-review-benchmarks/prefect/pull/5

- `prefect#5/1` Incorrect string matching for path prefix detection causes false positives (src/integrations/prefect-gcp/prefect_gcp/cloud_storage.py:734-735)
- `prefect#5/2` Incorrect parameter name prevents timeout configuration in test harness (src/integrations/prefect-gcp/tests/conftest.py:19-19)
- `prefect#5/3` Test constructs invalid path with double slashes (src/integrations/prefect-gcp/tests/test_cloud_storage.py:158-158)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 2 |
| opus-sonnet | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 1 |
| sonnet-haiku | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 1 |
| sonnet-opus | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | none | 1 |
| sonnet-sonnet | `prefect#5/1` | `prefect#5/2`, `prefect#5/3` | `prefect#5/3` | 2 |

### prefect#7

https://github.com/agentic-review-benchmarks/prefect/pull/7

- `prefect#7/1` Advisory lock uses non-deterministic hash breaking concurrency control (src/prefect/server/events/models/composite_trigger_child_firing.py:38-45)
- `prefect#7/2` Race detection compares lengths instead of ID sets allowing double-firing (src/prefect/server/events/triggers.py:390-396)
- `prefect#7/3` clear_child_firings returns wrong ID field breaking race detection (src/prefect/server/events/models/composite_trigger_child_firing.py:147-157)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#7/1`, `prefect#7/3` | `prefect#7/2` | none | 0 |
| opus-sonnet | `prefect#7/1`, `prefect#7/3` | `prefect#7/2` | none | 0 |
| sonnet-haiku | `prefect#7/1`, `prefect#7/3` | `prefect#7/2` | none | 0 |
| sonnet-opus | `prefect#7/1`, `prefect#7/3` | `prefect#7/2` | none | 0 |
| sonnet-sonnet | `prefect#7/1`, `prefect#7/3` | `prefect#7/2` | none | 0 |

### prefect#8

https://github.com/agentic-review-benchmarks/prefect/pull/8

- `prefect#8/1` Wrong static subpath used for V2 UI (src/prefect/server/api/server.py:462-469)
- `prefect#8/2` Path mismatch for V2 UI static files (src/prefect/__init__.py:67-72)
- `prefect#8/3` Experimental V2 UI enabled by default (src/prefect/settings/models/server/ui.py:22-25)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `prefect#8/3` | `prefect#8/1`, `prefect#8/2` | none | 0 |
| opus-sonnet | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | `prefect#8/2` | 0 |
| sonnet-haiku | `prefect#8/1` | `prefect#8/2`, `prefect#8/3` | `prefect#8/2`, `prefect#8/3` | 0 |
| sonnet-opus | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | none | 0 |
| sonnet-sonnet | `prefect#8/1`, `prefect#8/3` | `prefect#8/2` | none | 0 |

### prefect#9

https://github.com/agentic-review-benchmarks/prefect/pull/9

- `prefect#9/1` QueryClient instance mismatch between router context and provider (ui-v2/src/components/flows/flow-icon-text/flow-icon-text.stories.tsx:29-46)
- `prefect#9/2` Missing Suspense fallback causes blank UI during loading (ui-v2/src/components/flows/flow-icon-text/flow-icon-text.tsx:12-17)
- `prefect#9/3` Unused import violates Rule #12 noUnusedImports configuration (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `prefect#9/1`, `prefect#9/2`, `prefect#9/3` | `prefect#9/3` | 0 |
| opus-sonnet | `prefect#9/2` | `prefect#9/1`, `prefect#9/3` | none | 0 |
| sonnet-haiku | `prefect#9/2` | `prefect#9/1`, `prefect#9/3` | none | 0 |
| sonnet-opus | `prefect#9/2` | `prefect#9/1`, `prefect#9/3` | none | 0 |
| sonnet-sonnet | `prefect#9/2` | `prefect#9/1`, `prefect#9/3` | none | 0 |

### redis#2

https://github.com/agentic-review-benchmarks/redis/pull/2

- `redis#2/1` Incorrect comparison logic causes false negatives when comparing slot ranges (src/cluster.c:1876-1880)
- `redis#2/2` Memory leak due to missing error message reply to client (src/cluster.c:2014-2019)
- `redis#2/3` Incorrect accumulation of trim job key count across multiple jobs (src/cluster_asm.c:3306-3307)
- `redis#2/4` slotRangeArrayIsEqual mutates input arrays causing data corruption (location not recorded)
- `redis#2/5` Helper function asmCountKeysInSlots violates static function encapsulation rule (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#2/1`, `redis#2/2` | `redis#2/3`, `redis#2/4`, `redis#2/5` | none | 0 |
| opus-sonnet | `redis#2/1`, `redis#2/2` | `redis#2/3`, `redis#2/4`, `redis#2/5` | none | 0 |
| sonnet-haiku | `redis#2/1`, `redis#2/2` | `redis#2/3`, `redis#2/4`, `redis#2/5` | none | 0 |
| sonnet-opus | `redis#2/1`, `redis#2/2` | `redis#2/3`, `redis#2/4`, `redis#2/5` | none | 0 |
| sonnet-sonnet | `redis#2/2` | `redis#2/1`, `redis#2/3`, `redis#2/4`, `redis#2/5` | none | 1 |

### redis#3

https://github.com/agentic-review-benchmarks/redis/pull/3

- `redis#3/1` Off-by-one error causing buffer overflow in extractSlotFromKeysResult (src/cluster.c:1112-1123)
- `redis#3/2` Incorrect condition causes cross-slot check for keyless commands (src/server.c:4141-4147)
- `redis#3/3` Uninitialized slot value for keyless commands due to missing assignment (src/db.c:3201-3203)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#3/1` | `redis#3/2`, `redis#3/3` | `redis#3/3` | 1 |
| opus-sonnet | `redis#3/1` | `redis#3/2`, `redis#3/3` | `redis#3/3` | 0 |
| sonnet-haiku | `redis#3/1` | `redis#3/2`, `redis#3/3` | `redis#3/3` | 1 |
| sonnet-opus | `redis#3/1` | `redis#3/2`, `redis#3/3` | `redis#3/3` | 1 |
| sonnet-sonnet | `redis#3/1` | `redis#3/2`, `redis#3/3` | `redis#3/3` | 1 |

### redis#5

https://github.com/agentic-review-benchmarks/redis/pull/5

- `redis#5/1` Incorrect memory calculation for QUICKLIST due to wrong denominator (src/object.c:1234-1239)
- `redis#5/2` Variable shadowing breaks sampling consistency for STREAM objects (src/object.c:1318-1319)
- `redis#5/3` Double-counting last listpack in STREAM memory calculation (src/object.c:1326-1336)
- `redis#5/4` Unused variable 'elecount' causes build failure with -Werror (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 0 |
| opus-sonnet | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 0 |
| sonnet-haiku | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 0 |
| sonnet-opus | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |
| sonnet-sonnet | `redis#5/1`, `redis#5/3` | `redis#5/2`, `redis#5/4` | none | 1 |

### redis#6

https://github.com/agentic-review-benchmarks/redis/pull/6

- `redis#6/1` Active defragmentation incorrectly forced ON after replication sync (src/replication.c:1956-1962)
- `redis#6/2` Stream entries incorrectly marked as referenced when cgroups_ref is NULL (src/t_stream.c:2707-2711)
- `redis#6/3` Inverted reply discard logic causes test infrastructure failure (tests/unit/memefficiency.tcl:70-75)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#6/1` | `redis#6/2`, `redis#6/3` | `redis#6/2` | 0 |
| opus-sonnet | `redis#6/1`, `redis#6/2`, `redis#6/3` | none | none | 0 |
| sonnet-haiku | `redis#6/1` | `redis#6/2`, `redis#6/3` | `redis#6/2` | 0 |
| sonnet-opus | `redis#6/1`, `redis#6/2` | `redis#6/3` | none | 0 |
| sonnet-sonnet | `redis#6/1`, `redis#6/2` | `redis#6/3` | none | 0 |

### redis#8

https://github.com/agentic-review-benchmarks/redis/pull/8

- `redis#8/1` Buffer overflow in HPEXPIREAT propagation array (src/t_hash.c:2306-2313)
- `redis#8/2` Off-by-one error in field expiration comparison (src/t_hash.c:742-743)
- `redis#8/3` Memory leak in HPEXPIREAT propagation (src/t_hash.c:2309-2313)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#8/3` | `redis#8/1`, `redis#8/2` | `redis#8/1` | 0 |
| opus-sonnet | `redis#8/2`, `redis#8/3` | `redis#8/1` | `redis#8/1` | 0 |
| sonnet-haiku | `redis#8/1`, `redis#8/3` | `redis#8/2` | `redis#8/2` | 0 |
| sonnet-opus | `redis#8/1`, `redis#8/2`, `redis#8/3` | none | none | 0 |
| sonnet-sonnet | `redis#8/1`, `redis#8/3` | `redis#8/2` | `redis#8/2` | 0 |

### redis#9

https://github.com/agentic-review-benchmarks/redis/pull/9

- `redis#9/1` HINCRBYFLOAT removes field expiration time locally on master (src/t_hash.c:2559-2559)
- `redis#9/2` Incorrect argument count in rewriteClientCommandVector causes malformed replication (src/t_hash.c:2571-2572)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `redis#9/1`, `redis#9/2` | none | none | 0 |
| opus-sonnet | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-haiku | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-opus | `redis#9/1`, `redis#9/2` | none | none | 0 |
| sonnet-sonnet | `redis#9/1`, `redis#9/2` | none | none | 0 |

### tauri#1

https://github.com/agentic-review-benchmarks/tauri/pull/1

- `tauri#1/1` Auto-increment version code incorrectly applied in dev mode (crates/tauri-cli/src/mobile/android/mod.rs:635-646)
- `tauri#1/2` Version code validation occurs before dev mode clamping causing build failures (crates/tauri-cli/src/mobile/android/mod.rs:649-667)
- `tauri#1/3` File comparison logic always evaluates to not-equal due to operand order (crates/tauri-cli/src/mobile/android/mod.rs:676-682)
- `tauri#1/4` Auto-increment version code lacks maximum value validation (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#1/2` | `tauri#1/1`, `tauri#1/3`, `tauri#1/4` | `tauri#1/1` | 0 |
| opus-sonnet | `tauri#1/1`, `tauri#1/2` | `tauri#1/3`, `tauri#1/4` | none | 0 |
| sonnet-haiku | `tauri#1/1`, `tauri#1/2` | `tauri#1/3`, `tauri#1/4` | none | 0 |
| sonnet-opus | `tauri#1/1`, `tauri#1/2` | `tauri#1/3`, `tauri#1/4` | none | 0 |
| sonnet-sonnet | `tauri#1/1`, `tauri#1/2` | `tauri#1/3`, `tauri#1/4` | none | 1 |

### tauri#10

https://github.com/agentic-review-benchmarks/tauri/pull/10

- `tauri#10/1` Cookie deletion incorrectly calls SetCookie instead of DeleteCookie (crates/tauri-runtime-wry/src/lib.rs:1712-1722)
- `tauri#10/2` Window size applied before position in window_features causing incorrect window placement (crates/tauri/src/webview/webview_window.rs:1315-1322)
- `tauri#10/3` Changed window naming pattern breaks window label consistency (examples/api/src-tauri/src/lib.rs:87-94)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| opus-sonnet | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-haiku | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-opus | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |
| sonnet-sonnet | `tauri#10/1` | `tauri#10/2`, `tauri#10/3` | none | 0 |

### tauri#11

https://github.com/agentic-review-benchmarks/tauri/pull/11

- `tauri#11/1` GitHub mirror URL construction missing path component (crates/tauri-bundler/src/utils/http_utils.rs:33-40)
- `tauri#11/2` WebView2 offline installer bypasses platform certificate verification (crates/tauri-bundler/src/bundle/windows/util.rs:65-68)
- `tauri#11/3` Inverted condition prevents lock version display for multiple crate versions (crates/tauri-cli/src/helpers/cargo_manifest.rs:194-204)
- `tauri#11/4` crate_latest_version missing proxy configuration with platform-certs (location not recorded)
- `tauri#11/5` GitHub mirror downloads bypass platform certificate verification (location not recorded)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#11/1`, `tauri#11/2`, `tauri#11/5` | `tauri#11/3`, `tauri#11/4` | `tauri#11/3`, `tauri#11/4` | 0 |
| opus-sonnet | `tauri#11/1`, `tauri#11/2` | `tauri#11/3`, `tauri#11/4`, `tauri#11/5` | none | 0 |
| sonnet-haiku | `tauri#11/1`, `tauri#11/2`, `tauri#11/5` | `tauri#11/3`, `tauri#11/4` | `tauri#11/3` | 0 |
| sonnet-opus | `tauri#11/1`, `tauri#11/2`, `tauri#11/5` | `tauri#11/3`, `tauri#11/4` | `tauri#11/3` | 0 |
| sonnet-sonnet | `tauri#11/1`, `tauri#11/2`, `tauri#11/5` | `tauri#11/3`, `tauri#11/4` | `tauri#11/3` | 0 |

### tauri#3

https://github.com/agentic-review-benchmarks/tauri/pull/3

- `tauri#3/1` TOML parsing errors incorrectly wrapped as JSON errors (crates/tauri-utils/src/config/parse.rs:384-391)
- `tauri#3/2` Case mismatch between BundleType serialization and deserialization for Flatpak (crates/tauri-utils/src/config.rs:167-183)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#3/1`, `tauri#3/2` | none | none | 0 |
| opus-sonnet | `tauri#3/1`, `tauri#3/2` | none | none | 0 |
| sonnet-haiku | `tauri#3/1` | `tauri#3/2` | `tauri#3/2` | 0 |
| sonnet-opus | `tauri#3/1`, `tauri#3/2` | none | none | 0 |
| sonnet-sonnet | `tauri#3/1`, `tauri#3/2` | none | none | 0 |

### tauri#7

https://github.com/agentic-review-benchmarks/tauri/pull/7

- `tauri#7/1` GitHub mirror URL ignored, always downloads from original URL (crates/tauri-bundler/src/utils/http_utils.rs:45-61)
- `tauri#7/2` Version mismatch between CLI and Tauri core in metadata (crates/tauri-cli/metadata-v2.json:6-6)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | `tauri#7/1` | `tauri#7/2` | none | 0 |
| opus-sonnet | `tauri#7/1` | `tauri#7/2` | `tauri#7/2` | 0 |
| sonnet-haiku | `tauri#7/1` | `tauri#7/2` | none | 0 |
| sonnet-opus | `tauri#7/1` | `tauri#7/2` | none | 0 |
| sonnet-sonnet | `tauri#7/1` | `tauri#7/2` | none | 0 |

### tauri#9

https://github.com/agentic-review-benchmarks/tauri/pull/9

- `tauri#9/1` Incorrect tauri version in metadata file (crates/tauri-cli/metadata-v2.json:6-6)
- `tauri#9/2` Dependency version mismatch for tauri-bundler (crates/tauri-cli/Cargo.toml:50-50)

| Mapping | Found | Missed | Candidate only | Unmatched posted |
|---|---|---|---|---|
| haiku-sonnet | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| opus-sonnet | none | `tauri#9/1`, `tauri#9/2` | `tauri#9/1` | 0 |
| sonnet-haiku | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
| sonnet-opus | none | `tauri#9/1`, `tauri#9/2` | `tauri#9/1` | 0 |
| sonnet-sonnet | none | `tauri#9/1`, `tauri#9/2` | none | 0 |
