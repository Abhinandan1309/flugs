<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/pictures/cover-dark.webp">
  <img src="docs/pictures/cover-light.webp" width="900" alt="Flugs. Say it. Watch it happen. Someone asks for a sailboat at sunset with a red sail, and Flugs has drawn it in Paint.">
</picture>

### Talk to your PC. It clicks, types and scrolls for you.

The open-source Skydive alternative for Windows. An AI agent that sees your screen and works in the programs you already have, by voice or text. Use it with an API key or your own AI model.

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue)](LICENSE)
![Platform: Windows, 64-bit](https://img.shields.io/badge/Windows-64--bit-0078D4)
![Python 3.12 to 3.14](https://img.shields.io/badge/Python-3.12_to_3.14-3776AB)

**[Quick start](#quick-start)** · [Try it](#things-to-try) · [Safety](#safety) · [Privacy](#privacy) · [How it works](#how-it-works) · [Limits](#limits) · [Contributing](#contributing) · [License](#license)

</div>

**Flugs is an open source computer use agent for Windows.** Control your PC by voice, or type what you want. It works like a voice assistant that can really use the mouse and keyboard, so it can automate everyday desktop tasks in any program or website, without plugins. You can talk to it while it works, and it changes course. Bring your own LLM: DeepSeek, OpenRouter, or a self-hosted model with vLLM or Ollama.

<sub>Flugs is an independent project. It is not connected with OpenAI, which makes Skydive.</sub>

## Demo

<table>
<tr>
<td width="55%">
<a href="https://cdn.jsdelivr.net/gh/Abhinandan1309/flugs@v1.0.0/docs/pictures/demo.mp4"><img src="docs/pictures/video.webp" width="480" alt="Flugs is told what to do, sentence by sentence. It puts two windows side by side, fills in a form from a PDF, and writes an email. While the email counts down, it is told to add Omar, and does so before sending."></a>
</td>
<td>

**"Put the trip costs on the left and mail on the right."**<br>
Two windows, side by side.

**"Fill in this form from the PDF."**<br>
It reads the PDF, fills in what it finds, and tells you what is missing.

**"Tell Maya it's ready."**<br>
It writes the email, then counts down before sending.

**"Wait, add Omar."**<br>
It adds Omar first, and then sends.

**[▶ Watch it with sound](https://cdn.jsdelivr.net/gh/Abhinandan1309/flugs@v1.0.0/docs/pictures/demo.mp4)** (38 seconds)

</td>
</tr>
</table>

<sub>These are the app's real windows. The steps are acted out over made-up programs and people.</sub>

## Why Flugs

| What you get | How it works |
|---|---|
| **Talk while it works** | Say "no, make it Friday" in the middle of a job, and it changes course. |
| **You keep the mouse** | Move it, and Flugs pauses. Let go, and it goes on after about 1.5 seconds. |
| **It waits before the final step** | 3 seconds to cancel before it sends, pays or deletes, or it waits for your click. |
| **It checks its own work** | It looks at the screen after each step, and tries another way if nothing changed. |
| **It talks back, and points** | Hadley, its voice, answers you. It can also circle things on the screen and explain them. |
| **It picks up long jobs again** | If the app or the PC stops halfway, say "continue" within three days. |
| **Your voice stays on your PC** | Speech becomes text there, and the sound is never saved. |
| **An API key is enough** | Use DeepSeek or OpenRouter, or connect your own model server. Flugs itself has no account and no tracking. |

<div align="center">

<img src="docs/pictures/cards.webp" width="760" alt="Flugs circles the tallest bar of a chart, labels it Best month: 128, and asks whether to add a forecast, with two choices and a box to type in.">

<sub>"Explain the chart." Flugs circles the best month and asks what to do next.</sub>

</div>

## Quick start

> [!IMPORTANT]
> **Flugs needs an AI model that can read pictures.** The quickest way is an API key from DeepSeek or OpenRouter, which they charge for by use. You can also connect a model server of your own. [More about the model](#the-model)

You need 64-bit Windows, [Python 3.12, 3.13 or 3.14](https://www.python.org/downloads/windows/) (tick **Add python.exe to PATH** when you install it; 3.15 doesn't work yet), about 2 GB of free disk space, and [an API key or a model server](#the-model).

```powershell
git clone https://github.com/Abhinandan1309/flugs.git
cd flugs
.\run.bat
```

No Git? Choose **Code > Download ZIP** on this page. Right-click the zip, choose **Properties**, tick **Unblock**, and extract it to a folder that OneDrive doesn't sync. Then double-click `run.bat`.

1. The first start installs what it needs into this folder. This takes a few minutes.
2. Choose **DeepSeek** or **OpenRouter** and paste your API key. **Get a key** opens the page where you make one. Or choose **My own server** and type its address, such as `10.0.0.5:8000`. Press **Connect**. Flugs finds the model by itself.
3. Type "open Notepad and write a shopping list", or press **Mic** and say it.

After that, Flugs is in the Start menu.

**Two downloads come later, by themselves.** The first time you use your voice, Flugs downloads the model that understands speech (about 660 MB) and Hadley, the voice that answers you (about 74 MB). Both then run on your PC. If you only type, you don't need them.

<details>
<summary><b>If the first start fails</b></summary>

- **"Setup didn't finish":** the lines above that message say why. Check the internet connection and open `run.bat` again. It carries on from there.
- **Nothing appears:** open `run.bat` again. If there is a file called `errors.txt` in the folder, it shows where the program stopped.
- **"The service doesn't accept this key":** copy the key again, all of it.
- **"The account has no credit left":** add some on the service's website. A new account may start with none.
- **"Nothing answers at that address":** check the address, and that the model is running.

</details>

### The model

You choose the model. Flugs is built to work with **any model that can read pictures and has an OpenAI-compatible address**, on the internet or on your own server.

How well it works depends on the model: it has to understand a screen and point at the right place. `check.bat` measures how fast your model answers and how well it aims.

**With an API key,** there is nothing to set up. The service sees the pictures of your screen and your requests, and charges your account there.

| Service | Model Flugs starts with | Get a key | Prices |
|---|---|---|---|
| **DeepSeek** | `deepseek-flash`, which is DeepSeek V4.1 Flash | [API keys](https://platform.deepseek.com/api_keys) | [DeepSeek's prices](https://api-docs.deepseek.com/quick_start/pricing) |
| **OpenRouter** | `deepseek/deepseek-v4.1-flash-1214`. You can choose any other model that reads pictures under **Settings > Model** | [API keys](https://openrouter.ai/keys) | [OpenRouter's prices](https://openrouter.ai/deepseek/deepseek-v4.1-flash-1214) |

This is new. It has been tested with stand-ins for both services, but not yet with a paid key, so please [tell us how it went](https://github.com/Abhinandan1309/flugs/issues).

Every step sends a new picture, so a long job costs more than a short one. Set a spending limit on the service's website if it offers one.

**On your own server,** nothing leaves your network. Servers such as vLLM, SGLang, Ollama and LM Studio have the right kind of address. Large models need a lot of hardware: the [vLLM recipe for DeepSeek V4.1 Flash](https://recipes.vllm.ai/deepseek-ai/DeepSeek-V4.1-Flash) starts at four GB200 GPUs. For another service on the internet, choose **My own server** and type the whole address, starting with `https://`.

## Things to try

Start with something that doesn't matter.

| For | Say or type |
|---|---|
| A first try | "Open Notepad and write a shopping list." |
| Your windows | "Put the browser on the left and Notepad on the right." |
| Forms | "Read this PDF and fill in the registration form with it." |
| The web | "Compare three folding bikes, and write down what you find in Notepad." |
| Drawing | "Open Paint and draw a house with a tree." |
| Code | "Run the tests in the terminal and tell me what failed." |
| Learning | "Show me how to crop a picture here, step by step." |

Then keep talking. "Also open the calendar" adds a job.

## Safety

> [!WARNING]
> Flugs really clicks and types on your PC, with the same rights as you. It can misread a screen or do the wrong thing. Stay with it, and use a test account or a virtual machine for your first tries.

**To stop it,** press **Esc** twice quickly, click **■**, or say "stop" while the microphone is on.

**Before a final step, it gives you 3 seconds.** This is for steps such as sending, paying, submitting, installing, deleting, starting a downloaded program, or running a terminal command that does more than look. A card counts down beside the button. **If you do nothing, the step goes ahead.**

<img src="docs/pictures/demo.webp" width="640" alt="Animation: Flugs writes an email reply. A card beside the Send button counts down three seconds, with a Cancel button. Then the email is sent.">

**We suggest you make it wait for you at first.** Open **Settings > How it works > Before it sends, pays or deletes**, and choose **Wait for my click each time**.

**What else it does:**

- It compares final steps with your request, such as the person, the file or the amount. It also asks the model a second time, separately. If it notices that something doesn't fit, it goes back and looks again.
- It has rules against typing into password fields, answering "I'm not a robot" checks, and clicking past browser security warnings. It leaves these to you.

**What this can't promise:**

- **These rules mostly go by the names of buttons and fields, in English.** In other languages, or in programs that hide those names, a rule can miss something, and a final step can go ahead without the 3 seconds.
- **If you name the button yourself by typing,** such as "click Send", it is pressed at once.
- **A web page or email can contain text that tries to give it orders.** The model is told to ignore such text, but that is not a guarantee.

## Privacy

**Whoever runs the model can see what is on your screen.** With an API key, that is DeepSeek, or OpenRouter and the company it passes your request to. Use one you trust, and close private things first.

| What | Where it goes |
|---|---|
| Your voice | Nowhere. It becomes text on your PC, and the sound isn't saved. **Only listen to my voice** keeps a description of your voice in numbers, on this PC only |
| Pictures of your screen, your words, and text from open windows and files | To the service or model server you chose |
| Your API key | Kept in Windows Credential Manager, and sent only to the service or server it belongs to |
| Settings, names of buttons it has learned, and unfinished jobs | Files in Flugs's own folder. Keep it out of OneDrive, which would copy them to the cloud |

- **Flugs has no account, no usage tracking and no automatic updates.** Apart from your model, it goes online by itself only to install its Python packages and to download the two speech models. Your browser and other programs still go online as usual when it uses them for you.
- **When you start talking, a picture of the screen is sent at once,** so that the answer comes sooner. With DeepSeek or OpenRouter this is off, and pictures are sent only once you have asked for something. You can change it under **Settings > Model > Advanced**.
- **An address without `https://` is not encrypted.** Use one only on a network you trust.

## How it works

Flugs is kept small on purpose: seeing the screen, using the mouse and keyboard, listening, and staying safe. It has no plug-ins and needs no special support from a program, so you can build on it.

```mermaid
flowchart LR
    You(["You speak or type"]) --> App["Flugs<br/>on your PC"]
    App -- "your words and<br/>what is on the screen" --> Model["The model you chose"]
    Model -- "the next steps" --> Check{"Is it a<br/>final step?"}
    Check -- "no" --> Do["Mouse and keyboard"]
    Check -- "yes" --> Wait["3 seconds to cancel,<br/>or wait for your click"]
    Wait --> Do
    Do -- "look at the<br/>screen again" --> App
```

The model decides what to do. Flugs finds the button, does the step and checks what changed on the screen. Simple commands, such as "scroll down" or "open Paint", don't need the model and happen at once.

## Limits

- **Windows only, and made for English.**
- **It makes mistakes, and much depends on your model.** Drawings, very small icons and long jobs with many parts are the hardest.
- **Voice in a busy room:** some words from people nearby can still get in. **Only listen to my voice** in Settings helps.
- **Out of reach:** the lock screen and Windows' own permission prompts. For a program that runs as administrator, Flugs has to be restarted as administrator too.

## Tests

The automated tests use a scripted stand-in for the model. They show that Flugs does as it is told, but not how good a model is.

```powershell
.venv\Scripts\python tests/run_all.py
```

They don't touch your mouse. `check.bat` measures how fast your own server answers and how well your model aims.

## Contributing

Reports of what went wrong are the most useful help right now. [Open an issue](https://github.com/Abhinandan1309/flugs/issues) with what you asked, what happened, and the text from **Activity** in Flugs's menu. Remove names, addresses and anything private first.

For code: **the model should drive.** Fixes that work in any program are welcome. Please avoid rules for one app or one phrase. Add a test, and run `tests/run_all.py` before you send a change.

<details>
<summary><b>Where things are in the code</b></summary>

| Where | What it does |
|---|---|
| `flugs/agent.py` | The loop: look, let the model act, look again |
| `flugs/brain.py`, `kits.py` | What the model is told, and how its replies are read |
| `flugs/executor.py`, `uia.py` | Doing each step, and finding buttons by name |
| `flugs/screen.py`, `voice.py` | Watching the screen, and turning speech into text |
| `flugs/safety.py`, `second.py`, `takeover.py` | The rules, the second look, and giving you the mouse |
| `flugs/ui.py`, `marks.py` | The bar at the top, and the cards and circles |

</details>

## License

Copyright 2026 Abhinandan1309. Flugs is under the [Apache License 2.0](LICENSE). You may use, change and share it, also in commercial work, if you keep the license and copyright notices and say what you changed. It comes without any warranty. The license doesn't cover the Flugs name.

### Credits

The speech models have their own licenses, and all of them run on your PC:

- **Understanding speech:** [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) by NVIDIA, CC BY 4.0, [converted to ONNX by istupakov](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx).
- **Speaking:** [Phonon](https://huggingface.co/gradium/phonon-31m-en) and its synthetic voice Hadley, by Gradium, Apache 2.0.
- **Telling voices apart:** [CAM++ by WeSpeaker](https://huggingface.co/Wespeaker/wespeaker-voxceleb-campplus-LM), CC BY 4.0.

The full list, with the icons and Python packages, is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Flugs is an independent project. It is not affiliated with or endorsed by the companies it names.

<div align="center">
<br>

*Flugs* (say "flooks") is German for "swiftly" or "in a flash".<br>
It is related to *Flug*, "flight", which is why the logo is a swift.

</div>
