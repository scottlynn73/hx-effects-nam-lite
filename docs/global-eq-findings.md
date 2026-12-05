# Global EQ findings (Part E3, offline study, 2026-12-05)

HX Effects 3.80.0 (`HX_Effects_v3.80.0_0xd97239907.hxf`) against HX Stomp 3.80.0 (`HX_Stomp_v3.80.0_0x103966115.hxf`),
read offline with `re/fw.py` and `re/graphs.py`, as in docs/amps-findings.md. Nothing from the Stomp firmware is in
an image or in git. Addresses are the Effects' Entry 0 unless said otherwise. Nothing was built or flashed.

## Short answer

The **EQ itself is already on the HX Effects; the Global EQ feature around it is not.**

- The Stomp's Global EQ is not a model of its own. It is an instance of the ordinary **Parametric EQ (Stereo)**
  block (`HD2_EQParametricStereo`, 12 parameters: low cut, low/mid/high bands, high cut, level) placed in a fixed
  slot of the Stomp's App graph. That block, its DSP graph and its DSP routines are on the Effects, byte for byte the
  same size and cost (below).
- Missing on the Effects: the slot in the App model's graph, the App's two Global EQ parameters, any code that puts
  the EQ in that slot or saves its settings, and the Global EQ screen. The Effects carries shared Helix code with
  an empty Global EQ save slot, and some of the screen's icon names, but nothing that works.
- So enabling it is not a flag to flip. It means adding a slot to the App model and writing the app-side code (bind,
  save and restore, screen, switch), which is well beyond the amps work. Cost if done: about 3.4 % of the DSP at
  Line 6's charge (2.3 % measured with our DSP rewrites), 130 DM and 58 PM words, always loaded.

## What the Stomp has (verified)

- **App model** (`HelixStomp_App`, Entry 3) names a graph slot `GlobalEQ.unbal` next to `output.0`,
  `tunerOutput` and `HD2Tuner`, and two App parameters with states: `enableGlobalEQ` (on/off) and `applyEQ`
  ("Apply EQ": `1/4"` or `1/4"+Send`). So the EQ sits on the unbalanced (1/4") outputs, after the whole preset,
  and can also cover the send.
- **The EQ model**: `HD2_EQParametricStereo` is model 1 in the Stomp's Entry 3, right after the App, the only
  ordinary block placed that early. Its graph is composite 0x600012 (shared with Simple 3-Band, Low/High Cut, Tilt
  and Shelf stereo): 130 DM words, 58 PM words, no SDRAM, 18 members, DSP routines 0x102 and 0x80.
- **The App graph is bigger on the Stomp**: the App blob is 25,518 words against the Effects' 21,012, and its
  header's member count is 270 against 234 (+36, which is two Parametric Stereo graphs' worth of members; one for
  the 1/4" outs and one for the send would fit `applyEQ`, but that is inferred, not decoded).
- **App code and screen** (Stomp Entry 0): `Global EQ`, `Reset Global EQ?`, `gGlobalEQViewID` (a view of its
  own). Entry 7 (graphics) has `Button_GlobalEQ`, `GlobalEQ_Low / Mid / High / LowCut / HighCut` and their `Off`
  versions, `Icon_GlobalEQ`, `Icon_GlobalEQOff`.

## What the Effects has (verified)

- **The EQ block**: `HD2_EQParametricStereo` (model 2367, preset id 135) and `HD2_EQParametricMono` (model 16,
  preset id 131), Table 1 charges 252 and 244, the same as the Stomp's. The stereo graph is composite 0x600018 here,
  with the same 130 / 58 / 0 / 18 need and the same routines. Its fair charge from the 2026-12-01 sweep
  (tools/fair_costs.json) is 175.
- **App model** (`HelixFx_App`): the same slot list as the Stomp's (`input.*`, `pre.*`, `lower.*`, `upper.*`,
  `post.*`, `output.*`, `tunerOutput`, `HD2Tuner`, `fx.0..15`), but **no `GlobalEQ.unbal`**, and no
  `enableGlobalEQ` / `applyEQ`. Its graph is the smaller one above. The other App parameters around them
  (`masterVolume`, `tunerEnable`, `muteOutput` ...) are the same.
