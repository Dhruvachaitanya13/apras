<h1 align="center">Apras</h1>

<p align="center">
  A desktop assistant that sees only the window you are using.<br>
  Free to run, private by design, written in Python.
</p>

<p align="center">
  <img src="docs/images/demo.gif" width="880" alt="Apras reads an email, types a reply, waits for approval, then sends it">
</p>

<p align="center">
  <a href="https://github.com/Dhruvachaitanya13/apras/actions/workflows/ci.yml"><img src="https://github.com/Dhruvachaitanya13/apras/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
</p>

Apras sits in the corner of your screen as a camera lens. Ask it something, by typing or by saying
"Hey Gemini", and it can look at the active window, answer, click, type, scroll, and look things up
in its own private browser.

The lens is the privacy indicator. **The iris is shut whenever Apras cannot see your screen**, and
opens only while it is looking or working from what it saw. Green corner marks show which window.

<p align="center">
  <img src="docs/images/lens-dark.png" width="820" alt="The lens at rest, listening, thinking, looking and waiting for approval">
</p>

<p align="center">
  <img src="docs/images/panel-looking-dark.png" width="270" alt="Apras explaining a build error and fixing it">
  <img src="docs/images/panel-listening-dark.png" width="270" alt="Apras listening, with the microphone level in the message bar">
  <img src="docs/images/panel-asking-light.png" width="270" alt="Apras in the light theme, asking before it presses Send">
</p>

Ask it to explain something, and a second lens moves to the words it is talking about while the rest of the
window goes dark.

<p align="center">
  <img src="docs/images/focus.gif" width="880" alt="A lease renewal letter goes dark. A lens moves from the term to the amounts, which are joined to the new total, then to the deadline and the cost of leaving early. At the end, three places stay lit with short notes">
</p>

Ask it to draw, and it opens a whiteboard you both can use.

<p align="center">
  <img src="docs/images/board.gif" width="880" alt="Apras draws a flow chart on a whiteboard, the user circles a step, and Apras adds a check after it">
</p>

## What it does

- **Understands the active window.** It takes one picture of that window, not the screen, and only
  when the question needs it.
