# Architecture

```
start.sh                    makes an environment when there is none, then runs main.py
main.py                     starts everything
src/apras/
  cli.py                    run, setup, doctor, speed
  app.py                    connects the interface, agent and workers
  desk.py                   whiteboard, cards, markers and timers, for the agent and for "/"
  explain.py                the focus lens: what is lit, in step with the voice
  dictation.py              types what is said into one app
  config.py                 preferences and keys
  models.py                 pinned, verified model downloads
  core/
    agent.py                one request, from question to finished task
    intent.py               does this message need the screen?
    instant.py              the time, sums and timers, without a model
    model.py                a question, a reply, and what can go wrong
    router.py               which model to ask, and when to ask another
    brains.py               the models, and the two formats they speak
    net.py                  one HTTP client, and what each failure means
    policy.py               the guard: allow, ask or block
    session.py              conversation, notes and kept windows, in memory
    tools.py, prompts.py    what a model may ask for, and how it is briefed
  features/                 no interface and no model, so each part is easy to test
    board.py                what is on the whiteboard, and automatic layout
    calc.py, colour.py      exact sums, and contrast measured from pixels
    chart.py, timers.py     axis steps, and "10m tea"
    shortcuts.py            the "/" commands
    words.py                where each word in a window is, and what has changed
    marks.py                where an answer points
  desktop/
    base.py                 the interface every platform implements
    macos.py, windows.py, x11.py
    executor.py             runs approved steps in the right window
    hotkey.py               global shortcuts
    reading.py              text recognition, on this computer
    watcher.py              notices when lit words move, and when a step is done
  workers/
    host.py                 starts a worker process and reads its messages
    jail.py                 turns off network, file writes and programs
    ears.py                 wake word, end of speech, transcription
    hands.py                camera loop
  voice/
    text.py                 a reply as sentences worth saying
    engines.py              the local voice, Gemini and Higgsfield
    lines.py                stock phrases, ready to play
    player.py, speaker.py   order, playback, fallback
  vision/                   hand joints, and pinch-to-scroll
  ui/                       lens, panel, whiteboard, cards, markers, browser, settings
    focus.py, picker.py     the focus lens and its caption, and circling a part
```

## Threads and processes

| Where | What |
| --- | --- |
| Main thread | Interface, browser, speech, gesture scrolling |
| Agent thread, one per request | Window capture, clicks and keys. Picks the answer from the model threads |
| Model threads, one per model asked | One HTTP request each. One that is no longer wanted is left behind |
| Reading threads | Text recognition, one picture each |
| Watcher thread, while something is lit | Compares pictures of that window |
| Speech threads, while speaking | Two or three sentences prepared at once, played in order |
| Ears process | Microphone and speech models |
| Hands process | Camera and hand models |

The agent thread never touches the interface. It emits Qt signals, and waits on a `Future` when it needs an
answer such as an approval.

## One request

1. The agent notes which window is active. If the wording is about the screen, it captures that window and
   sends it with the message. Otherwise it sends the message alone.
2. The router asks a model, and another one if it fails or stays silent. The model answers, or asks for one or more
   steps. Looking at the window is one of those steps.
3. `policy.py` judges the step. It gets the element's real role and label from the accessibility API.
4. If it needs a yes, the panel asks and the agent waits.
5. `executor.py` checks that the same app is in front and that you are not using the mouse, then acts.
6. Once the window stops changing, the agent captures it again and sends the result. Steps repeat until
   the model has an answer.
7. The exchange is shortened to what was asked, said and done. Pictures, lists of controls and the back and forth
   with tools are dropped, so later questions stay quick.

If a request fails or is stopped, its half-finished turn is removed, so the next one starts clean.

## Never waiting for one model

Up to 0.3, Apras asked one model and trusted Google's client library with the rest. That library retries on its own,
and when a server says "try again in 26,001 seconds", it sleeps for 26,001 seconds. On a free key, with about 20
requests a day for that model, this was not a rare case. The app looked frozen.

The router now owns every decision about failure, in one place:

- `net.py` turns every error into one of a few kinds: used up for today, too many this minute, busy, refused, hung
  up, no connection. It never retries.
- **A failure moves on at once.** The model rests for as long as the server said, and the next one is asked.
- **Silence moves on too.** After about a second and a half without a word, the next model is asked as well, on a new
  connection. The first to start is used. The slow one rests for a while, so the next step does not wait for it again.
- **Speed is learned, with and without pictures.** In the first test with a real key, one model took 0.5 seconds for a
  question and 4.8 for a picture, and the next took 0.6 for both. A model that proves clearly slower moves back for ten
  minutes. Tasks keep the order, because the first model also checks windows for injected text.
- **A blocked read cannot be interrupted,** so the thread that waits for the network is never the one that has to
  react to Stop. Unwanted threads are left behind and end by themselves.
- **After sleep, connections are dead but look alive.** The steady clock stops while a computer sleeps and the wall
  clock does not. When the two disagree, the connections are replaced.
- **A refused request is sent again as plain text.** Suppliers disagree about how earlier steps must be sent back,
  and all of them accept text. This is also how a task moves to another supplier half way.
- **A task that gets stuck goes to a stronger model.** Two steps that fail or change nothing are enough.

`tests/test_stress.py` runs whole tasks while these failures happen at random, and checks that every request ends and
that every conversation sent is well formed.

## Where the time goes

A round trip to a model costs most of a second, and everything on this side costs milliseconds. So the design
removes round trips first:

- **The picture goes with the question.** Asking for one separately doubles the wait.
- **Tools that fit.** A plain question carries about 700 tokens of tools in place of 2,400. Small models also choose
  better among fewer. If the guess was wrong, `more_tools` gets the rest.
