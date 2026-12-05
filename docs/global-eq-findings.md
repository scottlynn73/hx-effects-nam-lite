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

## Port resumed (2026-12-05): the output stages decoded, and a design

Correction to the above: a slot's word 4, and a tree tag, is the **member index + 1** (tag 0 is the root). So
`output.0` is the output sink, `HD2Tuner` the pitch detector (`0x271d`), and the Stomp's `GlobalEQ.unbal` is
member 93, the EQ composite itself. Its App-tree node has the same 16 children as the EQ model's own tree. Paths in
the App's parameter map start with a tag too: `masterVolume` writes pid 1 of tags 68 and 71 (Effects members 67
and 70, two `0x80` gains).

**Blob 0 header** (from tools/patch_amp.py's `sharc_blob0_check` and both units): word 3/4/5 = the top-level
members' DM / PM / SDRAM totals (plus 16 DM per record of the field 0xd table), word 6 = their word-16 total,
word 8 = control slots (member connections, `{2, off, 0}` at word 2, `word 1 >> 1` of them, point to `2k` or `2k+1`),
word 9 = audio buffers (8 / 12), word 10/11 = member count and table offset. Connections point only into the
wiring data, never at member records, so the member table can be rebuilt at the end of Blob 0 with the old data
left where it is (the SHARC relocates each field separately).

**Output stage, Stomp** (members 88..105): bus read `0x261a` -> buffers 5, 6; EQ `0x600012` 5, 6 -> 7, 8; two
`0x84` mixers (96, 102) mix dry and EQ'd per side, their two gains (pid 1, pid 2) set to 0 or -120 dB by
`enableGlobalEQ` / `applyEQ` (ops `0x57`, `0x2b`); then Master Volume's gains (118, 122). So **the EQ runs all the
time; on/off is a crossfade**.

**Output stage, Effects** (members 66..76): bus read `0x261a` -> buffers 2 (L), 3 (R); Master Volume gains (67,
70); routing (`ph1` copies, a `0x84` mono sum at -6 dB); sinks `0x2aa8` (75, 76). Buffers 0 and 1 carry the tuner
feed from member 64 to member 82 and must not be touched.

**Design (as the Stomp, minimum members)**: insert three members after member 66:

| new | id | in | out | role |
|---|---|---|---|---|
| 67 | `0x600018` (Parametric EQ Stereo) | 2, 3 | 8, 9 | the EQ, always running |
| 68 | `0x84` mixer | 2, 8 | 2 | L: dry / EQ'd crossfade |
| 69 | `0x84` mixer | 3, 9 | 3 | R: dry / EQ'd crossfade |

Buffers 8 and 9 are new (word 9: 8 -> 10). Every later member moves up by 3: the slot table's word 4, the App
tree's root-child tags and the first id of every App path at tag 68 or above get +3. Nothing in the ARM app or
the presets names a member (they go by slot and App parameter), and the SHARC engine is generic, so those three
places should be all. That's to be confirmed by the first test flash.

**Staged test flashes** (each one only after asking):

1. DSP only (built: tools/globaleq_patch.py, `_GlobalEQ1`): only the EQ member goes in (+1 renumbering), its output
   buffers unread. The EQ's ten filters (`0x102`) have no control defaults in the composite (a preset's EQ block
   gets every value from its model's inits), so nothing may hear it until stage 2 gives it start-up values. The
   unit should sound exactly as now; this proves the new top-level program loads and the renumbering is complete.
   Blob 0 has too little room in the full build to append a new table (1,728 words free), so the table goes in the
   stock composite table's place (word 3095), unused once the NAM build moved that table to the end.
2. EQ audible: the same with the mixers reversed and a fixed, obvious EQ setting written at start-up by the App
   blob's parameter inits. This proves the EQ is in the path.
3. The App side: `enableGlobalEQ` driving the mixers, the EQ's 12 values as App parameters (or the EQ model
   bound to a new `GlobalEQ` slot as the Stomp does), saving them in the empty kind 0 save slot, and a Global
   Settings page. The choices there (page, knobs, switch) are yours.