- **Leftovers of shared Helix code, inert**:
  - The global-settings restore at 0x280c78ee..0x280c7928 logs four lines in turn: "Setting global system / DSP /
    TUNER / EQ state done". After the EQ line it does nothing but set the EQ file's save flag (0x280e987c: byte +4
    of 0x2819f040). No EQ values are applied.
  - That flag makes the save tick (0x280e90d8) call the settings writer 0x280c6fcc with kind 0. Kind 0 writes one
    fixed byte and nothing else (0x280c7066). Kinds 1, 2 and 4 write the system (0..0x88), DSP (0x96..0xa4) and
    tuner (0..0xa) values. So the Global EQ save slot exists and is empty.
  - Entry 7 has `Button_ConfigGlobalEQ`, `Button_ResetGlobalEQ`, `Icon_BarGlobalEQ`, `Icon_GlobalEQ`,
    `Icon_GlobalEQGraphic`, `Icon_GlobalEQOff`, but not the per-band graphics the Stomp's screen uses. The Effects
    app has no Global EQ view and no string for one.

## Where it would sit, and the "always loaded" question

- **Signal path**: after the last block of the preset and the output block, before the 1/4" outputs (and, with
  `applyEQ` = 1/4" + Send, the send too). Where it falls relative to Master Volume (global 157, an App parameter)
  was not established. It is global: every preset, not stored in presets.
- **Always loaded**: on the Stomp the EQ is part of the App graph itself, a fixed slot like the tuner, not an `fx.N`
  slot that presets fill. The App graph is built once at start-up and not rebuilt with presets. So its DSP time and
  memory are taken whether Global EQ is on or off, which is what Helix users report. This comes from the graph's
  structure; it has not been measured on a unit. Whether "off" also skips the routine's run time (bypass) or only
  passes audio through unchanged was not established.

## Cost on the HX Effects, if it were added

- DSP: one Parametric EQ (Stereo) is charged 252 units, **3.4 %** of the DSP (75 units a point, tools/fair_costs.py).
  With our DSP rewrites it measures 175, 2.3 %. Two instances (outs and send) would double that. A fixed slot takes
  this off every preset's budget.
- Memory: 130 DM + 58 PM words, no SDRAM, per instance. The DSP's Blob 0 buffer is already enlarged for NAM. The
  App's own memory budget with a bigger graph is not known.

## What enabling it would take

1. **Entry 3, App model**: add the `GlobalEQ.unbal` slot to `HelixFx_App`'s graph, and add `enableGlobalEQ` /
   `applyEQ` (with their states) as parameters. The App blob's node tree and parameter map are not decoded yet. This
   is the riskiest part: the App graph carries every preset's audio, so a mistake mutes or crashes the unit, not
   just one block.
2. **DSP (Entries 2 and 4)**: nothing new. The EQ's graph and routines are already there.
3. **Entry 0, the app**: put the EQ model into the slot at start-up, and store its 12 values with the system
   globals. The kind 0 save slot is there but writes nothing. Also needed: a Global EQ screen in Global Settings
   (three knobs a row, as the other pages; the Effects has two of the Stomp's icons), reset, and on/off.
4. **The switch**: the Stomp toggles it by holding BYPASS on the Home screen. The Effects has no BYPASS switch, and
   no free long press (E2's study: hold MODE = Pedal Edit, hold TAP = Tuner, FS1..FS6 act on press). It would take
   a combo, as E2 did, or a Global Settings item only.

Rough size: larger than Master Volume (E1) plus the combo (E2) together, and step 1 needs the App blob format
worked out first.

## Cheaper ways to the same sound

- **A Parametric EQ block at the end of each preset** (the preset builder can add one): the same DSP code and
  cost, works today, and is only paid in presets that use it. It isn't global (each preset has its own settings).
- **An app-side "global" EQ without a new slot**: keep one set of EQ values in the globals file, and have the app
  write them into a Parametric EQ block in a fixed position whenever a preset loads. No App-graph surgery, but it
  uses a block slot and its DSP in every preset, and it changes what presets contain: not looked at further.

## Porting the Stomp's design: what it takes (branch `global-eq`, 2026-12-05)

User's choice (2026-12-05): copy the Stomp's design (a Global EQ slot in the App graph), not a spare block holder or
a per-preset EQ block. Decoded offline on both units with `re/appgraph.py` (`python3 re/appgraph.py e|s
check|slots|tree`; its sections check passes on both).

### Three layers, all decoded

1. **The top-level DSP program: Blob 0's header** (Entry 4 blob 0, the SHARC's graph library). Header word 10 is the
   member count (Effects 115, Stomp 170), word 11 the offset of its member records (22 on both), the same 20-word
   records as composite members (word 6 primitive or composite id, 0 = placeholder; words 13..15 DM / PM / SDRAM).
   Members have **no edges**: each one reads and writes numbered audio buffers (word 7 inputs at word 8, word 9
   outputs at word 10; words 11/12 its control values). So the graph is a program in member order with buffer
   numbers, and a member's index is its identity everywhere else (below). Every preset runs inside it: `fx.0..15`
   are its `0x600004` harness members, `pre.*` / `post.*` / `lower.*` / `upper.*` its placeholders.
2. **The App model's slot table** (Entry 3, 32-byte entries from the App record's word 9): `{1, ptr, name index,
   local id, member, 1, ptr2, model}`. Word 4 is a **member index in the top-level program** (above), word 7 the
   model bound into it. Word 2 indexes Entry 3's string list.
