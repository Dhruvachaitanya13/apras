# Third-party material

## Included in this repository

| What | License |
| --- | --- |
| [Barlow](https://github.com/jpt/barlow) typeface | SIL Open Font License 1.1, in `src/apras/ui/fonts/OFL.txt` |
| [Lucide](https://lucide.dev) icons | ISC, in `src/apras/ui/icons/LICENSE` |
| Speech clips in `tests/fixtures` | Generated with [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0) |

## Downloaded by `sh start.sh setup`

| Model | Used for | License |
| --- | --- | --- |
| [Zipformer keyword spotter](https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models) | Wake word | Apache-2.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | End of speech | MIT |
| [Moonshine](https://github.com/moonshine-ai/moonshine), English | Transcription | MIT |
| [Supertonic](https://huggingface.co/Supertone/supertonic-2), packaged by sherpa-onnx | Apras's own voice | MIT for the code, OpenRAIL-M for the model |
| MediaPipe palm and hand models, from [OpenCV Zoo](https://github.com/opencv/opencv_zoo) | Hand tracking | Apache-2.0 |

## Online services

[Gemini API](https://ai.google.dev/gemini-api/terms) for answers. If you add them,
[Groq](https://groq.com/terms-of-use) and [Cerebras](https://cerebras.ai/privacy-policy) for answers too, and
[Higgsfield](https://higgsfield.ai/terms-of-use-agreement) for the voice Arthur. Their terms apply to what you
send and what they return. No recordings from any of them are included in this repository.

## Text recognition

Apple's Vision framework on macOS, which is part of the system. On Windows and Linux,
[Tesseract](https://github.com/tesseract-ocr/tesseract) (Apache-2.0) if you have installed it. It is not included here.

## Main libraries

[PySide6](https://doc.qt.io/qtforpython-6/) (LGPL-3.0), [httpx2](https://github.com/pydantic/httpx2)
(BSD-3-Clause), [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0),
[OpenCV](https://opencv.org) (Apache-2.0), [python-sounddevice](https://python-sounddevice.readthedocs.io) (MIT),
[python-soundfile](https://github.com/bastibe/python-soundfile) (BSD-3-Clause, with libsndfile under LGPL-2.1),
[pynput](https://github.com/moses-palmer/pynput) (LGPL-3.0, Windows and Linux),
[PyObjC](https://pyobjc.readthedocs.io) (MIT, macOS).