- **Always has a model to ask.** One free key covers several models. When one is busy, slow or used up,
  the next takes over at once. [How that works](#models).
- **Answers in one round trip.** When a question is plainly about the screen, the picture goes with it.
  The time, sums and timers are answered on your computer, with no model at all.
- **Acts in context.** It clicks, types, scrolls and uses shortcuts in that window. On a Mac it also reads
  the window's buttons and fields, so it can press them directly and fill a whole form in one go. It
  waits while you use the mouse, and stops if you switch apps.
- **Points at what it means.** Explanations light up the exact words, in step with the voice, and every answer
  can show where it came from. [The focus lens](#the-focus-lens).
- **Shows as well as tells.** A whiteboard, markers on your window, charts, checklists, quizzes and timers.
  [See all of them](#more-than-answers).
- **Asks before anything that matters.** Sending, buying, deleting, saving and similar steps wait
  for your yes. The check reads the button's real label from the operating system.
- **Opens its own browser** for answers. Off the record, no downloads, no access to your files.
- **Listens for a wake word** and transcribes speech on your computer. You can change the phrase.
- **Talks like a person,** if you turn that on. It starts speaking while the reply is still being
  written, and listens for a follow-up afterwards. The voice runs on your computer, with no limits.
- **Scrolls with your hand.** Pinch to take hold of the page, move, let go. The camera video never
  leaves its process.
- **Remembers small things for this session** when you ask, and forgets them when it quits.

Every sensor is off until you turn it on.

## The focus lens

Ask in your own words, or type `/` to pick from a list. Everything here works on the window in front.

| | What it does | Try |
| --- | --- | --- |
| **Explain** | One sentence at a time, each with its words lit | `/explain`, "What does this mean?" |
| **Ask about a part** | Circle something, then ask. Only that piece is sent | `Ctrl+Alt+A` (`⌃⌥A` on a Mac), `/this` |
| **Point and ask** | Rest the mouse on something and ask out loud | "Hey Gemini, what's this?" |
| **What matters** | Marks the few lines worth reading, and says why | `/important` |
| **Connections** | Draws lines from parts to what they lead to, such as rows to a total | `/connect` |
| **Problems** | Marks typos, sums that do not add up and risky terms | `/problems` |
| **Before you send** | Reads your message for what you left out, got wrong or said too sharply | `/draft` |
| **Walk me through it** | Shows one step, waits until you have done it, then shows the next. It never clicks for you | `/guide add a filter` |
| **Translate in place** | Lays each translation beside the original, or over it where there is no room | `/translate Spanish` |
| **Quiz yourself** | Covers the key facts, asks, and uncovers them one by one | `/cover` |
| **Hard words** | Puts a plain meaning next to jargon | `/terms` |
| **Tour** | Shows you around an app that is new to you | `/tour` |
| **Find** \* | Lights up every match in view, in pictures too | `/find refund` |
| **Read to me** \* | Reads the window aloud and goes on when you scroll | `/read` |
| **What changed** \* | Compares the window with one you kept, or with the last time Apras looked | `/keep`, then `/changed` |

\* These run on your computer. Nothing is sent, and they work without a key.

<p align="center">
  <img src="docs/images/focus-translate.png" width="410" alt="A German notice with an English translation beside each line">
  <img src="docs/images/focus-quiz.png" width="410" alt="A letter with three facts covered, and the question: what does it cost to leave early?">
</p>

- **The words are found on your computer.** A model says which words it means, and Apras looks for them with text
  recognition. A model's own guess at a position is often off.
- **It says when it is not sure.** A dashed ring and "About here" mean that the exact words were not found.
- **It stays with its words.** Scroll or move the window, and the light follows. If they go out of view, it says so.
- **Every answer can show its source.** Sentences that rest on the window end in a small ring. Click one.
- **The window stays yours.** Clicks go through the dark. `←` and `→` step, `Esc` closes.

On a Mac, text recognition is built in. On Windows and Linux, install
[Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) for it. Without it, places are approximate.

## More than answers

Ask in your own words, or type `/` in the message box to pick from a list.

| | What it does | Try |
| --- | --- | --- |
| **Whiteboard** | Draws flow charts, architecture, mind maps and grouped notes. Move, edit, connect, draw by hand, undo. Apras reads your changes and builds on them | `/board how a login works` |
| **Show me where** | Puts numbered markers on your window, without clicking anything | "Where do I turn off notifications?" |
| **Charts** | Turns numbers on your screen into a bar or line chart. Hover for exact values | `/chart` |
| **Checklists** | Turns a page or a plan into steps you tick off | `/checklist` |
| **Quizzes** | Tests you on what you are reading, explains each answer, and goes over the ones you missed | `/quiz` |
| **Timers** | Counts down with a chime, a notification and, if you like, a voice | `/timer 10m tea` |
| **Keep and compare** | Holds on to one window, so that a model can tell you how another differs | `/keep old price`, then `/compare` |
| **Contrast checker** | Measures text and background colours from the pixels, scores them against WCAG 2.2, and gives a shade that passes | `/contrast` |
| **Calculator** | Works sums out exactly, in place of a model's guess | `/calc (1240.50 + 99) * 8%` |
| **Dictation** | Types what you say into the app in front. Runs on your computer | `/dictate`, and "Stop dictation" to end |
| **Your own shortcuts** | Saves a request you use often under a name | Settings > Shortcuts |

<p align="center">
  <img src="docs/images/panel-chart-dark.png" width="270" alt="A line chart of weekly signups in the conversation">
  <img src="docs/images/panel-quiz-light.png" width="270" alt="A quiz card in the light theme, with the right answer explained">
  <img src="docs/images/panel-shortcuts-dark.png" width="270" alt="The list that opens when you type a slash">
</p>
<p align="center">
  <img src="docs/images/markers.png" width="720" alt="Numbered markers on a mail window: open the reply, write it here, send it">
</p>

On the whiteboard, double-click to add a note or change text. `V` moves, `P` draws, `N` adds a note, `B` a box,
`T` text, `A` an arrow and `E` erases. Hold Space to pan, pinch or use `Ctrl` (`⌘` on a Mac) and the wheel to zoom, and press `0`
to see everything.

## Set up

You need macOS 14 or later, Windows 10 or later, or Linux with X11.

**1. Get the code**

```bash
git clone https://github.com/Dhruvachaitanya13/apras.git
cd apras
```

**2. Add your free key and download the local models (222 MB)**

```bash
sh start.sh setup
```

The first time, this also gets Python 3.13 and everything Apras needs, with [uv](https://docs.astral.sh/uv/). They are kept
in Apras's own folder, outside this one, so a newer copy of the code does not need them again.

**3. Check permissions, microphone and models**

```bash
sh start.sh doctor
```

`doctor` starts the interface once and takes one picture of the window in front, to prove both work. The
picture is measured and thrown away. It is never saved or sent.

**4. Start Apras**

```bash
sh start.sh
```

That last line is all you need from then on. The first start is the slowest, because your system checks every new file.

<details>
<summary>On Windows, or with your own Python</summary>

With Python 3.11, 3.12 or 3.13:

```bash
python -m venv venv
source venv/bin/activate
pip install -e .
python main.py setup
```

After that, `python main.py doctor` checks it and `python main.py` starts it.

On Windows, activate with `venv\Scripts\activate`. On a Mac, call the folder `venv` and not `.venv`: macOS hides what is inside
dot-folders on the Desktop and in Documents, and Python and Qt then skip files they need.

</details>

### The key

Apras needs one key, and it is free: [aistudio.google.com/apikey](https://aistudio.google.com/apikey). It takes a
Google account and no card. Apras looks for it in this order:

1. The `GEMINI_API_KEY` environment variable.
2. A `.env` file in the project folder. Copy `.env.example` to `.env` and paste the key in.
3. Your system keychain. `sh start.sh setup` and the app's first screen both save it there.

> [!IMPORTANT]
> With a **free** Google key, Google may use what you send to improve its products, and human
> reviewers may read it. Google's terms say not to send sensitive or personal information to unpaid
> services. A key from a project with billing turned on is not used that way. For anything private, use
> such a key, or [a model on your own computer](#models).
> [Gemini API terms](https://ai.google.dev/gemini-api/terms)

### Models

Every model on a free key has its own small allowance, and any of them can be busy or down. So Apras does not
depend on one. It asks the quickest, and moves on by itself:

| Asked in this order | Free allowance, about | Good at |
| --- | --- | --- |
| Gemini 3.5 Flash-Lite | 500 a day, 15 a minute | Quick answers and most tasks |
| Gemini 3.1 Flash-Lite | 500 a day, 15 a minute | The same, when the first is used up |
| Gemma 4 | 14,400 a day, 30 a minute | A backup that rarely runs out |
| Gemini Helium, 3.8 Flash | 20 a day each | Tasks that the quick ones get stuck on |
| Gemini 4 Hydrogen | 20 a day | The last resort. It can be very slow with pictures |

These are the limits people saw in Google AI Studio in December 2026. Google does not publish them and may change
them. [Yours are here](https://aistudio.google.com/rate-limit). Apras learns the real ones from Google's answers.

- **A model that fails** is left alone for as long as it asked, and the next one answers.
- **A model that says nothing for about a second and a half** gets company. The next one is asked too, and whichever starts
  first is used.
- **A model that is slow at pictures** is asked later when there is one, and still first for plain questions.
- **When a step has no effect twice,** a stronger model takes over the task.
- **You always see why it is waiting,** and every request ends in an answer or a reason.

You can add more in Settings > Models. None of these is needed:

| | Cost | What it adds |
| --- | --- | --- |
| [Groq](https://console.groq.com/keys) | Free, no card. 100 requests a day | Another company's servers, for when Google's are down. By default Groq does not keep what you send |
| A model on your computer, with [Ollama](https://ollama.com) | Free, no limits | Works offline, and nothing leaves your computer. Slower: expect several seconds. `ollama pull qwen3.5:4b` |
| [Cerebras](https://cloud.cerebras.ai) | Paid after a $5 trial, needs a card | The fastest of all, with no daily limit |

To keep everything on your computer, choose "Only the model on this computer". Apras then never asks an online
one, not even when the local one fails.

### Voices

Turn on spoken replies with the speaker button in the message bar, and choose a voice in Settings > Voice.

| Voice | Needs | Your reply's text goes to |
| --- | --- | --- |
| Apras's own, ten to choose from (default) | An 85 MB download, once | Nowhere |
| Gemini | A Google key. A free one allows about ten sentences a day | Google |
| Arthur, by Higgsfield | A paid [Higgsfield](https://higgsfield.ai) plan and its command line tool | Higgsfield |
| The voices that came with your computer | Nothing | Nowhere |

To use Arthur, install the [Higgsfield command line tool](https://github.com/higgsfield-ai/cli) and sign in
once. Apras never sees that sign-in. On a Mac:

```bash
brew install higgsfield-ai/tap/higgsfield
higgsfield auth login
```

If an online voice fails, Apras says so and carries on with one on your computer.

### macOS permissions

macOS grants these to the app that starts Python, usually Terminal, iTerm or VS Code. Turn them on in
System Settings > Privacy & Security, then restart that app.

| Permission | Needed for |
| --- | --- |
| Screen & System Audio Recording | Seeing the active window |
| Accessibility | Clicking, typing, and checking what a button really is |
| Microphone | Voice, only if you turn it on |
| Camera | Hand scrolling, only if you turn it on |

### Linux packages

```bash
sudo apt install libportaudio2 libxcb-cursor0 tesseract-ocr
```

Wayland is not supported, because it does not let an app see or control a single window.

## Use it

| To | Do this |
| --- | --- |
| See everything it can do | Type `/`, or press the `/` button at the top of the panel |
| Open or close Apras | Click the lens, or press `Ctrl+Alt+Space` (`⌃⌥Space` on a Mac) |
| Ask by voice | Say "Hey Gemini", or press the microphone button |
| Take over for a moment | Move the mouse. Apras waits until you let go, looks again, then goes on |
| Stop a task, or a spoken reply | Press `Esc`, the stop button, the lens, or say "Hey Gemini" |
| Ask about one part of the window | Press the lasso at the top of the panel, or `Ctrl+Alt+A` (`⌃⌥A` on a Mac) |
| See where part of an answer came from | Click the sentence |
| Keep Apras from looking until it needs to | Click the app's name in the message bar |
| Open the whiteboard | Press the board button at the top of the panel |
| Scroll by hand | Pinch thumb and finger, move up or down, let go. Move fast to fling |
| See or clear what it remembers | Click the note icon |
| Turn off the microphone, camera and actions | Right-click the lens, then Pause |

Things to try: "What does this error mean?", "Summarize this page", "Reply that 6:30 works",
"Look up the opening hours", "Remember that the project code name is Bluebird".

## Privacy and safety

| | |
| --- | --- |
| **Sent to the model that answers** | Your message, the active app's name, the time, and the active window when a question or task needs it. That is Google, unless you add another. With a model on your computer, nothing is sent |
| **Never sent** | Audio, camera video, other windows, files, your keystrokes |
| **Saved on disk** | Your preferences and shortcuts, the local models, and a voice's stock phrases ("Sure, one sec"). A whiteboard only when you press Save |
| **Storage by Google** | Every request sets `store: false`, so the exchange is not kept for later retrieval |

The microphone and camera each run in a separate process that turns off its own network access and
file writing before opening the device. Password managers are never captured. Password fields and card
numbers are never typed.

These are enforced in code and covered by tests that watch a whole task for file writes and network
connections. [PRIVACY.md](docs/PRIVACY.md) has the details, including the limits.

## How it works

```mermaid
flowchart LR
    subgraph main[Main process]
        UI[Lens and panel]
        A[Agent]
        G{{Action guard}}
        D[Active window]
        B[Private browser]
    end
    E[Ears process<br/>no network, no files] -- text --> UI
    H[Hands process<br/>no network, no files] -- 21 points --> UI
    UI --> A
    A <-- one window, when needed --> R{{Router}}
    R --> M1[(Flash-Lite)]
    R -. busy, slow or used up .-> M2[(Next model)]
    A --> G
    G -- allowed --> D
    G -- needs a yes --> UI
    A --> B
```

The model proposes steps, and the router decides which model that is. The guard checks each step against
rules written in code, then the executor confirms the same app is still in front before it runs.
[ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the parts and the choices behind them.

## Speed

An assistant feels slow when it waits for something that is not coming. These are the same bad days with both
versions, against a local stand-in for Google's servers:

| What goes wrong | 0.3 | 0.4 |
| --- | --- | --- |
| The model is used up for today | Still waiting after 45 s | Answered after 0.06 s |
| Too many requests this minute | Still waiting after 45 s | Answered after 0.05 s |
| The server is overloaded | An error after 6.2 s | Answered after 0.05 s |
| The server says nothing | Answered after 30 s | Answered after 1.6 s |
| The connection drops | An error at once | Answered after 0.02 s |

They show how quickly Apras moves on. The model's own time comes on top. To see that for your key and connection,
one line per model:

```bash
sh start.sh speed
```

Under each answer, Apras also shows which model wrote it and how soon it started.

## Settings

Everything is in the app's settings window. They are stored in a small `settings.toml`:

- macOS: `~/Library/Application Support/Apras/`
- Windows: `%LOCALAPPDATA%\Apras\`
- Linux: `~/.config/Apras/`

## Develop

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy
pytest
python tools/render_images.py && python tools/render_focus.py
```

The last line redraws the images in this README from the real interface. On Linux, `xvfb-run -a pytest`
also runs the tests that use real windows. Model tests talk HTTP to a local server, so they need no key.

### What has been tested

| Part | How |
| --- | --- |
| Agent and guard | Automated |
| Switching between models | Automated, over HTTP: limits, overload, silence, dropped and broken answers, no connection. 1,560 random requests with about four in ten answers failing: every one ended, and none got stuck |
| Requests to Google | The same as Google's own library sends: 48 combinations of model, tools and history, compared field by field |
| Finding words | Against a textbook edit distance on 150 misspelled quotes, and with real text recognition (Tesseract) on drawn pages |
| Focus lens | Automated: in step with the voice, scrolling, moving, switching apps, circling, guides, quizzes and translations. Also run on Linux against real windows, with scripted mouse and keyboard input and real text recognition |
| Focus lens on macOS | On GitHub's Macs at every change: Apple's text recognition on a drawn page, and the lens, caption and panel as real windows that float over other apps and let clicks through. Not yet with a real app behind them, because those Macs give no screen recording permission |
| Live models | On one Mac with a free key, December 31, 2026: the first word after 0.5 s for a question, and after 0.6 s with a picture from the quickest model. One try each, so expect it to vary |
| Whole app on Linux/X11 | Automated: real windows, clicks, typing, scrolling, approval |
| Wake word | 166 of 168 caught, 2 false alarms, in 26 minutes of synthetic speech with pauses and near misses |
| Whiteboard | Drawn on, dragged, edited and undone in the real window. Layout checked on 240 random diagrams: nothing overlapped |
| Dictation | The real speech model on recorded clips, typed into a stand-in app |
| Hand tracking | Joints compared with OpenCV's reference code on still photos, plus a pinch-scroll clip |
| Voices | Apras's own voice makes 5 seconds of speech in about 0.3 s on a two-core server, and the speech model transcribed it back correctly. Online voices are tested against stand-ins |
| macOS and Windows | The automated tests run on both at every change. Reading and controlling other apps on macOS is tested against stand-ins for Apple's frameworks. On Windows it is only checked to load |

The wake word figures come from generated voices, not people in a real room.

## Troubleshooting

- **It feels slow.** Run `sh start.sh speed` to see how each model does for you. If one is quicker than the
  first in the list, choose it in Settings > Models.
- **It says today's free requests are used up.** Add a free Groq key or a model on your computer in
  Settings > Models, or wait for the time it names.
- **It says macOS has not allowed something.** Turn it on for the app that runs Python, then quit and
  reopen that app. `sh start.sh doctor` shows what is missing.
- **`Could not find the Qt platform plugin "cocoa"`.** macOS has hidden Qt's files. Apras clears this at
  every start. If you still see it, run `chflags -R nohidden` on your environment folder.
- **It cannot read a button's label.** Some apps publish no accessibility labels. Apras then relies on
  the model's own description, so choose "Every click and key" in Settings if you want to approve each step.
- **The wake word fires too often, or not enough.** Change Sensitivity in Settings.
- **The shortcut does nothing.** Another app may own it. Pick a different one in Settings.

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the ground rules, and
[SECURITY.md](SECURITY.md) explains how to report a way around the guard privately.

## License

[MIT](LICENSE). Models, fonts and icons keep their own licenses, listed in
[THIRD_PARTY.md](THIRD_PARTY.md). Apras is not affiliated with any of the services it can use.
