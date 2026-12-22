# Daily data report of the campaign

Code: `analysis/daily_report.py`. Tests: `tests/test_daily_report.py` (synthetic days with
faults put in on purpose, both data sources, a local fake Telegram).

Every evening it makes **one A4 page** about the newest day of data and, if Telegram is set
up, sends a **short message plus the PDF** to the same chat as the SCADA alerts. It only
reads the data; it never changes a logger file or the historian, and it does not touch the
firmware.

```
logger SD card  -->  copy to a folder  -->  daily_report  -->  out/daily/<date>/NASIM_daily_<date>.pdf
   (or the SCADA historian)                      |
                                                 +--> Telegram: message + PDF
```

## 1. Run it

| How | Command |
|---|---|
| Windows, double-click | `daily-report.bat` |
| Any computer | `python -m analysis.daily_report --data <folder with YYYYMMDD.csv>` |
| A chosen day | add `--date 2026-12-16` |
| From the SCADA historian | `python -m analysis.daily_report --db out/scada/historian.sqlite` |
| Send to the phone | add `--telegram` (the .bat adds it when `scada/telegram.local.json` exists) |

`daily-report.bat` reads the data folder from the first line of `daily-report.cfg` (create it
next to the script, for example `D:\sd_copy`); without the file it uses `data\raw`.

Every evening by itself (Windows Task Scheduler, 18:30, run once in a terminal):

```
schtasks /Create /TN "NASIM daily report" /SC DAILY /ST 18:30 /TR "cmd /c set NASIM_NO_OPEN=1 && \"C:\path\to\pv-project\daily-report.bat\""
```

The computer must be on at 18:30 and must have the day's data (SD card copied, or the SCADA
running on the live serial link).

## 2. What is on the page

| Block | What it tells you |
|---|---|
| Verdict | GOOD, CHECK or PROBLEM, and the reasons in one line |
| Data received | rows between 06:00 and 18:00 against one row every 10 s (4320) |
| Gaps | every hole of 1 min or more with its start and end; restarts of the board |
| Hottest module | highest module temperature of the day, its time and the air temperature then |
| Module above 60 °C | how long the module was above 60.0 degC between 06:00 and 18:00 (10 s per row), and which back sensors were left out |
| Plots | sun (with the clear-sky model curve), module and air temperature, module power; red bands = no data, violet bands = thermal spikes, dotted line = a back sensor that is left out |
| Sensor checks | one line per sensor group with a coloured dot and, if not green, what to look at |
| Thermal spikes | the day's spikes (rise of 3 degC or more in 10 min) with size and likely cause, from `analysis/events.py`, the paper's labelling |
| Footer | how long the board's spike detectors ran short of back sensors, energy of the day, irradiation, campaign totals so far |

With 5 min or more not measured, a maximum, a sum or the time above 60 °C is only what was seen: it
then reads "≥" on the page and "at least" in the message ("not seen" when the time is zero).

Files in `out/daily/<date>/`: the PDF, a PNG of the same page, `summary.json` (every number),
`spikes.csv`, `telegram.txt` (the message), `sent.json` (written once it was sent;
`sent-so-far.json` for a report sent while the day was still running).

## 3. The checks and their limits

All limits are **screening limits for a daily look `[ASSUMPTION]`**, constants at the top of
`analysis/daily_report.py` (the two for a back sensor far from the others: `config.py`). They are
not sensor specifications and not results.

| Check | Yellow (look at it) | Red (problem) |
|---|---|---|
| Rows received | below 98 % | below 90 % |
| Longest gap | 5 min or more | 30 min or more |
| Valid readings per channel | below 98 % | below 90 % |
| Rows with at least one good back sensor | below 98 % | below 90 % |
| Back sensor far from the others | more than 3 degC from the median of the five for 20 min or more in total: left out all day | |
| Back sensor frozen | no change for 30 min while the others moved 1 degC | |
| Air temperature | outside 0..55 degC | |
| Pyranometer at night | more than 10 W/m2 | |
| Day's irradiation / clear sky | above 1.15 | |
| Module voltage / current | outside -0.5..25 V / -0.3..6.5 A | |
| Battery minimum (all 24 h) | below 11.8 V | below 11.0 V |
| Logger box temperature | above 60 degC | above 70 degC |
| Logger health | fault bits, restarts, rows without clock time, slow rows, rows waiting for the card | rows lost (`ring_dropped`) |

Notes:
- **Module temperature** (hottest module, time above 60 degC, blue line, spikes) is the mean of
  the back sensors that count:
  - Not on a row where the sensor gives no value or the logger marks it as bad (`probe_flag`),
    the same as the SCADA tile.
  - Not on the whole day when the sensor was more than 3 degC from the median of the five for
    20 min or more that day (`PROBE_OFF_C`, `PROBE_OFF_S`). The logger's mark is not enough
    here: it comes 20 to 40 min late, or never when a loose sensor comes and goes, and a mean
    that changes its sensors in the middle of a day has a step that looks like a spike.
  - When fewer than 3 sensors would be left, none is left out for the whole day.
  - A sensor that is wrong by less than 3 degC, or for less than 20 min, still counts.
- **Spike detectors** in the footer: what the board's own detectors did, by the logger's marks, with
  the sun up (above 50 W/m2). After a still night the logger can mark a healthy sensor as stuck;
  before sunrise that changes nothing, so it is not counted.
- The 60 degC is `T_HOT_C` in the code. It is a round number to compare days with, not a
  limit: it changes no colour and no verdict.
- **Power** on the page is what the charge controller takes from the module, not the
  module's maximum power (docs/STATUS.md section 2). It is shown to see that the module is
  connected and working, not to judge cooling.
- The **historian** does not store `cycle_ms`, and has `bat_V`, `T_encl` and `probe_flag` only since
  2026-12-20: with `--db`, what is missing reads "not recorded". The SD-card files have everything.
- A day that is still running is judged up to the time of the run.

## 4. Telegram

Same bot, same config file and same client as the SCADA alerts (`scada/notify.py`,
`docs/scada/telegram.md`); only the PDF upload (`sendDocument`) is added here. The token is
never printed.

- One report per day of data. A second run the same day says "already sent"; `--resend`
  sends again. A report sent while the day is still running says "so far" and does not hold
  back the one of the evening. A run between midnight and 06:00 is about the day that ended.
- If the newest data is older than that day, the message says so ("Copy the SD card or check
  the logger").
- Synthetic or replayed data (a folder made by `scada.replay` / `scada.demo_data`, or a
  replay historian) is **not sent**, unless `--allow-test`; the message then starts with
  `TEST, not measurements`.
- If the text went out but the PDF upload failed, the day is not marked as sent, so the next
  run sends both again.

Example:

```
PV rig daily report 2026-12-16: PROBLEM
Data: 94.7% of 06:00-18:00 (4092/4320 rows), longest gap 35 min at 11:05
- Module back T1-T5: T3 left out all day: 24 min over 3 degC from the others, first at 10:05
- Battery: down to 11.60 V at 06:00; the logger runs from this battery
- Logger box temperature: 63 degC at 12:00: shade or ventilate the box
Sun: peak at least 845 W/m2, at least 4.98 kWh/m2
Module: max at least 53.7 degC at 12:39 (air 30.8)
Module above 60 degC: not seen (38 min not measured)
Spikes: none (2 smaller rises)
Campaign: day 2, 2 spikes so far
```
(numbers from the synthetic test days, not measurements)

## 5. Try it without the rig

```
python -m scada.demo_data                      (needs the synthetic paper run, see docs/scada/README.md)
python -m analysis.daily_report --data out/scada/demo_source
```
