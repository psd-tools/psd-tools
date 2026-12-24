---
name: photoshop-fixtures
description: Author a PSD test fixture in the local Photoshop so its expected pixels are Photoshop's own render. Use when a rendering rule (an effect, blend or mask) needs ground truth, or to regenerate an existing fixture.
---

# Photoshop fixtures

A psd-tools-written fixture only proves psd-tools agrees with itself. A file authored in
Photoshop carries Photoshop's own composite, so `psd.topil()` is the expectation and
`psd.composite(force=True)` is what is under test.

Authoring needs a licensed Photoshop on macOS or Windows. CI never does: the committed PSDs are the
test inputs, and `tests/tools/photoshop/` runs without Photoshop.

## Run

```bash
uv run python -m tools.photoshop.author tools/photoshop/specs/NAME.json --out ~/some-dir
```

Writes `NAME.psd`, reads it back with psd-tools and fails on any departure from the spec.
Copy the result into `tests/psd_files/`. Output is not byte-identical between runs
(Photoshop embeds timestamps); compare composites. A newer Photoshop can render a blend
mode a level differently, so compare against the version the spec records.

Use an `--out` under `$HOME`: saves under `/private/tmp` have failed.
`--check` resolves the spec and prints its layout without Photoshop; `--install SUBDIR` also
copies the verified PSD into `tests/psd_files/SUBDIR`.

On Windows the runner reads `Photoshop.exe` from the registry `App Paths` key, starts it
if no process of that exact image name runs, and sends the script through COM
(`Photoshop.Application.DoJavaScript`) from the in-box PowerShell: no extra Python
package. A cold start waits up to three minutes for the COM server. `--app` takes the
path of a `Photoshop.exe` instead of an AppleScript name.

## Spec

One JSON file per fixture: a grid of `cases`, one layer each. See
`tools/photoshop/specs/drop-shadow-opacity.json` and `tools/photoshop/spec.py`.

- `cell` and `columns` set the grid; layers are centred in their cell.
- A group case has `children` (each a layer with an `offset` from the group's `origin`
  in its cell, bottom to top), a `blend_mode` of `normal` or `passThrough`, `opacity`
  and its own `drop_shadow`. A child's shadow is applied before it joins the group.
- A case is a hard-edged `rect` by default. `shape: "ellipse"` inscribes a polygon
  in `size`, `feather` softens the edge (radius in px) and `alpha` lays paint
  down at that percent. `fill` and `opacity` are the layer's own.
