# Outreach: partner emails and user-call script

Goal before 4 Dec: one short written reply or quote from each kind of partner, and 3 to 5 user calls. Send from a team member's own address. Fill the brackets. Keep the "what we're asking" line; a one-line reply is the whole ask.

Never put a reply or quote in the deck unless the person agreed in writing to be quoted, with their name and role as they want it shown.

## 1. People in Need (EWS1294 team)

**Subject:** Khmer crop advice as content for EWS1294: one-line view?

Dear [name],

We are ByteLab, a Cambodian team building MekongPulse, a tool that turns MRC river readings into short Khmer voice instructions for farmers: harvest ripe rice now, hold fertilizer, move seed to high ground. It is a finalist in the Google Cloud AI Builder Cup on 4 December.

We do not want to build another alert system. EWS1294 already reaches people by call, loudspeaker and radio. Our idea is to give a PCDM officer a ready, officer-approved Khmer bulletin and voice note for a named commune, exported in CAP so it could go into the EWS1294 dashboard if that is useful.

Would you reply with one line: does crop-specific content like this fit EWS1294, and what would stop it from fitting? If you are happy for us to quote you, please say how you would like to be named.

Live demo: https://ai-builder-cup-9f8cd.web.app (Khmer: /km/)

Thank you,
[name], ByteLab
[phone]

## 2. A Provincial Committee for Disaster Management (PCDM)

**Subject:** A ready Khmer flood bulletin for each commune: would it help your team?

Dear [title and name],

We are ByteLab, a Cambodian team. Our tool, MekongPulse, reads the MRC river gauges every 15 minutes and drafts a short Khmer bulletin and voice note for each commune, with the field action for rice farmers. Nothing is sent to the public until an officer approves it.

We would like to run a pilot with one province in the next flood season: 30 communes, with your officers deciding what goes out through EWS1294 as today.

Could you reply with one line: would a ready draft like this save your officers time, and who on your team should we talk to? A 15-minute call in Khmer is also welcome.

[Attach: one printed example bulletin for a commune in their province, from the live page.]

Respectfully,
[name], ByteLab
[phone]

## 3. CARDI or the General Directorate of Agriculture (extension)

**Subject:** Review request: our flood-time rice instructions in Khmer

Dear [name],

MekongPulse gives farmers short Khmer instructions when a flood is coming, based on the crop and its growth stage. Examples: harvest ripe rice before water arrives; delay fertilizer if heavy rain is forecast; clear drainage; move seed, fertilizer and animals to high ground.

These rules were written by our team and have not been reviewed by an agronomist. Before any pilot we want an expert to check them.

Could you look at the attached one-page list and reply with one line: are any of these instructions wrong or unsafe for Cambodian rice? If you can recommend a colleague who reviews extension messages, that would also help.

[Attach: the directive list exported from `projects/shared/src/mekong_shared/agronomy.py`, in Khmer and English.]

With thanks,
[name], ByteLab

## 4. A farmer cooperative

**Subject:** Would your members listen to a 20-second Khmer flood message?

Dear [co-op leader name],

We are ByteLab, a small Cambodian team. We built a tool that sends a short Khmer voice message when the river is rising, telling rice farmers what to do: harvest now, wait with fertilizer, or move seed to high ground.

We think co-op leaders are the best people to pass this on, by phone or loudspeaker. Could you listen to the attached voice note and reply with one line: would you play this to your members, and what would you change?

If you have 10 minutes for a phone call this week, we would be grateful.

[Attach: the MP3 for a commune near the co-op.]

Thank you,
[name], ByteLab
[phone]

## 5. User-call script (10 minutes, in Khmer)

For 3 to 5 people: commune chiefs, extension officers, co-op leaders or farmers. One interviewer, one note-taker. Speak Khmer. Do not demo the dashboard; this call is about the voice note.

**Before the call:** pick a commune near the person, download its Khmer voice note, have the English bulletin text open for the note-taker.

**0:00 Consent (1 min)**
"Thank you for your time. We are a small Cambodian tech team, not officials. We'd like to play you a short flood message and ask a few questions. It takes 10 minutes. May we take notes? We will not use your name unless you say yes at the end."
Record: yes or no to notes.

**1:00 Context (2 min)**
- "How did you hear about the last flood or high water in your area?"
- "Who do people here listen to when water is coming?"

**3:00 Play the voice note once (1 min)**
Play it on the phone speaker at normal volume. Do not explain it first.

**4:00 Comprehension check (2 min)**
- "In your own words, what did the message ask you to do?" (Note-taker: did they name the action correctly? yes / partly / no.)
- "Which words were hard to understand, or sounded strange?"
- "Did the voice sound natural? Would you trust it?"

**6:00 Would you relay it? (2 min)**
- "If you got this on your phone, would you pass it on? To whom, and how: loudspeaker, phone, in person?"
- "What would make you not pass it on?"
- "Who should the message say it comes from for people to trust it?"

**8:00 Open question (1 min)**
- "What one thing would make this more useful for farmers here?"

**9:00 Quote consent (1 min)**
"Is there one sentence from what you said that we may quote in our presentation? How should we name you: your name and role, only your role, or anonymous?"
Read the sentence back in Khmer and confirm the English translation together.

**After the call (note-taker, 5 min)**

| Field | Entry |
| --- | --- |
| Date, role, commune/district | |
| Notes consent | yes / no |
| Understood the action | yes / partly / no |
| Hard or strange words | |
| Would relay | yes / no / maybe, and channel |
| Trusted source named | |
| Quote (Khmer + English) | |
| Quote consent and naming | full name / role only / anonymous / no |

Report results as counts ("4 of 5 understood the action") with n, never as percentages from five calls.