**Stage 1 on the unit (2026-12-05): "App enter", "Boot Failure -33".** Cause (offline, near certain): the DSP
allocates the top-level program's memory from two heaps whose sizes Line 6 sets to exactly the stock program's
totals, with no slack. In Entry 2's heap set-up (around word 42050..42200, 48-bit `Rn = imm32` loads):

| heap | HX Effects | size | = Blob 0 header | HX Stomp | size |
|---|---|---|---|---|---|
| top-level DM | 0x96a5a..0x9b576 | 19,228 | word 3 (DM total) | 0x96a9e..0x9b6d4 | 19,510 = its word 3 |
| top-level PM | 0xe19f4..0xe3c81 | 8,845 | word 4 (PM total) | 0xe1a00..0xe3cf1 | 8,945 = its word 4 |

The EQ adds 130 DM and 58 PM, so the allocation fails (-33; the ARM app only displays a code it is given). Both
heaps are boxed in: DSP code uses variables right after each end (0x9b576, 0x9b586, 0x9b653 ...; 0xe3c82, 0xe3c92
...), the area below the DM heap holds the top-level audio buffers (a pointer table at 0x965ea, 0x966fa, ...), and
internal memory is nearly full in the full build (Block 3: a few dozen words). The extra buffers 8 and 9 would also
need room there: a fix should put the EQ's output in buffers that are dead at that point (4..6 are rewritten
before they are read), not add buffers.

No member of the top-level program is spare: the looper (311 DM / 12 PM) is used, and the 16 effect harnesses
are all used (fx.13..15 hold the amps).

Ways forward:

1. **Move the two top-level heaps** to larger regions, freeing internal memory by moving some other heap to DDR2
   as was done for Heap 6 (NAM). Candidate: the internal heap 0xb2000..0xb6c10 (19,472 words, just enough for the
   DM side). Not yet known what uses it, how full it gets, or what DDR2 would cost it in speed; the PM side needs
   8,907 words somewhere too. Risky: a wrong guess means another boot failure or slower blocks.
2. **A smaller EQ** (fewer of the `0x102` filters, at 9 DM / 4 PM each) needs less, but still more than zero, so
   it doesn't avoid 1.
3. **The app-side alternative** from the study: no change to the top-level program; the app puts an ordinary
   Parametric EQ block at the end of each preset as it loads, with the values kept in Global Settings. Costs one
   of the 9 block places and its DSP in every preset, but no heap or Blob 0 surgery.

**User's choice (2026-12-05): the app-side EQ (3).** First findings:

- Chain positions (`pre.0..8`, `upper.*`, `lower.*`, `post.*`) are empty top-level placeholders (model `NO_ASSET`);
  blocks live in the `fx.0..15` harnesses (`HD2_AppFxHarnessMono`). The app's flow (appDspFlow.c) keeps pre /
  upper / lower / post zones and asserts `preSize + upperSize + postSize <= APP_DSP_FLOW_MAX_BLOCKS_PER_ZONE` (9).
  How a position is told which harness to run is not yet traced.
- The app's flow has room for ten block records but uses nine (docs/amps-findings.md); since the amps work they
  are tied to `fx.0..5` and `fx.13..15`, so `fx.6..12` hold no block at all, and each already has its memory in
  the top-level heaps. A spare record and harness for the EQ cost no new DSP memory, only DSP time when used.
