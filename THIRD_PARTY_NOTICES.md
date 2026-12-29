# Third-party notices

Flugs is licensed under the Apache License 2.0 (see LICENSE). It includes or downloads the work of others, listed here with their licenses.
Flugs is an independent project. It is not affiliated with, sponsored or endorsed by any of them, or by the makers of any product it names. Product names are trademarks of their owners.

## Included in this repository

### Speaker model: WeSpeaker CAM++_LM
- File: `models/voice/voice.onnx`, unchanged apart from its name (`voxceleb_CAM++_LM.onnx`)
- By the WeSpeaker project: https://github.com/wenet-e2e/wespeaker
- Source: https://huggingface.co/Wespeaker/wespeaker-voxceleb-campplus-LM
- Trained on VoxCeleb: https://mm.kaist.ac.kr/datasets/voxceleb/
- License: Creative Commons Attribution 4.0 International, https://creativecommons.org/licenses/by/4.0/, as WeSpeaker's documentation states. Its model page is marked Apache License 2.0. Provided without warranties.

### Icon outlines: Material Icons
- In `icons.py`, used to recognize buttons on the screen
- By Google: https://github.com/google/material-design-icons
- License: Apache License 2.0, the same text as in LICENSE

### Icon outlines: Feather
- In `icons.py`, some redrawn as single paths
- https://github.com/feathericons/feather

The MIT License (MIT)

Copyright (c) 2013-2023 Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Downloaded when needed, not part of this repository

### Speech recognition: Parakeet TDT 0.6B v3
- By NVIDIA: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
- Converted to ONNX and reduced to 8 bits by istupakov: https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx
- License: Creative Commons Attribution 4.0 International, https://creativecommons.org/licenses/by/4.0/

### Spoken answers: Phonon 31M English, with the voice "Hadley"
- By Gradium: https://huggingface.co/gradium/phonon-31m-en and https://huggingface.co/gradium/phonon-voices
- Phonon builds on Pocket TTS and the Mimi codec, developed by Kyutai
- License: Apache License 2.0
- The voice is synthetic. Gradium asks that Phonon isn't used to impersonate a real person, to deceive listeners about who is speaking, or to clone a voice without the speaker's consent.

### Player for Phonon: ptts 0.10.2
- By Laurent Mazare, Gradium: https://github.com/gradium-ai/xn-ptts
- License: MIT or Apache License 2.0

## Python packages

Installed by pip from their makers, each under its own license:

| Package | License |
|---|---|
| PySide6-Essentials, shiboken6 (Qt for Python) | LGPL-3.0, GPL-2.0 or GPL-3.0 |
| comtypes, faster-whisper (with the Silero voice detector), keyring, mss, onnx-asr, onnxruntime, pytest, sounddevice | MIT |
| httpx | BSD-3-Clause |
| huggingface_hub | Apache-2.0 |
| numpy | BSD-3-Clause and others |
| pillow | MIT-CMU |

These bring further packages with licenses of their own. Among them, `av` contains FFmpeg, x264 and x265 (LGPL and GPL).

Flugs uses Qt through Qt for Python under the LGPL version 3: https://www.gnu.org/licenses/lgpl-3.0.html. You may replace the Qt files with your own build. Source: https://code.qt.io and https://download.qt.io
