# Changelog

This project follows [Semantic Versioning](https://semver.org).

## 0.5.3 (2026-12-31)

- macOS: on a screen that is not Retina, such as most external monitors, the window filled only a corner of its picture.
  Apras then pointed and clicked in the wrong place. Found by running it against another app on a real Mac, which now
  happens at every change.

## 0.5.2 (2026-12-31)

Found by running every test on Linux, Windows and macOS.

- The focus lens no longer lights a word from the line above when a letter of the quoted text was misread.
- Words of one short line that Tesseract reports separately are lit as one place.
- Linux: Apras opens without the libraries for the system voice, and says so when there is no sound server.
- Windows: a model that answers at once is no longer treated as one that was never timed.

## 0.5.1 (2026-12-31)

- `sh start.sh` installs what is missing and starts Apras, from any folder. Its environment is kept outside the project
  folder, so replacing the folder with a newer version no longer breaks it.

## 0.5.0 (2026-12-31)

Apras now points at what it is talking about.

### Added

- **The focus lens.** Ask for an explanation and the window goes dark, while a lens moves to the exact words each sentence
  is about, in step with the voice. Go back, pause, or ask about the place that is lit.
- **Answers that show their source.** Sentences that rest on the window end in a small ring. Click one to see where it
  came from.
- **Ask about a part.** Circle anything with `Ctrl+Alt+A`, `/this` or the lasso. Only that piece is sent. Or rest the mouse
  on something and say "what's this?"
- **Marks on the window:** what matters, problems, hard words, and lines between things that belong together.
- **Before you send:** checks the message you have written.
- **Guides** that show one step, wait until you have done it, and then show the next.
- **Translations in place,** and **a quiz that covers the key facts.**
- **A tour** of an app that is new to you.
- **Find, read to me, and what changed,** on your computer and without a model.

### Changed

- "Explain this", "What matters here?" and similar questions open the lens by themselves. Other questions are answered in
  the panel, as before.
- `point_at` can name words, so markers land on them.
- On a Mac, windows are captured more sharply, so that small text can be read.
- If a voice fails part way, the next one goes on sentence by sentence.

### Fixed

- Several global shortcuts can be used side by side on a Mac, and a shortcut is free again as soon as Apras lets go.

### Upgrading

There is one new dependency on a Mac, for text recognition: run `pip install -e .` once.

## 0.4.1 (2026-12-31)

Tuned after the first measurements with a real key.

- Questions about the screen go to the model that is quickest with pictures. Apras learns which one that is.
- A second model is asked after 1.6 seconds of silence instead of 2.4.
- Gemini 4 Hydrogen is only asked last, because it can take 40 seconds to read a picture.
- `python main.py speed` tells a limit apart from an overloaded server.

## 0.4.0 (2026-12-31)

Apras no longer depends on one model. It is free to run, and it no longer hangs.

### Fixed

- **Apras could wait for hours without saying so.** A free key allows about 20 requests a day on the model that was
  the default. After that, Google's client library slept for as long as the server told it to. Apras now moves to
  another model at once.
- Stop works at once, even while a model is not answering.
- Connections that died while the computer slept are replaced before they are used.
- An empty or half-finished answer no longer looks like the end of a task.
- Two rare crashes, one of them when dictation ended. Interface objects could be deleted from a background thread.
- Hearing starts again by itself after a crash, and picks up a microphone that was unplugged.
- A step that changes nothing is no longer repeated until the steps run out.

### Added

- **Several models, one free key.** The quickest is asked first, and the next takes over when one is busy, slow or
  used up. A task that gets stuck goes to a stronger model.
- **Groq and Cerebras keys,** and **models on your own computer** through Ollama, on their own if you like.
- **A voice that runs on your computer,** with ten to choose from and no limits. It is the new default.
- Instant answers for the time, the date, sums and timers, without a model.
- Try again and Open settings buttons next to an error.
- Which model answered, and how soon, under each answer.
- `python main.py speed` times every model you have a key for.

### Changed

- Apras waits while you use the mouse, then goes on. It used to give up.
- If a step opens another app, Apras asks and can go on there.
- Requests are up to three times smaller, and finished ones are shortened, so long conversations stay quick.
- The end of a spoken question is noticed about 0.4 seconds sooner when it sounds complete.
- Google's client library is gone. Apras talks to each service directly.
- Settings with the old default model or the old default voice move to the new ones.

## 0.3.0 (2026-12-31)

### Added

- **Whiteboard.** Apras draws flow charts, architecture, mind maps and grouped notes, and arranges them so that
  nothing overlaps. You can move, edit, connect, colour, draw by hand and undo. It reads your changes before it
  adds to them. Copy the board as a picture, or save it as PNG or SVG.
- **Show me where.** Numbered markers on your window show where to click. They follow the window and let every
  click through.
- **Charts, checklists and quizzes** in the conversation.
- **Timers and reminders** with a chime and a notification.
- **Keep and compare.** Hold on to up to four windows, in memory, and compare them with what is open now.
- **Contrast checker.** Text and background colours measured from the pixels and scored against WCAG 2.2.
- **Calculator.** Sums are worked out exactly on your computer.
- **Dictation** into any app, transcribed on your computer.
- **`/` shortcuts,** including your own.

### Changed

- With the whiteboard in front, "this" means the whiteboard, and the window behind it is not sent.
- Quitting offers to save a whiteboard that would be lost.

## 0.2.0 (2026-12-31)

### Faster

- A question about the screen now takes the active window with it, so it is answered in one round trip.
- One connection to Gemini is opened ahead of time and shared by every question.
- Thinking adapts to the request: near zero for a plain question, a little for a task.
- Web pages are read in the same step that opens them.
- Waits after an action end when the window stops changing.
- `python main.py speed` times each part of an answer.

### Added

- On macOS, Apras reads the active window's buttons and fields. It can press them directly, fill in a form in
  one go, and read text that is scrolled out of view.
- Natural voices from Gemini, and Arthur from Higgsfield. Speech starts while the reply is still being written.
- After a spoken question, Apras listens for a follow-up.
- Suggestions that fit the app in front, with its icon on macOS.
- Copy and Read aloud under every answer.

### Changed

- The panel is as tall as what it holds, and its controls sit in the message bar.
- Finished steps fold into one line.
- Settings are split into pages.
- The lens takes about a fifth of the processor time it did while Gemini is thinking.

### Fixed

- Qt could not find its plugins when the environment was in a dot-folder on a Mac's Desktop.

## 0.1.0 (2026-12-31)

First version.
