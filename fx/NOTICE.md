# Notices for fx/

## LedFX (GPL version 3)

`fx/` derives from LedFX, which is licensed under the GNU General Public
License version 3.

- Upstream: LedFX, https://github.com/LedFx/LedFx (`LICENSE.txt`, GPL v3).
- Licence text: [LICENSE](LICENSE) in this directory. It is the same file as
  upstream's `LICENSE.txt`.
- Covered files: every file under `fx/` is offered under GPL version 3. Most are LedFx's, modified; the rest are this project's own, built on LedFx's effect classes.
- Deviations from upstream: listed in [VENDOR.md](VENDOR.md), under
  "Deviations from verbatim".
- The program as a whole is offered under GPL version 3. Files outside `fx/`
  are also available under the MIT licence (see the repository's
  [LICENSE](../LICENSE)).

## Other licences inside fx/

- `effects/math.py`: a BSD 3-clause block from SciPy, kept unchanged from the
  "Copied from scipy" note at line 34 to the "# End BSD-3 Licensed Code" marker
  at line 138. Its copyright line, as the file has it:
  `# Copyright (c) 2001-2002 Enthought, Inc. 2003-2022, SciPy Developers.`
- `effects/twinkle.py` and `effects/holiday_bulbs.py`: FastLED (MIT), the
  TwinkleFox example and the functions it names. The MIT notice is in each file.
