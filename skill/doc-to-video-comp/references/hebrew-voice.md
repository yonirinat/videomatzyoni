# Hebrew voice: niqqud, the pronunciation gate, the cloned voice

## Contents
1. Why there is a gate
2. The chain: caption → tts → takes → chosen clip
3. Writing captions the model can say
4. Reading PRONUNCIATION.md
5. The lexicon (what to pin, how)
6. Known traps (measured)
7. After the voice: what the numbers can and can't tell you

## 1. Why there is a gate

Chatterbox reads exactly the vowels it is given. Phonikud guesses the vowels from context, and for loanwords, brands and names it often guesses wrong. The check that runs after TTS (faster-whisper, WER) compares *letters*. It can't hear vowels, so a wrong vowel passes with WER 0:

| Text sent | The model says | ASR writes | WER |
|---|---|---|---|
| בּוּט | "but" | בוט | 0.00 |
| בּוֹט | "bot" | בוט | 0.00 |

The only place to catch a wrong vowel is the vocalized text, before TTS. `pron_check.py` writes every clip out in Latin letters, which is what the model will say. `run.py voice` refuses to start until the current text of every clip has been approved.

## 2. The chain

```
caption (vo_script.json, plain Hebrew, the exact spoken words)
  └─ nikud.py: Phonikud → cleaned to regular niqqud → nikud_lexicon.json overrides → clip.tts (+ tts_phonikud_raw)
       └─ pron_check.py → PRONUNCIATION.md, flags; --approve → pron_approved.json {clip: sha1(tts)}
            └─ run.py voice: gate → tts_takes.py (Chatterbox, 3 takes/clip, voice ref) → asr_words.py
                 (faster-whisper ivrit-ai: words + times) → vo_select.py (WER, babble cut, pick) → d2v layout
```

Commands:
```
python -I tools/run.py pron work/<slug>                 # niqqud + report (no voice model; ~20 s)
python -I tools/run.py pron work/<slug> --approve       # after reading ALL of it: approves every clip
python -I tools/run.py pron work/<slug> --only v04      # one clip after a lexicon change
python -I tools/run.py pron work/<slug> --only v04 --approve   # approve only the clip you re-read
python -I tools/pron_check.py --word "וַוַאטְסְאַפּ"        # what does this vocalization say?
python -I tools/run.py voice work/<slug> [--only v04 --force]
```

A clip whose `tts` was edited by hand is kept as it is (`tts_locked: true`). `pron --force` re-vocalizes it from the caption.

## 3. Writing captions the model can say

- **Only Hebrew letters.** Write numbers as words, in the form they are said ("שמונים שיחות", "מאה אחוז", "שלוש מאות שקל").
  - LATIN/DIGIT is a gate error.
  - Gender and construct state matter: "שתי מערכות" vs "שני בוטים".
- **English names** are written the way an Israeli says them: וואטסאפ, מאנדיי, גוגל, אקסל, דשבורד. Then pin their niqqud (section 5).
- **Acronyms**, written as they are said:
  - "סי אר אם" (letter by letter) or "קרם";
  - "איי איי" or "בינה מלאכותית". The second sounds better in Hebrew, and the reference used it.
- **Short sentences:** one idea per clip, about 6–14 words.
  - Chatterbox tends to babble at the end of long clips. `vo_select` cuts 0.25 s after the last ASR word, but a shorter clip is cleaner.
- **A `|` in the caption** only breaks the caption line. It isn't spoken.
- **Names in the tiles** are added to the watch list automatically (`plan.kit.tiles[*].name`). Add any other names to `pron_watch.txt`.

## 4. Reading PRONUNCIATION.md

Each clip shows:
- the caption;
- the vocalized text;
- the Latin reading;
- a "check" list of flagged words with the reason.