- Two shapes:
  - **Visible**: the app adds an ordinary Parametric EQ block as the preset's last block when it loads. It shows
    in the preset and HX Edit, takes one of the 9 places (a full preset can't have it), and must be kept out of
    saved presets.
  - **Hidden**: the EQ in the spare tenth record on a spare harness, outside the 9 places, after the last block.
    Needs the position-to-harness link traced, and a way into the chain after the last position that doesn't
    grow the top-level program.

**User's choice (2026-12-05): hidden.** How the app puts blocks in the chain (decoded offline):

- The top-level program has two kinds of placeholder: the 36 chain positions (`pre/lower/upper/post.0..8`, each
  with its own enable control, App params `disable…`) and a pool at the end (members 86..106: `fx.0..15`, the
  looper and three more, all on one control) that doesn't run in sequence. A position runs whatever pool member
  the app links into it.
- The app names DSP objects by Entry 3 string index ("symbol"; `fx.0` = 0xfad .. `fx.15` = 0xfbc, `post.8` =
  0xfa9, `HD2_AppFxHarnessMono` = 0x914), never by member number. DSP API wrappers at 0x280ecbf4..0x280ecd02;
  so far: 0x280ecbf4 `(ctx, parent, symbol, &out)` finds a child object; 0x280ecc3c the same for a parameter;
  0x280ecc30 `(ctx, slot, model symbol, &out, 0)` creates a model instance; 0x280ecc74 `(ctx, slot, instance)`
  binds it into the slot; **0x280ecc7c `(ctx, position, slot)` links a slot into a position**.
- Flow set-up (0x280f1060): per zone (pre flow+0x7f8, upper +0x8b0, post +0x968, lower +0xa20) nine 20-byte
  entries `{position handle at +4, disable param, ...}` from the symbol tables at 0x280f1a84 / 0x280f1aa8 /
  0x280f1a60 / 0x280f1a3c (and 0x280f19d0 .. for the `disable…` params). Block records: [flow+0xb14] of them
  (9) at flow+0xb40, 0x9f4 bytes each, room for ten; each gets its slot from the table at 0x280f1a18 (`fx.0`..
  `fx.8`, the amps build changes 6..8 to `fx.13..15`), an `HD2_AppFxHarnessMono` instance bound in, and its slot
  handle at record+0x30. The looper gets the same treatment by symbol 0xf47.
- Placing a block: 0x280ed1f8 `(flow ctx, position entry, record)` links record+0x30 into the position with
  0x280ecc7c, then record+0x9f0 = position entry, position entry+4 = record, record flag 2.

**Design (first version, corrected below)**: a tenth record (index 9, the spare room) on `fx.9`, set up at start-up like the nine, with the
Parametric EQ (Stereo) loaded into its harness, linked into `post.8` (always the last position: after the join,
before the output), `disablePost.8` cleared. `post.8` is only needed by a preset with all nine blocks after the
join; then the preset gets it and the EQ is left out. Hooks: flow set-up (create the record), and the end of every
layout change (re-link the EQ if `post.8` is free). No change to the top-level program, Blob 0 or Entry 4.

First test image (proposed): only the start-up part, with a fixed, clearly audible EQ setting, to prove that a
tenth harness linked into `post.8` plays and survives preset changes. Settings page, saving and the on/off come
after.

**Hidden EQ: test image 1 (as built, 2026-12-05).** Decoded further before building:

- **The tenth record room is not spare.** The allocator (0x280ed3ec / 0x280ed4bc) sends block type 0x16 (the
  loopers; the browser item's first byte) to flow+0x64d4 = flow+0xb40 + 9 x 0x9f4, and the flow set-up gives that
  record the `looper` slot (flow+0x6504 = record+0x30) and an `HD2_AppLooperHarness`. So the EQ gets no app record.
- It doesn't need one. The DSP API wrappers (0x280ecbf4..) ignore their first argument and take DSP object
  handles; the app's records are only its own bookkeeping. Placing a block is, underneath: getChild(root,
  "fx.N") -> slot; create + bind `HD2_AppFxHarnessMono` (0x914) in it; getChild(slot, "modelSlot" 0x915); create +
  bind the model there (0x280f3e74 does this, then reads the model's parameter list); set the harness's
  `bypassMode` (0x918) to {int, 0} (on; 3 is off, 1 off with trails, 0x280f3d38); link the slot into a position
  (0x280ecc7c `(position, slot)`); set the position's disable control on the root object to {bool, 0}
  (0x280edc88). Value structs are {u8 type, u32 value}: 1 bool, 2 int, 3 float.
- Zones: Z = flow + 0x7f8 / 0x8b0 / 0x968 / 0xa20 (pre / upper / post / lower), Z[0] = the flow, then nine
  20-byte entries from Z+4: {position handle, record, Z, disable param handle, flags} (flags: 1 claimed by
  0x280ece10, 2 enabled, 4 has a record). `post.8` = flow+0xa0c. Removing a block disables its position and
  clears the bookkeeping; nothing unlinks in the DSP, and nothing touches a position without a record, so an
  enabled `post.8` with no record should stay as it is across preset changes.
- The Parametric EQ (Stereo): model symbol 0x93f, block type 1 (as every EQ), parameters in physical units
  (Entry 3): LowFreq 20..495 Hz, LowQ, LowGain +-12 dB, MidFreq 125..8000, MidQ, MidGain, HighFreq 500..18000,
  HighQ, HighGain, LowCut 19.9..1000, HighCut 1000..20100, Level -60..+12 dB; defaults flat. A parameter is found
  by its Entry 3 name index (HighCut 0x40) with getParam on the modelSlot.

Built (`tools/hiddeneq_patch.py`): one hook at 0x280f93f2, the end of the DSP set-up (after every flow's set-up
and input/output set-up; the stock code there stores the context in the global 0x281a1708, which the hook keeps).
For flow 0 it makes those twelve calls on `fx.9` with the EQ, High Cut 1 kHz as a fixed and unmistakable test
setting, links `fx.9` into `post.8` and enables it. It stops at the first failure and keeps {'HEQ1', step, result}
at 0x29042000 for `memwin.py peek`. Image on d07ffeb3: `..._Combo_HiddenEQ1.hxf`, MD5 4b13f75b..., verified ALL OK.

**Image 1 on the unit**: booted; stopped at step 5 with -21 (`ERROR_NOT_FOUND`). The DSP host's create
(0x1000a048) walks the slot's allowed-model list (Entry 3 slot record words 5/6) and fails if the symbol isn't on
it. `HD2_AppFxHarnessMono`'s modelSlot allows 277 mono models only; `HD2_AppFxHarnessStereo` (0xc5a) allows 228
including the Parametric EQ (Stereo), and `fx.0..12` allow both harnesses (plus the single cab harness). The app
chooses the stereo harness for a model on its stereo list (0x280f8858). Image 2 uses it (MD5 996bc51d...).

**Image 2 on the unit (2026-12-05)**: all twelve calls succeeded; the user hears it (muffled) and it stays across
preset changes. The hidden EQ works.

Still open: whether a model can be created in `fx.9` (its slot accepts the harness like fx.0..8;
the model's memory comes from the block heap), whether a preset change leaves `post.8` alone as the code says,
and that `post.8` really runs in every layout.

**DSP budget**: the EQ always costs 252 units (175 with our rewrites), 3.4 % (2.3 %), but the app's DSP meter
doesn't know. A preset near 100 % could overrun. Stage 3 should lower the app's budget by the same amount.

## Not established

- (Since decoded: the App blob's layout and how `GlobalEQ.unbal` maps to the top-level program; see the section
  above. Not decoded: the meaning of the Stomp's switching members, member by member.)
- Whether the Stomp runs one EQ or two (outs and send), and what "off" costs at run time.
- How the Stomp's app binds the EQ into the slot and where it saves the 12 values. The Stomp's Entry 0 was searched
  for strings only.

## Settings stage: design (2026-12-05)

**User's choices**: extra rows on Global Settings > Ins/Outs (after Master Volume); all 12 Parametric values plus
an On/Off, as knobs on that page; On/Off on the page only (no switch); first boot: on and flat.

**How a Global Settings knob works** (stock 3.80): items are looked up per page as rows of three item numbers
(0x28087ccc; one list per page, rows per page at 0x280a3f00 = 2 3 2 2 4 1); an item has a global id (low half of
0x280a3b9c[item]), two label strings, a label style, ring min / max. Everything else goes through the global id:
range 0x280e99a0, display type 0x280e9964, get 0x280e98b8, step 0x280f71d0, set 0x280e98d4 (source 1 from the
knob), reset to default on a press 0x280e98f0, value text 0x280a7544 (ids <= 0x87 only).

**Where the values live: the unused DSP globals.** Global ids 150..164 are the "DSP globals": 15 records of 0x2c
bytes ({+4 type, +8 value, +0xc range, +0x1c App param handle}), filled at boot from App parameters by
0x280ea9fc, saved whole as one 15-element MessagePack array (0x280c6fcc kind 2, when the dirty flag is set), and
re-applied at boot by 0x280c744c (get + set, source 8). On the HX Effects only 157 (masterVolume) has an App
parameter; the other 14 symbols are -1. So 13 of them can hold the EQ values and the stock file code saves and
loads them. The stock setter would fail on them (it sends the value to the missing App parameter), so a hook takes
those ids first.

**Plan (one tool, applied after hiddeneq_patch):**

- 13 ids: 150..156 and 158..163 = On/Off, Low Freq, Low Q, Low Gain, Mid Freq, Mid Q, Mid Gain, High Freq, High Q,
  High Gain, Low Cut, High Cut, Level.
- Hooks (detours at the first instruction of each function, for those ids only; every other id runs the stock code):
  set (store type + value in the record, set the dirty flag, send it to the EQ: getParam(modelSlot, name) + set,
  On/Off as the harness's bypassMode 0 / 3); range (min / max / default from Entry 3's Parametric EQ, On/Off 0..1);
  display type (as the block's knobs: Hz, Q, dB, so the steps feel like the EQ block's); value text; reset to
  default.
- The EQ set-up hook (hiddeneq) keeps the slot and modelSlot handles and applies the 13 stored values, defaults if
  none (on, flat), instead of the fixed High Cut 1 kHz.
- Global Settings: 13 new items (the item tables have 36 entries and only 4 spares, so the tables are copied into
  the segment with 49 entries and their references repointed), the Ins/Outs list copied with 7 rows (2 stock + 5),
  Ins/Outs rows 2 -> 7.

**To check before building**: the loader of the DSP-globals file keeps every element (not only those with an App
parameter); the boot restore loop stops at the first failing set (so a hook failure would also skip Master
Volume); the record's range format; the block knobs' display types and their value text function.

**Revised (2026-12-05): the user asked for the HX Stomp's arrangement** (helixhelp.com "Global EQ": Menu >
Global EQ; bands Low Cut, Low, Mid, High, High Cut, each with its knobs; press to switch on/off; ACTION > Reset EQ),
and chose "Stomp layout on a page" over writing a new screen from scratch:

- A "Global EQ" entry in the HX Effects Menu (fsMenuView.c, footswitch driven: switch codes 0x0a.. go through the
  table at 0x28089eb4; several do nothing) that opens Global Settings at a seventh page, "Global EQ" (as E2's
  MODE + FS3 opens view 8 at a page and row).
- That page instead of Ins/Outs rows, one row per band: On/Off, Low Cut, High Cut | Low Freq, Low Q, Low Gain |
  Mid Freq, Mid Q, Mid Gain | High Freq, High Q, High Gain | Level, Reset EQ.
- The values, hooks and saving as above (13 unused DSP globals). Reset EQ sets all 13 to their defaults (on, flat).
- New for the page: the seventh page in every per-page table of fsGlobalsView (rows, item lists, page names /
  tabs), and the Menu entry. Not yet studied: how the Globals view draws its page tabs and names, and the Menu's
  free switch positions and its icons / labels.
- Globals view tables and their references (stock 3.80): rows/page 0x280a3f00 (read at 0x28088240, 0x28088bb8);
  per-page item lists 0x280a3c30 (Ins/Outs), 0x280a3c2c, 0x280a3c4c, 0x280a3c58, 0x280a3c44, 0x280a3c38, each
  referenced twice (0x28087ccc's pool 0x28087d24..38, the pointer table 0x280a3b84..98); 0x28087ccc maps page
  1..5 by tbb and anything else to Ins/Outs, so page 6 needs a hook there; item ids 0x280a3b9c (5 references),
  labels 0x280a3c60, style 0x280a3d80, ring max 0x280a3da4, ring min 0x280a3e34 (one each, 0x2808813c..54). Row
  navigation 0x28088ad6 / 0x28088af2 bounds by rows/page. On the unit (user, 2026-12-05): only FS4..FS6 select
  Global Settings pages, and no footswitch is free for a new page, so the Global EQ page is reached only from the
  Menu entry (none of the page switches is changed).

**Final placement (user, 2026-12-05): back to rows on Ins/Outs, straight after Master Volume's row** (no Menu
entry, no seventh page). Ins/Outs: row 1 Input Level, Output Level, Send/Retrn1; row 2 Send/Retrn2, Master Volume,
(empty, as now); then the EQ in the Stomp's band order: row 3 On/Off, Low Cut, High Cut; row 4 Low Freq, Low Q,
Low Gain; row 5 Mid Freq, Mid Q, Mid Gain; row 6 High Freq, High Q, High Gain; row 7 Level, Reset EQ. Ins/Outs
rows 2 -> 7; its item list moves to the segment; 14 new items (13 values + Reset EQ). The Menu and page notes above
are not needed.

**Built (2026-12-05): `tools/globaleq_settings_patch.py`** on d07ffeb3 -> `..._Combo_GlobalEQ.hxf`, MD5 2625c093...,
verified ALL OK; not flashed. Checked before building (stock 3.80):

- DSP global records at 0x2819eda4, 0x2c bytes: {+0 App symbol, +4 type, +8 value, +0xc 32-byte parameter info:
  +0x14 symbol, +0x18 type, +0x1c DSP handle, +0x20 min, +0x24 max, +0x28 default} (Master Volume's read live:
  0x1023, float 1.0, handle 0x2e, 0..1, default 1.0). The info is what 0x280ecc10 returns for a parameter.
- The file loader (0x280c71c0) stores every array element into the records by position, no App-parameter check;
  the writer saves {type, value} of all 15; the boot restore (0x280c744c) gets and sets 150..164 (source 8) and
  stops at the first failing set.
- Range 0x280e99a0 copies the record's info; display type 0x280e9964 is 1 for 150..203; a float then steps by the
  parameter's DSP display type (0x280f705c -> 0x280f6604), as a block knob does; a bool steps without it.
- Value text: 0x280f75b8(ctx, info, value, buffer, length, 1) is the block-value formatter (by display type); the
  context getter 0x280f9c00 reads 0x281a1708. The stock setter ends with 0x28107130(0, id, value).
- The inner setter 0x280e9234 is reached by the knob (via 0x280e98d4), by a knob press (0x280e98f0 with the
  record's default; return address 0x280e9941) and by the boot restore.

What it does: see the tool's header. The EQ (hidden, `fx.9` -> `post.8`, stereo harness) gets its 12 values and
On/Off from DSP globals 150..156 and 158..163 (164 = Reset EQ), five rows on Ins/Outs after Master Volume. Not
handled yet: a factory reset leaves the EQ values as they were (0x280ea9fc skips records without an App
parameter); HX Edit gets the stock change notice for these ids and may not know them.

**First flash (2025c093... -> correction: 2625c093..., 2026-12-05)**: froze on the first EQ screen. The boot
(0x280eaec0) clears the DSP-global records with a memset after the DSP set-up, then 0x280ea9fc, the file load
(0x280c7ad0) and the restore (0x280c74d0 -> 0x280c744c), so the infos must be (re)written at the restore loop's start;
and 0x280f75b8 never returns for an info type outside 1..3 (`b .` at 0x280f7640), so the value text must check the
type first. Both fixed in 5cf8894c... (also: the Global Settings factory reset at 0x28088898 runs 0x280ea9fc and the
restore, so it now passes through the same fill).

**Result (2026-12-05)**: on the unit, image 5cf8894c...: the five Ins/Outs screens show and read like the EQ block
(Hz / kHz / dB), the sound follows, On/Off and Reset EQ work, values are saved by the background save a few seconds
after a change. In every build.py build from then on.
