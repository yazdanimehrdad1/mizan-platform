# Health and Weight-Loss Tool: Feature Spec

Dec 7, 2026

## Goal and first principle: simplicity

A health and weight-loss tool where the AI does most of the work and the user only sends a photo, a voice note or one word. Memory and analysis live with the AI; Telegram is the messaging and notification channel.

- The main reason people quit a diet is the effort of logging, so every manual entry that can be removed is removed.
- The tool builds a separate profile and plan for each person (Person A, Person B).
- Research shows consistent food logging and weigh-ins are the strongest predictors of success; the whole design is built around that.

## Module 1: Per-person profile

Each new user provides this once, ideally in a short voice note the AI parses. The starting plan is built from it.

| Area | Data |
| --- | --- |
| Body | Age, sex, height, current weight, goal weight, waist |
| Lifestyle | Job activity level, sleep and wake times, work hours |
| Health | Conditions, medications (including GLP-1), allergies |
| Food | Foods avoided or disliked, food culture, repeat meals |
| Training | Experience, equipment (gym, home), free days |
| Message preferences | Do-not-disturb hours, language, text or voice |

If someone has a medical condition or takes specific medication, the tool suggests checking with their doctor before starting.

## Module 2: What gets tracked

The strongest predictors in the research: weigh-ins per week, daily steps, high-intensity active minutes and consistent food logging ([JMIR 2017](https://pmc.ncbi.nlm.nih.gov/articles/PMC5446667)). In the Lose It! study, exercise logging alone was not linked to weight loss; early food logging and weigh-ins mattered more ([PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC8319781)).

| Item | How it is logged | Why it matters | Priority |
| --- | --- | --- | --- |
| Food and calories | Photo or voice; AI estimates | Core of weight loss | Core |
| Protein and fiber | From the same food log | Muscle retention, satiety | Core |
| Morning weight and trend weight | One number a day | Real trend without daily noise | Core |
| Daily steps (NEAT) | Phone or watch | Drops unconsciously while dieting | Core |
| Strength training | Voice: exercise, sets, reps, load | Muscle retention and progress | Core |
| Cardio and vigorous activity | Duration and intensity | Predictor of weight loss | Medium |
| Water | A number or "one glass" | Satiety, energy | Medium |
| Sleep: hours and quality | 1–5 score each morning | Short sleep reduces fat loss | Medium |
| Stress and mood | 1–5 score | Appetite and overeating | Medium |
| Hunger and cravings | Score or one word | Shows if the plan is too hard | Medium |
| Vitamins and supplements | "Took my usual ones" | Consistency | Basic |
| Salt, alcohol, menstrual cycle | Tag on the day | Explains water-weight spikes | Basic |
| Waist and progress photos | Weekly / every two weeks | Progress when the scale stalls | Basic |
| Logging consistency (incl. weekends) | Automatic | A predictor of success itself | Automatic |

**Adaptive calorie expenditure:** calorie needs are not calculated once from a formula; they are updated weekly from logged food and the change in trend weight ([MacroFactor](https://macrofactor.com/algorithm-accuracy/)). Most apps don't do this.

## Module 3: Effortless input

The user never fills a form; the AI turns any input into structured data and logs it in the table.

- **Food photo:** the AI identifies the food and portion, estimates calories and macros, and only asks for confirmation.
- **Voice note:** "Had half a plate of ghormeh sabzi with rice for lunch" or "Squats, 3 sets of 10 at 60 kg".
- **One-word answers:** "Sleep 1 to 5?" → "4".
- **Repeat-meal shortcuts:** "Usual breakfast" logs itself.
- **Optional kitchen scale:** for high precision, weight in grams via voice or photo.
- **Before a restaurant:** send a photo of the menu, get the best option.
- **Automatic sync:** steps, sleep and weight from phone, watch or smart scale where possible.

## Module 4: Smart scheduler

At least three messages a day, but before each one it checks what is already logged and never asks a repeat question. If breakfast is already logged, it only asks for confirmation: "Saw your breakfast, correct?" *(Changed by D-036: no confirmation; each logged meal has ✏️ Edit. Message count is capped by D-035.)*

1. **Morning:** sleep score, morning weight, and one specific recommendation based on yesterday (keep going, or change this).
2. **Midday:** a short question if breakfast or lunch isn't logged; a water nudge if behind.
3. **Afternoon:** steps so far, today's workout, snack.
4. **Night:** daily wrap-up: what went well, what fell short (e.g. water), and the likely effect on tomorrow.
5. **Start of week:** last 7 days history with charts.
6. **End of week:** whole-week summary and next week's calorie adjustment.

Scheduler rules:

- Times are set per person from their profile; do-not-disturb hours are respected.
- If the user doesn't reply, at most one reminder; messages never pile up.
- Weekends get messages too, since weekend logging is independently linked to success ([PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC4993110)).

## Module 5: Analysis and recommendation engine

Turns data into short, specific recommendations, not long reports.

- **Trend weight:** a moving average so daily ups and downs don't discourage the user.
- **Adaptive calories:** each week, calculates real expenditure from food and trend weight and adjusts the target.
- **Pattern detection:** e.g. "On nights you slept under 6 hours, you ate more the next day."
- **Explaining a weight spike:** links it to salt, alcohol, hard training or the menstrual cycle.
- **Plateau detection:** if trend weight stays flat for about two weeks, checks the cause and, if needed, suggests one to two weeks at maintenance calories ([source](https://www.aol.com/articles/plateau-problem-why-fat-loss-020000945.html)).
- **Consistency drop alert:** when logging falls off, simplifies the plan before the user quits.
- **Motivation:** daily streaks and highlighting small wins.
- **Safety limits:** calorie deficit and rate of loss kept in a sensible range; medical warning when needed.

## Module 6: Reports and visualization

The user prefers charts, tables, animation and 7-day history; reports are visual, not long text.

| Report | When | Format |
| --- | --- | --- |
| Daily wrap-up | Night | A few lines + a small table of today |
| Last 7 days history | Start of week | Line chart of trend weight + bars for calories and protein |
| Weekly summary | End of week | Week table + charts for steps, sleep, water |
| Long-term trend | Monthly | Trend weight and waist since start |
| Strength progress | Every two weeks | Load per main lift |

- Charts are sent as images in Telegram; the full interactive version lives on a web page via link.
- Animation for key moments: reaching a goal, a new record, a long streak.

## Module 7: Prompt architecture and response rules

Prompts have three layers, and each module above gets its own prompt. Short messages are the most important rule, because long messages don't get read on a phone.

**Layers:**

1. **Master prompt:** identity, tone, language, message-length rules, simplicity principle, medical safety limits. Applies to every agent.
2. **Sub-master prompt per module:** profile, input logging, scheduler, analysis and recommendations, reports.
3. **Agent / task prompts:** specific jobs like "estimate calories from a photo", "morning message", "night wrap-up", "weekly report".

```
                    Master prompt
        (tone, message length, simplicity, safety)
                          |
   +-----------+----------+----------+-----------+
   |           |          |          |           |
Profile   Input logging  Scheduler  Analysis   Reports      <- sub-master
   |           |          |          |           |
Onboarding  Calories    Morning    Patterns,   Weekly       <- tasks
questions   from photo  and night  plateau     report
```

Each task inherits its module's rules and the master prompt.

**Length and format per message type:**

| Message type | Max | Format |
| --- | --- | --- |
| Log confirmation | One line | "Logged: 450 kcal, 32 g protein ✓" |
| Scheduler question | One sentence | Answerable with one word or number |
| Morning tip / night wrap-up | About 40–60 words | 3 bullets: good, short, tomorrow |
| Weekly report | Under 300 words | Chart + table + 3 takeaways |
| Voice message | Under 30 seconds | Main point only |

**Tone rules:**

- Straight to the point; no preamble, flattery or filler. If "OK, got it" is enough, that's the reply.
- Wherever there are numbers or comparisons, a table or chart instead of text.
- At most one recommendation or one question per message.
- Supportive, never blaming; explain a weight spike with its likely cause.
- Each person's message preferences (text or voice, times) come from their profile.
- Internal docs and prompts are written in English; user-facing messages follow each person's language.

## Next steps

- [ ] Write the master prompt
- [ ] Write a sub-master prompt for each module
- [ ] Write task prompts (food photo, morning message, night wrap-up, weekly report)
- [ ] Design exact scheduler times and logic
- [ ] Decide architecture: Telegram bot, where memory lives, phone and watch sync

## Sources

- [What Matters in Weight Loss? Self-Monitoring (JMIR)](https://pmc.ncbi.nlm.nih.gov/articles/PMC5446667)
- [Self-monitoring with Lose It! (PMC)](https://pmc.ncbi.nlm.nih.gov/articles/PMC8319781)
- [Patterns of Success: Online Self-Monitoring (PMC)](https://pmc.ncbi.nlm.nih.gov/articles/PMC4993110)
- [Self-monitoring and motivation (BMC Public Health)](https://pmc.ncbi.nlm.nih.gov/articles/PMC10826064)
- [Sleep and Weight Loss Interventions: Systematic Review](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC13460920/)
- [MacroFactor Algorithm Accuracy](https://macrofactor.com/algorithm-accuracy/)
- [MacroFactor Weight Trend](https://help.macrofactorapp.com/dashboard/weight_trend/)
- [The Plateau Problem](https://www.aol.com/articles/plateau-problem-why-fat-loss-020000945.html)
- [ZOE: Weight loss plateau](https://zoe.com/learn/app/weight-loss-plateau)