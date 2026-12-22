# How we measure: A/B method, gates, conformance, review

DRAFT. Most of our wrong conclusions came from valid arithmetic on an invalid run. This page is the method we
converged on. The PR evidence format is in [../agents/evidence.md](../agents/evidence.md).

## 1. The rules, and the incident behind each

| Rule | Why |
|---|---|
| **Every frame time comes with game speed.** | Two builds drew at the same rate; one "felt" twice as slow. Its simulation ran at 47-54 % speed: the host's frame-rate block averaged clamped instantaneous values, so bunched flips read 15-23 fps too high. Hours went into render-side theories first |
| **Warm caches on both arms, checked by key.** | A changed library compiled hundreds of pipelines live: black frames, a "35 s slower load" that was a never-written archive |
| **At most 3 runs per test.** A-B-A, or one run with the switch toggled in phases. | Long A-B-B-A chains of 8-16 runs blocked the machine for hours and taught us nothing three runs did not |
| **Stop a run once the data is in.** Every run, including its warm-up, about 3 minutes or less. | Long runs held the slot for everyone else |
| **A quiet machine for performance runs only.** Functional runs (does it boot, is the picture right) run under load. | Runs under load from other jobs measured far slower than the same scene on a quiet machine, so their numbers could not be compared |
| **Name the scene and check the run reached it.** | A hub was mistaken for a level, a menu for gameplay; a static view (17 ms) was compared with a flight (50 ms) |
| **Mark every claim: measured, cited, estimated.** | Several plans were built on premises nobody re-checked ("the game has no jitter") |
| **A new switch is on only when set to 1.** State the default; verify the arm from the run log. | The first build of one fix read the switch as "not zero", so the "off" arm was on |
| **The player's path is the test setup.** A/B through the same launcher and profile players use. | Wins measured with test-script settings never reached the player profile; about two thirds of our tuned shader rows silently missed on the shipped build for several releases |
| **Never trust a dry flag you have not read.** | A dry run passed to a launcher without dry support started the real thing |

## 2. Comparing two things

- **Interleave.** A-B-A in one session, or A and B toggled every N seconds inside one run (a live switch file). The
  second form cancels drift and route position.
- **Same machine, same power mode.** The GPU clock alone moves about 7 % between power states, more than most effects.
- **Judge the right metric.** On a route whose frame rate swings between 18 and 30 fps, the median is noise. We judged
  wall milliseconds per frame from the command-processor gap counters, or GPU busy ms per frame, at matched work
  (equal draws or dispatches per frame).
- **A single shader timing is noise.** Identical text timed twice on an M6 differed by more than 3 % in 28-32 % of pairs. Quote
  a change against an unchanged-text control timed in the same batch.
- **Static cost does not predict speed.** An instruction-count model got the direction right on 5 of 7 variants, and
  missed a vertex shader that had fewer instructions, more spills and ran 25 % slower. Predicting which shader change
  will be faster from static features reached a hold-out AUC of only 0.55-0.72.
- **Shader wins do not reach the frame when the frame is bound elsewhere.** A table of 60 tuned shaders worth about
  166 ms per second of shader time in isolation measured no gain in game (M4 Pro, A-B-A 55.1 / 51.8 / 50.6 ms, the
  first run noisy).
- **Timings from another GPU generation are candidates.** The same shader text was faster on one generation and
  slower on another; confirm on the machine you ship for.

## 3. Gates

| Gate | What it fails |
|---|---|
| Zero live compiles | any shader, library or pipeline compiled while playing, after a prepare ([shader-prep.md](shader-prep.md)) |
| Speed against the previous release | the main workload slower than the last release on wall ms per frame |
| Hit counters | a lookup (a tuned shader row, a list entry) that stopped matching; a skipped check counts as a failure |
| Release rehearsal, early and nightly | the exact public install path, from a clean clone, on every supported title |
| Real inputs for shader changes | a shader change validated only on synthetic inputs. One passed synthetic checks and flickered in game |
| Privacy | personal names, private paths or game data in files or history |

## 4. Conformance instead of game runs

A conformance suite of about 350 headless cases (synthetic command streams with known answers, no game data) runs the
real renderer in about 8 minutes on the M4 Pro laptop. It catches ordering bugs that a game shows as one bad frame in a thousand. See
[command-processor.md](command-processor.md) for what it found.

Unit tests carry **negative controls**: the test is run once with the fix removed (or a rule weakened in a copy of
the header) and must fail. Concurrency code also runs under ThreadSanitizer, and timeline rules are checked against
a model of the GPU with thousands of random interleavings.

## 5. Review loops and how work was split

- A design question with no precedent goes to the strongest model first, as a short design note with measurements.
  Implementation of a clear design goes to a cheaper model. Analysis of logs goes to the cheapest.
- After **one** failed attempt at a fix, escalate: a second blind attempt by the same agent rarely does better.
- Every agent ends with exactly one report: what was built, which branch, what was measured with n, what was not
  checked, and what it left running or on disk.
- An independent code review runs on every branch before it lands, from the diff, not from the author's summary.
- Before planning, search the decision log and the experiments index. Re-testing settled ideas was a large share of
  our wasted runs.

## 6. Run validity checks before any verdict

A run is checked for: the scene reached, a steady window present, no compile during the window, the expected library
actually loaded (we proved this per run with `vmmap`; a fallback library path once tested the wrong build for a day),
the frame-dump budget not exhausted (a dump budget once ended runs at 94 s and looked like a stall), and the machine's
load and power mode. A contended run is invalid, not "a bit slow".

## 7. What we would do next

1. Generate the symptom index and the per-run health line from the same counters, so a reviewer sees validity at a
   glance.
2. Make every measurement switch print, in the run's first lines, which implementation it selected.