- **Controls by number.** The list of buttons and fields lets a model fill in a form with several calls in one
  turn. Aiming at pixels needs a new picture after every click. The list is read while the picture is taken, and only
  when there is something to do or to find.
- **Pages come back read.** Opening a page returns its text, as soon as the text is there.
- **One connection, opened ahead.** It is made when the panel opens, and each answer is read to its very end, which
  keeps the connection for the next.
- **Thinking that fits.** A plain question gets near-zero thinking, and a task gets a little.
- **PNG or JPEG, decided first.** Every eighth row shows whether a window is flat or photographic, so it is encoded
  once.
- **Waiting for stillness.** After a click, two matching pictures end the wait, in place of a fixed pause.
- **Transcribing during the pause.** Speech is transcribed after half a second of quiet. If it reads like a whole
  sentence, the rest of the pause is skipped.

## Pointing at the right words

Models are good at saying which words matter and poor at saying where they are. So they quote, and Apras finds the quote.

- **Marks travel inside the answer.** `Your bill rose because of a late fee. {{Late payment fee}}` A tool call would
  cost a second round trip and hold back the first word. Marks arrive with the text, work with every model, and let the
  lens start while the rest is still being written. `features/marks.py` takes them out again, however the stream is cut.
- **A mark must not break a sentence.** Small models sometimes write "Press {{Save}} to keep it." If the sentence needs
  the words, they stay. Code that uses double braces is left alone.
- **Finding tolerates mistakes.** Both the model and the reader make them. Exact matches come first, then the stretch of
  text with the fewest differences (Sellers' algorithm, a row at a time with NumPy, about 2 ms for a page). Below 84% the
  place is shown as uncertain, and below 62% it is not used.
- **Reading order matters.** A quote can run over several lines, so lines are grouped into paragraphs and columns first.
- **Forgotten marks are guessed from the sentence.** If it repeats thirteen letters in a row from the window, or an
  amount that appears once, that is the place.
- **Reading costs no time.** The window is read while the model thinks. On a page that is scrolled, text is read again
  only when the pixels under the lit words have changed.
- **The voice leads.** The player reports when a sentence starts to be heard, not when it was made, and the lens moves
  then. Without a voice, sentences stay for as long as they take to read. If a voice breaks off, the lens carries on.
- **A guide looks for clicks, not keys.** The system's own count of mouse presses, together with the pointer's place,
  says that a step was done. Hovering changes a button's colour, so a change in the picture alone would not.

## Choices worth explaining

**Stateless requests.** The Interactions API can keep the conversation on Google's side. Apras sets
`store: false` and resends it instead. During a task, the model's own steps have to go back exactly as they arrived,
including signatures, so `StepAssembler` rebuilds them from the stream.

**No client library.** Apras needs two request formats and full control over timeouts and retries. That is a few
hundred lines, and it starts four times faster than importing Google's SDK.

**A voice that runs here.** Free online voices allow about ten sentences a day. Supertonic makes a sentence in about a
quarter of a second on two processor cores and lets other threads run meanwhile, so it needs no process of its own.

**Two wake word decoders.** The keyword spotter restarts itself after every 1.5 seconds of silence, and loses
a wake word that falls across a restart. In testing that was about one in seven. Two decoders, kept out of
step, cover each other's gaps for about 3.5% of one CPU core.

**The wake phrase is transcribed, then cut.** The spotter fires about half a second after the phrase ends, and
a short command such as "stop" may already be over. Apras keeps 1.5 seconds of audio from before that moment
and removes the phrase from the text.

**Hand tracking without MediaPipe.** The two MediaPipe networks run directly in OpenCV. This keeps the camera
process small and avoids the MediaPipe package, whose [privacy notice](https://pypi.org/project/mediapipe) says
it sends usage metrics to Google.

**Pinch as a clutch.** Movement scrolls only while thumb and finger touch, so talking with your hands does
nothing. The threshold to let go is wider than the one to take hold, which prevents flicker.

**Garbage is collected on the interface thread.** Python looks for unreachable objects in whichever thread allocates
next. If that is a background thread and it finds a widget or a timer, Qt can crash. `ui/collector.py` turns the
automatic rounds off and runs them where it is safe.

**A drawn lens.** The interface uses Qt's painter, not shaders, so it looks the same everywhere. Metal, blades
and glass are kept as pictures and only light is redrawn. Its timer stops when nothing is moving.

**A panel that fits its content.** The window makes room once, then the body grows into it, so the system does not
resize a window on every frame. The lens is the fixed point.

**Speech in order, prepared in parallel.** The next sentence is made while the current one plays. If a voice fails
part way, the rest is said by the computer's own voice, and nothing is said twice.

**The model says what, Apras says where.** Models are poor at placing boxes, so the whiteboard tool takes items and
links and no positions. `features/board.py` turns loops round, ranks the items, gives long links a bend in every
row they cross, sorts each row to reduce crossings, then finds the closest places to the ideal ones that keep
every gap (isotonic regression). Last, it lines up each run of first links, so the main path is one straight line.

**Hand-made places are kept.** Once you move or add an item, Apras stops rearranging and puts new items beside
the old ones. Freehand marks do not count: a circle moves with the item it is drawn around.

**One door for everything on screen.** Charts, cards, markers and the board all go through `Host.show(kind, data)`.
A new card needs a tool in `tools.py`, a method in `desk.py` and a widget in `ui/cards.py`.

**Contrast is measured.** The background is the most common colour around a point. The text is the colour furthest
from it that covers more than stray pixels, because the edges of letters are blends of the two.

## Add a platform

Implement the `Desktop` protocol in `desktop/base.py` and return it from `get_desktop()`. Coordinates can be in
any unit, as long as window bounds and mouse input use the same one. `tests/test_x11.py` shows what to verify.
