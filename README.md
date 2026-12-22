<h1 align="center">everybox</h1>
<p align="center"><b>Photograph any form. Get the same page back, with every box numbered and explained in your language.</b></p>

<p align="center"><img src="docs/before-after.png" alt="Left: a blank German address registration form. Right: the same page with a coloured number on every box, next to a list explaining each one in English." width="100%"></p>

You are at a counter in Berlin, or helping your mother with a tax letter, or hiring in from another country. Someone hands you a page of boxes. Ask a chatbot and you get a wall of text, then you play "which paragraph is which box".

everybox is a skill for AI agents (Claude, Codex, Cursor and others) that gives you **the page itself** back:

- 🟢 **Fill in**: what to write, with an example in the right format
- ⚪ **Leave empty**: office use only
- 🔴 **Sign**: what you are agreeing to, in plain words
- 🟠 **Ask the office**: the form does not say, so it tells you what to ask instead of guessing

You also get the list of papers to gather before you start.

## Install

**Claude Code, Codex, Cursor and other agents**

```
npx skills add Pentarex34/everybox
```

**Claude Code, as a plugin**

```
/plugin marketplace add Pentarex34/everybox
/plugin install everybox@everybox
```

**Claude in the browser or the app, no terminal:** download `everybox.zip` from the [latest release](https://github.com/Pentarex34/everybox/releases/latest) and upload it where you manage your skills in the settings. Code execution must be on.

Then drop in a photo or PDF and say what you would say to a friend:

> City hall gave me this, I can't read any of it. English please.

You get one web page that opens anywhere, works offline and prints.

## Why not just ask the chatbot?

You can, and for a five-line form you should. everybox adds three things:

1. **It answers on the page.** Numbers sit on the boxes, so there is nothing to match up.
2. **It cannot quietly skip a box it found.** A script finds the boxes first, from the fields inside a fillable PDF or from the printed outlines on a photo. If one of them has no explanation, there is no export.
3. **It has a colour for "I don't know".** Orange boxes come with the question to ask at the counter.

## How well does it work?

Tested on 12 real documents in 9 languages: 5 official PDFs, 5 photos (dark, creased, tilted, cropped) and 2 scans. One AI used the skill, a separate one checked every marker against the original page.

| | |
|---|---|
| Numbers placed on the right box | 358 of 359 |
| Documents where a place to write had no number of its own | 1 of 12 (a cropped, tilted photo) |
| Explanations found wrong or misleading | 2 (one left out an instruction, one gave sample answers that contradict each other) |

What that does not show: 12 documents is a small set, and the checker was also an AI, not a native speaker with a stamp. We fixed what it reported (numbers covering printed words, invisible tick circles in one PDF, notes hidden in another) after this run, then tried a form it had never seen, the 8-page US W-4 explained in French: 55 numbers of 55 on the right box, nothing missed, no printed text hidden.

**Against a plain chatbot answer** (compared on 2 of the forms), the checker preferred everybox for filling in the page, by a modest margin. The plain answer was about as accurate. The gain is in the format: you stop hunting for the right box.

## Limits

- It explains; it does not fill in the form, and it does not tell you what to choose.
- It can be wrong. For tax, immigration or anything legal, check with the office. Orange boxes are there for that.
- The box finder misses open lines, dotted lines and creased areas. The AI is told to look for those itself, and usually does, but nothing guarantees it.
- Your form is read by the AI service you use. Send a blank one.

## How it works

`everybox.py prepare` turns the form into images and numbers the boxes it finds. The AI reads the page, writes what each box means, and adds what the script missed. `everybox.py render` refuses to export if a found box is unexplained, then draws the page. Everything runs on your machine except the AI itself. Python, with Pillow, pypdf, pypdfium2 and OpenCV. No API key, no account, no server.

Run the checks with `python tests/test_everybox.py`.

## Contribute

A form that came out badly is the most useful thing you can send. Open an issue with the **blank** form, or a link to it, and the language you asked for. Never post a form with your details on it.

## Credits

Example form: *Anmeldung bei der Meldebehörde*, Berlin. This project has no link with any office whose form appears here.

MIT licence. See also [overexposed](https://github.com/Pentarex34/overexposed), which shows what your own photos give away.
