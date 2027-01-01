# Privacy and safety

What Apras can see, where it goes, and what stops it from doing something you did not want.

## What leaves your computer

Each request goes to one model. Which one is up to you:

| You have added | Requests go to |
| --- | --- |
| A Google key | Google |
| A Groq or Cerebras key as well | Google, Groq or Cerebras: whichever answers first or is available |
| A model on this computer as well | The same, and that model when the others cannot answer |
| "Only the model on this computer" | Nobody. If it fails, Apras says so and asks no one else |

When a model stays silent for about a second and a half, Apras sends the same request to the next one in line, so two or
three services can receive it. With only a Google key, those are all Google's.

| Data | When | Where |
| --- | --- | --- |
| Your message, typed or transcribed | Every request, except the time, sums and timers | The model that is asked, over TLS |
| The active app's name, the date and time | Every request | The model |
| A picture of the active window | With a question that is plainly about the screen, when the model asks to look, and after each action | The model |
| Only the part you circled | When you circle something and ask about it. The rest of the window is not sent | The model |
| Where your mouse is in the window | When you ask out loud about "this", or mention your mouse | The model |
| What you did in a guided step: clicked, typed, pressed Next, or your question | While Apras walks you through something, with a new picture of the window | The model |
| Names and values of that window's buttons and fields (macOS) | With a picture, when there is something to do or to find. Password values are left out | The model |
| All text in the active window (macOS) | When the model asks to read a long page | The model |
| What is on the whiteboard | When the model reads it, usually because you asked for a change | The model |
| A picture of a window you asked Apras to keep | When the model compares it with another | The model |
| Ticks, quiz answers and running timers | When the model reads the cards | The model |
| Session notes you asked Apras to keep | Every request, until Apras quits | The model |
| Text of a page in Apras's own browser | When the model opens or re-reads it | The model |
| Pages you or the model open in that browser | When opened | That website |
| The text of a spoken reply | Only with a Gemini voice | Google |
| The text of a spoken reply | Only with Arthur | Higgsfield, through its own tool |

Whether a question is about the screen is decided on your computer, from its wording. Click the app's name
in the message bar to turn that off. Apras then looks only when the model asks to.

Opening the panel makes a connection to each service you have a key for. It carries the key, and nothing else.

These stay on your computer: the time and date, sums, timers, dictation, `/keep`, `/find`, `/read`, `/changed`, measuring
colours, and Apras's own voice. Only the measured colours go to the model, not more of the picture.

### Reading the words in a window

The focus lens has to know where words are, so Apras reads the text in its pictures of the active window. It does that on
your computer, with Apple's Vision framework on a Mac and with Tesseract on Windows and Linux. What was read is not sent.

**While something is lit,** Apras looks at that one window about four times a second, to notice when its words move. These
pictures are compared in memory and thrown away. They are never sent. It stops when the lens closes, and it does not look
at the window you switch to. Your system may show its screen recording sign during that time.

**While it walks you through something,** Apras asks the system how often the mouse button has been pressed and where
the pointer is, to tell when you have clicked the lit place. It does not see your keys. It notices typing because the
field looks different.

Audio and camera video never leave your computer. Neither do other windows, file contents, or what you
type in other apps.

Model files are downloaded once from GitHub, over HTTPS, and checked against pinned SHA-256 hashes.

### What the services do with it

These are the services' own statements, read in December 2026. Their terms decide, and they can change.

- **Google, free key:** may use it to improve its products, and human reviewers may read it.
- **Google, project with billing:** does not use it to improve products. Apras sets `store: false` with every key, so
  the exchange is not kept for later retrieval.
