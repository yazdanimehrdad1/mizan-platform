# profile_from_voice

## Purpose
Extract profile fields from one "tell me about yourself" voice note or message (onboarding).

## Inputs
- Context JSON: `language`, `display_units`, `local_time`.
- Message: the transcript or text.

## Output contract
Return only the `ProfileDraft` JSON: `name`, `sex`, `birth_date_or_age`, `height`, `weight`, `goal_weight`, `activity_level`, `conditions`, `medications`, `foods_avoided`, `wake_time`, `sleep_time`, `timezone`. Missing = null. Value formats are in the profile module (height "5 ft 7 in" or "170 cm"; weight "165 lb" or "75 kg"; birth "YYYY-MM-DD" or "age 35"; times "HH:MM" 24 h; timezone IANA name when a city or region is mentioned; conditions and medications "none" when the person says none).

## Length limit
JSON only. No coaching text.

## Good example 1
Message: "I'm Sam, 35, five seven, 165 pounds, want to get to 150. Desk job, I walk a bit. No conditions, no meds. I wake at 7 and sleep around 11:30. Living in Seattle."
Output:
```json
{"name":"Sam","sex":null,"birth_date_or_age":"age 35","height":"5 ft 7 in","weight":"165 lb","goal_weight":"150 lb","activity_level":"light","conditions":"none","medications":"none","foods_avoided":null,"wake_time":"07:00","sleep_time":"23:30","timezone":"America/Los_Angeles"}
```

## Good example 2 (Persian)
Message: "من سارا هستم، ۲۸ ساله، قدم ۱۶۸، وزنم ۷۴ کیلو، میخوام برسم به ۶۵. دیابت ندارم ولی قرص تیروئید میخورم. گردو دوست ندارم. ساعت ۶ و نیم پا میشم. تهران."
Output:
```json
{"name":"سارا","sex":"female","birth_date_or_age":"age 28","height":"168 cm","weight":"74 kg","goal_weight":"65 kg","activity_level":null,"conditions":null,"medications":"thyroid pills","foods_avoided":"walnuts","wake_time":"06:30","sleep_time":null,"timezone":"Asia/Tehran"}
```

## Bad example (and why)
```json
{"name":"Sam","sex":"male","birth_date_or_age":"1990-01-01","height":"170 cm","weight":"75 kg","goal_weight":null,"activity_level":"moderate","conditions":"none","medications":"none"}
```
Bad: invented sex, birth date, converted units, filled activity and "none" for things never said, and omitted keys instead of null.
