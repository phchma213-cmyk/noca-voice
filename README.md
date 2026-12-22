<div align="center">

# 🎙️ noca-voice

**Say its name, tell it what to do, and it uses your Windows laptop for you**

<img src="https://img.shields.io/badge/Windows-11-0078D4?style=flat-square" alt="Windows: 11"/>
<img src="https://img.shields.io/badge/ears-faster--whisper,%20local-111827?style=flat-square" alt="ears: faster-whisper, local"/>
<img src="https://img.shields.io/badge/brain-Claude%20Code-D97757?style=flat-square" alt="brain: Claude Code"/>
<img src="https://img.shields.io/badge/hands-NVIDIA%20NOCA%20controller-76B900?style=flat-square&logo=nvidia&logoColor=white" alt="hands: NVIDIA NOCA controller"/>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22C55E?style=flat-square" alt="license: MIT"/></a>

</div>

Control a Windows laptop with your voice. Say its name, tell it what to do, and it uses the mouse, keyboard and apps for you.

> "Jarvis, wake up." *"Yes?"* "Open Calculator and work out 64 times 37." *"It shows 2,368."* "Okay, go to sleep."

[![Watch the demo](demo/poster.png)](demo/demo.mp4)

*70-second demo (click to play). It is a real recording; the commands are spoken by a computer voice, and waiting is shown at 3× speed.*

It is a small tray app that joins three things:

- **Ears:** [faster-whisper](https://github.com/SYSTRAN/faster-whisper), running on your own computer
- **Brain:** [Claude Code](https://code.claude.com), signed in with your own account
- **Hands:** the Windows computer controller from [NVIDIA NOCA](https://github.com/NVIDIA/NOCA)

```mermaid
flowchart LR
    V([Your voice]) --> W[Whisper<br/>on your laptop]
    W --> N{Said its<br/>name?}
    N -->|no| Z[Ignored]
    N -->|yes| C{{Claude Code<br/>sees the screen}}
    C -->|risky step| P[Asks you<br/>yes or no]
    P -->|yes| C
    C --> H[hands.py<br/>blocks terminals, Registry]
    H --> O[NOCA controller<br/>mouse + keyboard]
    O -->|new screenshot| C
    C --> A([Speaks the result])
```

It uses only NOCA's controller, not NOCA's own agent or its security sandbox.

## Read this first

**This is an experiment that controls your real computer, with no sandbox.** It can click the wrong thing. Watch it while it works.

- **Screenshots of your whole screen are sent to Claude** for every command. Close anything private first.
- The microphone is on while the app runs. Until you wake it, speech is processed only on your computer and is not saved, with one exception: if a sentence has its name in it but is not plainly "wake up", the text of that sentence goes to Claude to find out what you meant.
- Claude is told to ask before sending, deleting, buying, installing or changing settings, and to never type passwords or move money. **These are instructions to an AI, not a hard lock.**
- Text on a web page can try to trick the AI into doing something else. Be careful on sites you do not trust.
- In code, it refuses to click or type in terminals, Registry Editor and the Claude app. This lowers the risk; it does not remove it.
- `logs/` on your computer keeps your commands, every step and any text it typed.

## Requirements

- Windows 11, a microphone, [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv)
- [Claude Code](https://code.claude.com), installed and signed in by you. Every command counts toward your own plan or API usage.
- Optional: an NVIDIA graphics card. It was built on an RTX 4050 with 6 GB. Without one, speech recognition is slower and uses a smaller model.
- About 5 GB of disk space with a graphics card

## Install

Use a short folder. Windows cannot load some files from very long paths.

```powershell
git clone https://github.com/rishu-tgbmrk11-boop/noca-voice.git C:\noca-voice
cd C:\noca-voice
powershell -ExecutionPolicy Bypass -File setup.ps1 -DesktopIcon
```

Then open **Voice Agent** on your Desktop and wait for "Jarvis is ready".

## Use

| Say | What happens |
|---|---|
| "Jarvis, wake up" | Wakes up. Other ways of saying it work too, with its name. Its name alone does not. |
| "Open YouTube", once it is awake | Does it |
| "Make it blue instead", while it works | Changes the running task without starting over |
| "Stop" | Stops the current task (F10 also works) |
| "Jarvis stop", while it talks | Stops talking |
| "Jarvis yes" / "Jarvis no" | Answers when it asks for permission. Anything unclear counts as no. |
| "Go to sleep" | Goes to sleep. Other ways of saying it work too. |
| "Change your name to Nova" | Renames itself |

It also goes to sleep after 2 quiet minutes. Right-click the tray icon to turn off the microphone, start it with Windows, or open the log.

To run one command without a microphone:

```powershell
.venv\Scripts\python core.py "open calculator and work out 12 times 7"
```

Settings live in `config.json`, created when you rename it: `name`, `language` (`en`, `hi`, ...), `model` and `auto_sleep_seconds`.

## Speed

Measured on one laptop (i7-13620H, RTX 4050), a few runs each:

| | |
|---|---|
| Speech to text, one sentence | 0.4 to 1 s on the graphics card, about 8.5 s on the processor |
| Simple tasks (a sum, a note, a YouTube search) | 6 to 12 s |
| First command on a fresh install | 28 s, measured once |

`patches/noca-fast-screenshots.patch` makes NOCA skip an accessibility scan of every open window before each screenshot. That scan could take up to 10 seconds when one app was slow to answer.

## Known problems

- Claude sometimes gives no answer for 25 seconds or more. The app tries once more, then tells you. The cause is not known yet.
- Loud music or video can hide your voice, or be taken as a command while it is awake.
- It cannot control apps that run as administrator.

## Files

| File | Job |
|---|---|
| `app.py` | Tray app: microphone, wake word, speech, permission |
| `core.py` | Starts NOCA's controller and runs Claude Code |
| `hands.py` | The tools Claude can use, and what is blocked |
| `credentials.py` | Makes a private certificate and token for the controller, which listens only on `127.0.0.1` |

## Licenses

This project's code is under the [MIT License](LICENSE). NOCA is © NVIDIA and under Apache 2.0; `setup.ps1` downloads it from NVIDIA, and the patch to it is offered under Apache 2.0 too. Other libraries keep their own licenses: pystray is LGPLv3, and NVIDIA's CUDA libraries are proprietary.

This is an independent project. It is not made, endorsed or supported by NVIDIA or Anthropic. Claude Code runs unmodified and is not included; [Anthropic's rules](https://code.claude.com/docs/en/legal-and-compliance) require each person to use their own account or API key.