3. **The App blob** (Entry 4 blob 1): the ordinary model-blob layout that tools/patch_amp.py's `nam_host_blob`
   documents: `{3, 2, T, nT, I, nI, P, sizeP, S, nS, N, nN}`, paths and values, node tree at T (4-word nodes
   `{tag, composite id or -1, first child's offset, children}`), parameter map at P, parameter inits at N, pointer
   fix-ups at I, child graphs at S. The root's children are the slots: each child's tag is its slot's member index.

### What the Stomp's Global EQ is, in those terms

At the output end of the Stomp's top-level program, after the bus read (`0x261a`) that carries the mix to the
outputs:

- member 93: composite `0x600012` (the Parametric EQ Stereo graph: 130 DM, 58 PM), reading buffers 5, 6;
- member 94: a 1-in / 1-out placeholder, the `GlobalEQ.unbal` slot (model 1, the Parametric EQ);
- then about 15 mixers (`0x84`), switches (`0x2a9b`), gains (`0x80`), sums (`0x2391`) and further placeholders,
  which must be the on/off and `applyEQ` (1/4" or 1/4" + Send) routing.

The Stomp's program is 55 members longer than the Effects'. Its output stage is laid out differently (tuner input
on a member of its own, more output sinks), so it can't be copied over member for member. The Effects' output
stage is members 63..88: post.8, the output sink, `output.0`, the tuner feed, then gain / mixer / placeholder members
into the output sinks (`0x2aa8`, `0x2aaa`) and the tuner's filters (`0x102` x2) and pitch detector (`0x271d`).

The ARM apps hold none of the slot or parameter names (`GlobalEQ.unbal`, `enableGlobalEQ`, `masterVolume`,
`HD2Tuner` ...): they address slots and parameters by number, as Master Volume (global 157) showed.

### The work, layer by layer

1. **Blob 0, top-level program** (the riskiest part): add the EQ member(s) and their switching into the Effects'
   output stage, with new buffer numbers. Inserting members renumbers every later member (`HD2Tuner`, `fx.0..15`,
   looper, the modulators), which the slot table and the App blob refer to by number. The ARM app and the SHARC code
   may hold some of those numbers too: not checked. Appending at the end avoids the renumbering, but whether member
   order is run order (and so whether an EQ at the end can sit before the outputs) is not established. Blob 0 sits
   in a fixed SHARC buffer, already enlarged for NAM.
2. **App blob**: a root child for the new slot, the EQ's subtree, parameter-map entries and inits for
   `enableGlobalEQ` / `applyEQ`, fix-ups.
3. **Entry 3**: the slot table entry and the two App parameters with states; the App record's counts.
4. **Entry 0, ARM app**: bind the EQ model into the slot at start-up (the Stomp's code for this not yet found), save
   and restore the 12 values (the kind 0 save slot is there and empty), a Global EQ page in Global Settings, reset,
   and an on/off.
5. **Testing**: nothing above can be run offline end to end. A mistake in layer 1 or 2 silences or hangs the unit on
   every preset, until it is flashed back.

Estimate: several sessions of decoding and building, then a series of test flashes, with a real chance that layer 1
turns out to need SHARC-side numbers we can't find. Much larger than E1 + E2.

## Not established

- (Since decoded: the App blob's layout and how `GlobalEQ.unbal` maps to the top-level program; see the section
  above. Not decoded: the meaning of the Stomp's switching members, member by member.)
- Whether the Stomp runs one EQ or two (outs and send), and what "off" costs at run time.
- How the Stomp's app binds the EQ into the slot and where it saves the 12 values. The Stomp's Entry 0 was searched
  for strings only.