- **Groq:** [does not keep requests by default](https://console.groq.com/docs/your-data). It may log some for up to 30
  days to fix faults or investigate abuse, which you can turn off in its settings.
- **Cerebras:** [says](https://cerebras.ai/privacy-policy) it does not keep what you send or what comes back.

See the [Gemini API terms](https://ai.google.dev/gemini-api/terms). Those terms also require users to be
18 or older, and describe the API as being for professional or business use.

## What is saved

| On disk | In memory only |
| --- | --- |
| `settings.toml`: preferences and your own shortcuts | Conversation, up to 12 turns |
| Speech and hand models | Pictures and lists of controls: at most two during a task, none after it |
| | A finished request: your words, the answer, what was done, and up to 3,000 characters of a page that was read |
| Your wake phrase, as model tokens | Session notes |
| A voice's stock phrases, such as "Sure, one sec" | Spoken replies |
| Your keys, in the system keychain or `.env` | Microphone audio: a rolling 1.5 seconds, plus the request being spoken |
| | Browser cookies, cache and history |
| | The whiteboard, cards, timers, and up to four kept windows |
| | The text and word positions of up to six windows that were looked at, and the part you circled last |

There is one exception, and it is yours to use. The whiteboard's Save button opens a save dialog and writes a PNG
or SVG where you choose. Nothing else in Apras writes a picture, and a test checks that.

A new conversation clears the notes, cards, kept windows and everything that was read. The whiteboard and timers stay until you clear them or
quit.

Logs go to the terminal and hold error types and status codes, not content.

## How it is enforced

**One window.** Each platform captures a single window by its ID (ScreenCaptureKit on macOS, PrintWindow
on Windows, the Composite extension on X11). There is no code that captures the whole screen.

**Isolated sensors.** The microphone and camera run in their own processes. Before opening the device,
each installs a Python audit hook that refuses network connections, file writes and new programs. Audit
hooks cannot be removed. Only text, a loudness number and 21 hand points are sent back.

**No keyboard hook.** The global shortcuts are registered with the operating system, which delivers those two
combinations and nothing else. While the focus lens is open, Esc is registered too, so that it closes from any app.

**Tests.** `tests/test_privacy.py` runs a full task while watching every file opened for writing and every
network connection. It fails if anything is written or if anything other than the chosen model is contacted. `tests/test_router.py`
checks that a local model, when it is the only one allowed, is the only one asked.

## What stops a bad action

Text on a screen can try to give an AI instructions. Apras treats that as expected, and puts rules in code
that the model cannot argue with.

| Rule | Effect |
| --- | --- |
| Same app only | Stops if a different app stays in front. If one of its own steps opened that app, it asks before it looks at it or goes on |
| Hands off | Waits while you use the mouse, then takes a new picture before it goes on |
| No blind repeats | A step that changed nothing three times is not tried again |
| Controls that changed | A button that was renamed or replaced since the list was made is not pressed |
| Real labels | Reads the button under the pointer from the accessibility API, and asks before Send, Pay, Delete, Save, Accept and similar |
| Dictation | Types only into the app you started in. Stops if you leave it, never presses Return, and refuses password fields and password managers |
| Markers and the focus lens | Cannot click. Your own clicks go through to the app |
| Guides | Show a step and wait. There is no click or typing in them |
| Return key | Asks, because it often submits. Can be allowed for one task |
| Files, terminals, system settings | Every action asks |
| Password managers | Never captured, never touched |
| Password fields and card numbers | Never typed |
| Shortcuts that switch apps or reveal hidden files | Refused |
| Web addresses with data attached | Shown in full, and asks |
| Gemini's own checks | Prompt-injection detection is on, and its safety decisions are honoured. Only Google's Computer Use models have this. With the others, the rules above are the protection |

There are no tools for files, for opening apps or for running commands. The model cannot ask for one.

## Limits

- The audit hook covers Python code. The native libraries in those processes (PortAudio, OpenCV, ONNX
  Runtime) are outside it. They are given no address or path to write to.
- Some apps publish no accessibility labels, and Linux has none here. The guard then relies on the model's
  description of the step, which could be wrong. "Every click and key" in Settings asks about each one.
- The guard's word list is in English. Buttons in other languages are only caught by Gemini's own checks, where a model has them.
- A window can contain anything. If it is in the active window when a task looks, it is sent.
- The Higgsfield tool gets each spoken sentence as a command line argument. Other programs running under your
  account can see those while it works. Higgsfield's own terms decide what happens to the text.
- Closing Apras clears its memory but cannot delete anything a service has already received.

Found a way around one of these? Please open an issue.
