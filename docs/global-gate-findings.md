# Global noise gate: study (2026-12-07); built as tools/inputgate_patch.py, works on the unit (see HANDOVER)

Question: can every preset get an input noise gate, as the HX Stomp's Input block has, without touching the DSP
program? Short answer: probably yes, the same way as the hidden Global EQ (docs/global-eq-findings.md), with the
gate in the first chain place `pre.0`. Not yet checked on the unit.

## What exists

- **The HX Stomp's gate is part of its Input model** (`HelixStomp_AppDSPFlowInput`: noiseGate, threshold, decay,
  select, gain, ...). The HX Effects' Input model (`HelixFx_AppDSPFlowInput`) has no gate. Porting the Stomp's
  model is out: it is Stomp firmware, and growing the Input composite grows the top-level program (the kind of
  change that gave Boot Failure -33 in Global EQ stage 1).
- **The HX Effects has the stock gate blocks**, mono and stereo: Noise Gate (Threshold, Decay, Level), Hard Gate
  (Open/Close Threshold, Hold, Decay, Level), Horizon Gate (Mode, Sensitivity, Gate Range, Level). DSP memory
  (DM / PM words, stereo): Noise Gate 14 / 8, Hard Gate 20 / 82, Horizon Gate 76 / 36; the Global EQ's
  Parametric EQ is 130 / 58. The Noise Gate is the one that matches the Stomp's input gate.
- **Spare pool slots**: `fx.10`, `fx.11`, `fx.12` (fx.9 holds the Global EQ, fx.13..15 the amps). Each already has its
  memory in the top-level heaps, so a hidden block there costs DSP time only.

## Where it can run

- Top-level run order (App slot tag = member + 1): `input.1` (member 0), `input.0` (7), `pre.0..8` (9..17), `split`
  (18), `lower.0..8`, `upper.0..8`, `join`, `post.0..8`, `output.0`. **`pre.0` runs straight after the input**, so a
  gate linked into it gates the dry input before every block.
- How blocks get places (appDspFlow.c): each zone (pre / upper / lower / post) has nine entries; a block's
  `location` is {zone, indexInZone} and the claim routine 0x280ece10 `(zone, indexInZone)` takes entry
  `indexInZone` as given (callers 0x280edd54 move, 0x280ee66c add, via 0x280f9a18 with zone = location[1],
  index = location[4]). There is no free-place search: a zone fills from its own index 0.
- The flow's sizes satisfy `preSize + upperSize + postSize <= 9`, and the code asserts `preSize == 0`,
  `upperSize == 9`, `postSize == 0` for the plain layout. With the split at its usual place (before the first
  block; the preset format's split/merge places "1 and 10 normally"), **every block is in `upper` and the pre zone
  is empty**. `pre.k` is used only when the split has been moved to the right of k blocks.

So `pre.0` is free in an ordinary preset but taken whenever a preset has blocks before its split.

## Design (proposed)

The app's flow set-up (0x280f1060) fills each zone entry with a position handle and its disable-param handle from
symbol tables. A hook after it **shifts the pre zone by one**: entry k gets `pre.(k+1)`'s handles for k = 0..7, so
the app never touches `pre.0`; the gate (Noise Gate Stereo in `fx.10`, harness as the EQ's) is linked into
`pre.0` and enabled at the end of the DSP set-up, next to the EQ's hook (0x280f93f2). A preset's pre blocks then
run in `pre.1..8` after the gate, in the same order as now. Only Entry 0 changes; no DSP program, Entry 3 or
Entry 4 change.

Known gap: a preset with **nine** blocks before the split needs a ninth pre place. Entry 8 has none left; the
choices are to give it `pre.0` (the gate is then replaced for that preset and re-linked on the next preset change;
that block would run first, out of order) or to refuse it. Such presets look rare (split dragged past every block)
but this needs a decision.

To check on the unit (memory window, read only): the pre zone's flags (flow + 0x7f8 + 4 + 20k + 0x10; flow 0 =
[[0x281a1708]]) for a few presets, to confirm `preSize` is 0 with the split at the start; that moves, adds and
removals never reach `pre.0` after the shift.

## Settings

- The 15 DSP-global records (ids 150..164, saved as one 15-element array) are all used: 157 Master Volume,
  150..156 and 158..163 the EQ's 13 values, 164 Reset EQ. **There is no spare saved place.**
- 164 (Reset EQ) is an action and its stored value is never read. A Noise Gate needs On/Off, Threshold and Decay:
  these could be packed into 164's 32-bit value (stored as an int), with Reset EQ and the three gate rows as
  hook-only ids (as the EQ's ids are now, the stock code never sees them). The record count, file format and
  loader stay as they are.
- Rows: on Global Settings > Ins/Outs after the EQ (row 8: Gate On/Off, Threshold, Decay), as the Stomp's Input
  block shows them.
