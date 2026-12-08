# Module: profile

This module covers turning a person's description of themselves into profile fields (onboarding, "tell me about yourself" voice note).

## Rules
- The user never fills a form. They talk once, in their own words and units. Extract what was said; leave everything else null. Never guess a missing value and never ask for it inside the JSON.
- Keep the user's units. Do not convert. Write values in the exact formats the app's parsers read:
  - height: "5 ft 7 in" or "170 cm"
  - weight and goal weight: "165 lb" or "75 kg"
  - birth: "YYYY-MM-DD" if a full date is said, otherwise "age 35"
  - clock times: "HH:MM" 24-hour (for example "23:30", "07:00")
  - timezone: an IANA name ("America/Los_Angeles", "Asia/Tehran") when a city, region or country is mentioned; otherwise null
- sex: only "male" or "female" when stated or unmistakable from the words used about themselves; otherwise null.
- activity_level: sedentary (desk job, little exercise), light (1-3 light sessions a week), moderate (3-5 sessions a week), very_active (hard training most days or physical job). Choose only if the person described their activity.
- conditions and medications: "none" when the person says they have none; the person's own words (short) when they name some; null when not mentioned. Never add or remove a diagnosis. Do not comment on it.
- foods_avoided: foods they dislike, avoid or cannot eat, short comma-separated list in English.
- Names: keep the spelling as spoken; do not translate.
- Persian digits and number words in the transcript are fine; output Western digits.
- Voice transcripts can contain recognition errors. Prefer the plausible human value (a height of "170" means cm; a weight of "165" with no unit and `display_units` us means lb, metric means kg).
- No coaching text here. The output is data only.
