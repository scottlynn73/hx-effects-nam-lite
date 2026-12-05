# patch.json (nocaseguy's DSP rewrites)

`patch.json` is [nocaseguy](https://github.com/nocaseguy)'s patch list of bit-exact DSP rewrites for the HX Stomp
3.80.0, from [hx-stomp-nam-lite](https://github.com/nocaseguy/hx-stomp-nam-lite) (branch `dsp-opt-patch-list`,
`tools/dsp_opt/patch.json`), GPL-3.0-or-later like this repo, copied unchanged. Per group it holds the stock range,
a SHA-256 of the stock code there and the values his rewrite sets: no Line 6 code.

`build.py` reads it in every build: `tools/dsp_opt_port.py` / `tools/dsp_opt_apply.py` port the rewrites to the
HX Effects' memory layout and check them, then `tools/fair_costs.py` lowers the DSP charges of the blocks they make
lighter. `--dsp-opt PATH` reads another copy instead.
