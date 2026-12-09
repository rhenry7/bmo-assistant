# BMO's face

BMO shows no words: the face's expression says what BMO is doing
(`faceFrame` in `web/app.js`).

| Files | When |
|---|---|
| `face.png`, `face-blink.png` | resting: the smile, blinking for 160 ms every 4 s |
| `think-3.png`, `think-4.png` | listening (after "Hey BMO"), taking turns every 500 ms |
| `think-1…4.png` | thinking (working out the question), a frame every 500 ms |
| `speak-1…3.png` | speaking, while sound plays: a new mouth shape every 110 ms |
| `sleepy.png` | resting, with `"restFace": "sleepy"` in config.json |

 800×480, scaled to fill the screen's height;
the edges are filled with their background colour (`#bdffcb`). Replace
either file to change the face.

## Credit

From [be-more-agent](https://github.com/brenpoly/be-more-agent)
(`faces/listening/`, `speaking/`, `thinking/`, `idle/`), used under its MIT License:

> Copyright (c) 2026 brenpoly
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.
