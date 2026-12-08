# Send Apple Health data to Mizan (free iOS Shortcut)

Mizan can read your daily steps, active minutes, sleep and weight from Apple Health. You set up a Shortcut on your iPhone that sends yesterday's numbers to Mizan every morning. It's free and takes about 5 minutes.

## 1. Get your token

In Telegram, send **/health** to the bot. It replies with:

- your **token**, a long random code; keep it private, it works like a password;
- the **Shortcut address**, ending in `/health/ingest`.

Sending /health again makes a new token, and the old one stops working.

## 2. Build the Shortcut

Open the **Shortcuts** app, tap **+**, and add these actions in order. Search for each one by name.

1. **Date**: set it to *Current Date*.
2. **Adjust Date**: *Subtract 1 day* from the Date. Rename the result `Yesterday`.
3. **Find Health Samples**, for steps:
   - type *Steps*, *Start Date is in the last 1 day*;
   - group by *Day*, sorted by *Start Date*, limit 1.

   Then add **Calculate Statistics**, *Sum*, and rename the result `Steps`.
4. Repeat step 3 for **Exercise Minutes**, and name the result `ActiveMinutes`.
5. Repeat step 3 for **Sleep Analysis**, using *Asleep* samples (not *In Bed*). Add **Calculate Statistics**, *Sum* of *Duration* in *hours*, and name the result `SleepHours`.
6. **Find Health Samples** for *Weight*, *latest 1* sample, in *kg*. Name the result `WeightKg`.

   If you don't weigh yourself on a smart scale, skip this action and leave `weight_kg` out in the next step.
7. **Format Date**: format `Yesterday` with the custom format `yyyy-MM-dd`.
8. **Get Contents of URL**:
   - **URL**: the Shortcut address from /health.
   - **Method**: POST.
   - **Headers**: `Authorization` = `Bearer YOUR-TOKEN`. That is the word *Bearer*, a space, then the token.
   - **Request Body**: JSON, with these fields:
     - `date` (Text) = the formatted date
     - `steps` (Number) = `Steps`
     - `active_minutes` (Number) = `ActiveMinutes`
     - `sleep_hours` (Number) = `SleepHours`
     - `weight_kg` (Number) = `WeightKg`

Every field except `date` is optional. Send only what you have.

## 3. Run it every morning

Go to Shortcuts, then **Automation**, then **+**, then **Time of Day**. Pick a time after you usually wake up, choose **Daily**, and select **Run Immediately**. Then pick your Shortcut.

## What Mizan does with it

- Steps, active minutes and sleep replace anything you typed for that day, because the phone is more exact.
- Weight is saved as a weigh-in at 07:00 that day, and your trend weight updates.
- Your morning check-in stops asking about anything that already arrived.

## If something goes wrong

The Shortcut shows Mizan's answer:

- `{"ok": true, "stored": [...]}` means it worked.
- **401** means the token is wrong or was replaced. Send /health again and paste the new token.
- **422** means a number is outside the range Mizan accepts (for example steps above 200,000), or the date is more than 7 days old or in the future.