- A layer case takes any of the effects, set in one pass: `drop_shadow`, `gradient_overlay` (the gradient keys of a stroke, plus `mode`, `opacity` and `offset`, `[x, y]` in percent of the box), `outer_glow` (`technique` `softer` or
  `precise`, `spread`, `size`, `range`; jitter 0 and no anti-aliasing are fixed) or
  `stroke` (`position` `outside`, `inside` or `center`, `size`, `mode`, `opacity`;
  `fill` `color`, `gradient` or `pattern`). A gradient stroke takes two or more `gradient_colors`, `gradient_locations` (0-100, evenly spaced if left out),
  `gradient_style`, `gradient_method` (`classic`, `perceptual`, `linear` or `smooth`; left out, Photoshop
  writes `classic`), `gradient_smoothness` (0-100), `angle`, `scale`, `reverse` and `align`; a pattern stroke takes a `pattern`
  preset name (see `PATTERNS`), `scale` and `align`. `pattern_overlay` takes `mode`,
  `opacity`, a `pattern` preset name, `scale` (1-400), `angle` (-180 to 180), `align`
  (Photoshop's link with layer, stored as `Algn`) and `phase` `[x, y]`. A group takes only a drop shadow; a twin leaves out one effect, so it takes one.
- `twin: true` on a layer case adds `<name>-off`: the same geometry with the effect left
  out, in the next cell. It needs an effect, a plain-colour backdrop and a free cell to
  the right in its row; groups and group children take none. `pair.Pair.load(psd, resolved,
  name)` returns the two cells (`on`, `off`), the raw pixel-alpha `matte` and the effect.
- `backdrop` is a colour or stripes: `base` plus `x` / `y` objects that step one channel
  through `levels` values, `width` px a band. `null` leaves the document transparent,
  with no background layer (a twin needs a colour).
- `canvas: [w, h]` sets the canvas size; it must cover the `columns` x `cell` grid. A
  top-level layer's `position: [x, y]` is its top-left within its cell, replacing
  centring (the layer and its effects must still fit the cell). `empty: true` is a
  layer with no pixels, taking only `name`, `opacity` and `fill`; not a group child.
- `translate: [dx, dy]` moves a layer after its effects are applied, as a user would, so
  a linked pattern follows and its reference point is no longer zero. The layer is drawn
  at `rect - translate` and ends in `rect`; both must fit the cell, the drawn one with
  its feather margin. A twin or a group child takes none.
- Unknown keys are an error, so a typo cannot silently do nothing.
- Set `photoshop_version` to the version authored with (printed by the runner); a
  mismatch only warns.
- Defaults live in `DROP_SHADOW_DEFAULTS`, `OUTER_GLOW_DEFAULTS`, `STROKE_DEFAULTS`, `GRADIENT_OVERLAY_DEFAULTS` and `PATTERN_OVERLAY_DEFAULTS` in `effects.py`. Name every parameter the fixture is about.

A new effect is one `Effect` entry in `effects.py`, a `jsx/effects/<effect>.jsx` that
registers `APPLY.<key>`, and its readback in `verify.CHECKERS`.

## Fixture design

- One cell per case. An effect spills into its neighbours, so the margin must exceed layer
  size plus distance plus blur; the spec checks this.
- Make candidate answers different colours. A white backdrop cannot tell "knocked out to
  transparency" from "composited onto white".
- To fit a rule, author twin cells (effect on and off, same geometry), solve a per-pixel
  factor from a channel the effect leaves untouched, and bin it by the input.
  `tools/photoshop/fit.py` has both steps: `solve_factor` and `bin_by_input`, whose
  per-bin `spread` is near zero when the input alone determines the factor.
  `fit.fit(pair, candidates)` ranks named inputs from `candidates.py` (`Distance`,
  `Gaussian`, `Box`, `Intermediate`) and returns each transfer curve and its 8-bit error;
  `python -m tools.photoshop.fit SPEC PSD CASE --candidate gaussian:sigma=4:12:0.25` runs
  it from the shell (`--png` plots the best curve).
  `residual.residual_vs_renderer(pair, psd)` composites with `force=True` and returns the
  per-pixel error in levels against Photoshop's cell; a fit is done when its mean drops
  (`python -m tools.photoshop.residual SPEC PSD CASE --png error.png`).
- Fit against the renderer's own intermediate (its shape, its matte), not the final
  composite alone.
- A fixture with hard integer edges cannot tell fractional-edge fixes apart; add a soft one.

## Pitfalls

- **Read it back.** Several `set` forms raise nothing and store nothing. `verify.py` is the
  only check that a parameter landed.
- **No variable named `name` at the top level.** It is a read-only global ("Adobe
  Photoshop"), the assignment is dropped and every layer gets that name. The runner wraps
  the source in a function.
- **Localized Photoshop.** The background layer is named in the UI language ("背景"), so
  `verify.py` takes the bottom-most layer as the backdrop instead of matching "Background"
  (none when the spec's backdrop is `null`).
- **ES3 only** in `jsx/`: no `JSON`, `let`/`const`, `map`/`forEach`/`indexOf` or trailing
  commas. A test scans for them.
- **macOS:** the app name in the AppleScript must be a literal naming the installed year
  (`Adobe Photoshop 2027`); a wrong year fails with a bogus -2741 syntax error. The
  runner picks the newest installed.
- Open documents make a stray `app.open()` or `activeDocument` pick the wrong file, so
  the build refuses to start while any is open (close them yourself: nothing is saved)
  and closes only its own document. It sets `displayDialogs` to NO and restores it.
- `colorSamplers` caps at 10 live samplers; `.remove()` each after reading.
- `saveAs` with `PNGSaveOptions` fails from ExtendScript. Save a PSD instead.
- A drop shadow's layer `opacity` and `fillOpacity` are plain DOM properties; set them
  after the effect.
- Photoshop normalises descriptors to the document mode, so a cross-mode fill colour cannot
  be authored.