| Flag | Meaning | What to do |
|---|---|---|
| LATIN/DIGIT | Latin letters or digits in the caption | Rewrite in Hebrew (error) |
| BARE | Phonikud left the word without niqqud | Pin it in the lexicon |
| WATCH | Loanword, brand or name (seed list + `pron_watch.txt` + tile names) | Compare with the real pronunciation: the brand's own, or common Israeli usage |
| FOREIGN | Geresh (צ'אט), gershayim, double vav | Same as WATCH; check the consonant (tch / j / v) |
| PINNED | Came from the lexicon | Read it once more; usually fine |

How to read the Latin:
- `kh` = ח/כ, `ts` = צ, `sh` = ש.
- `ˈ` marks stress, where Phonikud set it ("ˈkhesed"). Most Hebrew words are stressed on the last syllable, so an early `ˈ` is informative: "maraˈtoni", "uvoˈdeket".
- A vocal shva shows as `e`: "tefasim", "lemanday".

Approve only after every flagged word has been compared with the real pronunciation.
- **Where the real pronunciation comes from:**
  - the brand's own video or site;
  - common Israeli usage for loanwords;
  - **the user**, for names of people, organisations and products that you can't confirm. Ask them in chat, giving the Latin reading so they can answer "yes" or correct it, then pin the answer.
- **Never approve a name on the Latin line alone.**
- **The approval is per clip and per text:** any later change re-opens the clip.
- **Approving is your act:** it records that you read the vowels. The user's listening check of the takes comes after the voice step.

## 5. The lexicon

`work/<slug>/nikud_lexicon.json` maps a plain word (no niqqud, as written in the caption) to its vocalized form:

```json
{"בוט": "בּוֹט", "בוטים": "בּוֹטִים", "הכול": "הַכּוֹל", "לעמותת": "לַעֲמוּתַת", "וואטסאפ": "וַוטְסְאַפּ"}
```

- **Prefixed forms are separate entries.** "ובוט" and "לבוט" don't match "בוט". Add the forms the script uses.
- **Pin only what Phonikud gets wrong.** The context-aware reading is better for ordinary words.
- **Seed:** `new_project.py` copies the readings that were verified on earlier videos. When you add a pin that will recur (a brand, a common loanword), also add it to the `LEXICON` dict in `tools/new_project.py`, so the next video starts with it.
- **Writing niqqud:**
  - holam male = `וֹ` (vav + U+05B9);
  - shuruk = `וּ`;
  - dagesh in בּ כּ פּ for b / k / p at the start of a syllable;
  - a consonantal vav in a loanword: `וו` with the vowel on the second vav (`וַוַ` is read "va").

## 6. Known traps (measured on the reference)

| Word | Phonikud gave | Model said | Fix |
|---|---|---|---|
| בוט | בּוּט | "but" | Lexicon בּוֹט |
| הכול | הַכֹּל → after cleaning sometimes הַכּוּל | "hakul" | Lexicon הַכּוֹל |
| An organisation's name (in the brief) | — | — | Not a niqqud problem: the name on the organisation's own logo was different. Verify names on the web first |
| למאנדיי | ASR splits it into "למאן די" | — | `vo_select` joins ASR splits; the take is fine |
| מרתוני (brand) | stress on "-ˈto-" | "maraˈtoni" | Correct as the brand says it; approved |
| מרתוני (brand) | מַרְתוֹנִי ("marˈtoni") on a later run | — | Lexicon מָרָתוֹנִי, the reading approved in ref_avatar |
| כתבו (the CTA) | כַּתְבוּ ("katvu", they wrote) | — | Lexicon כִּתְבוּ ("kitvu", the imperative) |
| בתגובות | בִּתְּגוּבוֹת (a stray dagesh) | — | Lexicon בִּתְגוּבוֹת |
| עם ("with") before a noun | correct | ASR writes "אם" / "היא": WER fails on every take | A homophone the check cannot tell apart: rephrase ("עם משוב" → "ונותנת משוב") |
| מחברת | correct | ASR heard "מחבלת/מכבדת" in 3 of 3 takes | Same text, new seeds: `tts_takes.py script <work> --only vXX --takes 6` makes takes 4–6, then `run.py voice --only vXX` (no `--force`) re-checks all six. 2 of the 3 new takes passed |

## 7. After the voice

`run.py voice` writes `VO-REVIEW.md` and `vo/takes.json`. The numbers that matter:
- **WER per clip:** must be 0.00. 0.0x usually means a swallowed short word ("את", "של"). Check the ASR words in `vo/vXX_words.json`.
- **Words per second per clip:** the target is about 2.8 at tempo 1.25.
  - Over about 3.5 sounds rushed. Shorten the sentence.
  - `vo_select` fails any take over 4.2. A very short clip ("אז בניתי את מרתוני.", 4 words) came out at 4.4–4.7 in every take: the model rushes short sentences. Give it a full sentence instead ("…מרתוני: אפליקציה שמכינה אתכם למבחן." came out at 3.0).
  - Under about 2.0 means a long pause or babble. Check the cut.
- **Tail:** the time after the last word. `vo_select` keeps 0.25 s.
- **Reference check:** `run.py checkref` reports the voice reference's SNR and how much clean speech it holds. A reference with background noise or music makes every take worse. Ask the user for a clean 10–15 s recording.

What only ears can judge, so tell the user to listen:
- the timbre and whether it sounds like them;
- the intonation of the hook;
- how the flagged words actually came out.

Say which clips to play: `vo/v04.wav` and so on.
