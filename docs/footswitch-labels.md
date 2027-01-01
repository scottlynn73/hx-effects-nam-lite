# Footswitch labels and LED colours

FS Label and FS LED Color sit beside a block's footswitch assignment. Edited labels use at most 16 printable
ASCII characters. Blank restores automatic names; Auto restores the model's LED colour. Names shown in the
signal chain and block editor use the active custom label, independently of Real names.

## Native fields

Each assignment is an entry in preset section `3 -> 8 -> [FS index 0..5]`:

| Field | Meaning |
| --- | --- |
| `11 -> 5` | Assignment's base label, preserved on read/build |
| `11 -> 6` | Base LED colour, independent of custom palette selection |
| `11 -> 7` | Assignment's enabled state |
| `12` | Momentary option |
| `13` | Custom-label enabled flag |
| `14` | Custom-label text |
| `15` | Custom-colour enabled flag |
| `16` | Custom-colour palette index |

`fsEntry` preserves the base label, custom text, flags and palette index for each imported block, knob controller
or command. Saved LED colour is retained while its saved enabled state matches the current assignment.
Unknown base labels are preserved without being inferred to be custom names.

`state.fsLabels` and `state.fsColors` store explicit switch-wide edits. An absent key preserves imported entries;
an empty label clears custom text and its flag, while colour 0 clears the custom-colour flag. New assignments
inherit the target switch's custom name and colour without replacing their own base labels or other entries.
`fsEntryFor()` supplies effective assignment metadata to native building, HLX export and Live Edit comparison.
Live Edit treats label/colour changes as structural and requires Apply to unit; runtime LED/on-off values are
excluded from its customization signature. Save/Open JSON retains both saved entries and explicit edits.

## Palette and HLX

Palette indices: 0 Auto, 1 White, 2 Red, 3 Dark Orange, 4 Light Orange, 5 Yellow, 6 Green, 7 Turquoise,
8 Blue, 9 Violet, 10 Pink, 11 Off. Off enables custom colour; Auto disables it. The UI swatch is a screen preview.

HX Edit stores block assignments under `tone.footswitch.dsp0.blockK`: `@fs_label`, optional `@fs_customlabel`,
optional `@fs_customcolor`, `@fs_ledcolor`, `@fs_index`, `@fs_enabled`, `@fs_momentary` and `@fs_primary`.
HLX export preserves per-assignment settings until that FS's label or colour is explicitly edited.
HLX import enables custom colour only for integer indices 1..11. Existing HLX limits for snapshot states and
controllers remain.

## Tests

From the repository root, run `node tools/preset-builder/test_labels.js`.
The offline checks cover native encoding, ASCII limits, shared assignments, unsaved-change detection,
JSON/HLX round-trips, Auto/Off, imported-label preservation, assignment inheritance and Live Edit comparisons.
