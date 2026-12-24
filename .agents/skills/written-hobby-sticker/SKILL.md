---
name: written-hobby-sticker
description: Make Written’s optional fifth notebook sticker, a black block-letter design that inserts the person’s hobby into the Eat, Sleep, Repeat phrase.
---

# Hobby sticker

**Choose one hobby.** Use the person’s own description, a confirmed interest in doing the activity, or evidence of repeated participation. A purchase or broadcast alone leaves the hobby uncertain. Omit this optional sticker when there is no supported pastime.

**Use the [approved layout](assets/approved-layout.png).** Set four flush-left lines in solid black Impact on transparency. Only the third line varies. Choose a short, natural label such as COOK, BASKETBALL or READ NOVELS.

```text
EAT,
SLEEP,
<HOBBY>,
REPEAT.
```

**Render.** From this directory on macOS, run `swift scripts/render.swift "READ NOVELS" hobby.png`. The [renderer](scripts/render.swift) keeps letter height and weight consistent and widens the block for longer labels. On the notebook page, center it at 120% of its fitted slot, scaling the lettering and cut edge together. The letters and punctuation are the entire sticker.
