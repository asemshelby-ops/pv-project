# Daily logging and cleaning protocol

Status: first version, 2026-11-11; changed 2026-12-23: how to check the logger (§2a), press the
button (§3) and take out and copy the card (§5, §6). Applies from the first outdoor day. Times on the log
sheet are **local time read from a phone**; the logger and `/markers.csv` are in UTC
(local − 3 h). The analysis joins them through the marker number.

## 1. Why cleaning is in the protocol

Dust lowers the power and changes how the glass heats, and its drift over weeks is far
larger than the 1–2 % effect of a spike (literature doc §3.1). A module cleaned at a
known time every day keeps soiling out of the comparison between days. Cleaning also
cools the glass, so the minutes after it are excluded from the spike statistics.

Schedule `[ASSUMPTION]`: the module glass **and** the PYR20 dome, **once every day**,
before 07:30 local, plus nothing extra after a dust storm (the next morning's cleaning is
the answer to it). Daily is a choice for a dusty site, not a measured need; §9 gives the
check that can show later whether it is more than needed. Soiling itself is not studied.

## 2. Every morning (before 07:30 local, sun still low)

**With you every time:** phone, log sheet and pen, water and cloths, and a **spare microSD card** (up to 32 GB, FAT32),
tried once in this logger and then emptied.

1. Look at the rig: stand, tilt, cables, sensor covers, PYR20 dome, load heatsink. Note
   anything that changed.
2. Check the logger: read two rows and look for the sixteen zeros (§2a: about 2 minutes with a laptop on the USB, 5 with
   the card).
3. Press the **marker** button once (how: §3). Write the time and "cleaning start" on the log sheet.
4. Clean the module glass with distilled or RO water and a clean microfibre cloth: wet,
   wipe top to bottom, dry with a second cloth. No detergent, no abrasive, no pressure
   washer `[ASSUMPTION: no manufacturer cleaning guidance is available for this module]`.
   Do not wet the back sheet or the sensors.
5. Wipe the PYR20 dome with a damp cloth, then dry.
6. Press the marker once more: "cleaning end".
7. Write the sky condition and anything unusual (dust storm overnight, dew, birds).
8. Once the lamp is fitted (`BRINGUP.md` §15): lamp on, write the time.

Data from the cleaning start until 30 min after the cleaning end is excluded from spike
statistics and detector scoring (`03-spike-definition-and-metrics.md` §4).

If a day is skipped, write "not cleaned" on that day's sheet. Never leave it blank.

**Dust storm.** When a dust storm or a visible dust film is noticed (during the day, or
in the morning for the night before): press the marker and write a line with the event
`dust storm` (notes: when it started, how it looks). Do **not** clean at once in the
middle of the day; clean as usual the next morning. The analysis flags that day and every
day after it up to the next logged cleaning (§9).

## 2a. Is the logger fine? Two rows tell it

**Get two rows**, one of these ways:

- Laptop on the logger's USB, `arduino-cli monitor -p COM3 -c baudrate=115200`, wait 20 seconds. Opening it can
  restart the logger: no harm, one more `boot` line in `/events.csv`. **Only after the USB check** in
  `firmware/BRINGUP.md`, "Before logging": here the laptop and the 5 V converter both feed the board.
- Or without USB: switch the logger off (§5), put the card in the laptop, open the day file with the highest number
  (`YYYYMMDD.csv`) and look at the last two rows (Excel: Ctrl+End; the sixteen zeros are the columns Y to AN). **Close it
  without saving.** The last row must be from the moment you switched off. An old one: look in `nodate.csv`, the clock
  gave no time. Card fully back in, switch on.

**A healthy row** (made by the logger's program on a PC, not a measurement):

```
2026-12-02,07:00:10,30.1115,30.2116,30.3117,30.4118,30.5119,20.10,20.00,102,10.0208,1.0104,10.1249,NaN,0.010000,0,NaN,controller,0,10353,0,,,800,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,878,12.800,off,,,40.00,0
```

- It starts with the time: the phone's time **minus 3 hours**, at most a few seconds off. **No time there** (the row
  starts with two commas): press the button once when the phone's minute changes, write that minute on the sheet
  ("other: no time"), leave the logger on and call the team. With that press the rows can be dated later (§8).
- Then the five temperatures of the module. An empty place there = that sensor gives nothing.
- `800` is the PYR20 in millivolts (yours differs). After it come **sixteen zeros**. That is the check:

| Place after the millivolts | What it counts | If it is not 0 |
|---|---|---|
| 1st (`sens_fail`) | what failed at **this** row | `4096` = the card alone. Any other number = a sensor: see which place below grows |
| 2nd to 8th | rows without back sensor T1 … T5, T6, T7 | grows from row to row: that sensor fails now, look at its plug and cable. Stays the same: it failed earlier and is fine now; write it on the sheet |
| 9th to 13th | the same for air sensor, clock, hub (the small board where the sensor wires meet), current sensor, PYR20 | the same. The first three grow together: one of them blocks the wires they share. Switch the logger off (§5, a USB cable out too), wait 10 seconds, switch it on |
| 14th | rows that the card did not take | the same |
| 15th (`ring_rows`) | rows that wait inside the logger because the card is out or refuses | Card loose? Push it in: the number must go down (up to an hour). **It was in all the time: it refuses. Put the spare card in now (§5)**, the waiting rows go to it. There is room for about 10 hours, then the oldest rows are lost first |
| 16th (`ring_dropped`) | rows that are lost | write the number on the sheet and tell the team the same day. It goes back to 0 when the waiting rows are on the card; the loss then stands in `/events.csv` (§6) |

- After the sixteen comes how long the row took (`878` ms), then **the battery voltage** (`12.800`). Empty = its sensor is
  silent, and none of the sixteen counts that: tell the team. Below 11.8 in the morning = nearly empty `[ASSUMPTION]`:
  the lamp stays off, tell the team the same day.
- The very last number is 0 too. Not 0 = a back sensor reads unlike the others. After a still night that is often a false
  alarm (`docs/known-issues.md`): look again in the evening, and check that sensor's tape if it is still not 0.

The counters start again at 0 with every restart. What happened before stands in `/events.csv` on the card (§6).

## 3. During the day

- Every deliberate action near the rig gets a marker press and a log-sheet line: a test
  starting or ending, touching a cable, a person standing in front of the module.
- One marker press = one line on the sheet. The marker number is counted from the first
  press of the day (1, 2, 3 …). The meaning stands on the sheet, not in the button.
- **How to press: once, for about half a second, and at least 3 seconds before the next press.** Two or three quick
  presses, or a hold of 2 seconds, make **one** row with another code (`tank_refilled`, `shade_cloth_on`,
  `shade_cloth_off`). Those codes are for the days with the pump (`BRINGUP.md` §16). Every single press is
  called `panel_cleaned` in the file, whatever it was for: that is fine.
- If the button was pressed by mistake, still write the line: "accidental".

## 4. Controlled tests

Purpose: spikes of known cause, because natural ones may be rare in clear weather.
Between 09:00 and 15:00 local, on a day without natural clouds if possible. Leave at
least 45 min between the end of one test and the start of the next (about 7 thermal time
constants), so the module is back in equilibrium.

| Test | Procedure | Expected `[EST, CLAUDE.md]` | Marker lines |
|---|---|---|---|
| Mesh (irradiance) | ≈ 20 % shade mesh over the module **and** the PYR20, held ≥ 10 cm above the glass, 20 min; then remove in one movement | after removal: ≈ 3 °C in 6 min, ≈ 4 °C in 10 min | "mesh on", "mesh off" |
| Windbreak (non-irradiance) | board upwind of the module on a breezy day, not shading the module or the PYR20, 20 min; then remove | a rise while it is up, at flat irradiance; size depends on the wind | "windbreak on", "windbreak off" |
| Negative control | shade the module for < 1 min with a board, or wave a hand over the PYR20 | no spike, no alarm | "negative control" |
| γ run | `02-gamma-from-iv.md` §2 (opaque board, 25 min, then uncover) | ≈ 20 °C rise; not a spike test | "gamma shade on", "gamma uncover", "gamma end" |

Rules: write the wind as felt (calm / light / breezy) for every windbreak test, since
there is no anemometer. Never use an opaque cover for a spike test. Measure the mesh's
real attenuation once from the PYR20 reading (before / under the mesh) and record it.

Planning number: ≥ 50 spikes for training and ≥ 20 held out (PROJECT_STATE §3). At 3–4
tests a day this takes about four weeks of test days, spread over the campaign so that
train, validation and test days all contain tests.

## 5. Every evening (after 18:00 local)

1. Read two rows (§2a): the logger still runs, sixteen zeros. On the first evening do it without fail.
2. Once the lamp is fitted: lamp off, write the time. It can empty the logger's battery in one night (`BRINGUP.md` §15).
3. Photograph the day's log sheet. File name: `logsheet_YYYY-MM-DD.jpg`.

**Taking the card out** `[REC]`: on the first three evenings, then once a week, and when §2a says so. (Every evening if you
want the daily report, `docs/daily-report.md`.)

1. A laptop's USB cable out first. Then unplug the 5 V lead between the converter (it makes 5 V from the battery) and the
   ESP32 board. **Never the battery's wires or fuse**: the charge controller needs the battery for as long as the module
   is connected (`BRINGUP.md` §15).
2. Rows that still wait inside the logger (15th number, §2a) do not get lost: they stay in it, also without power, and go
   to the card that is in next. They are only missing in today's copy.
3. Copy the card (§6). Put it back, or the spare one if this one refused. Fully in, and in the separate card board, not in
   a slot of the ESP32 board. Plug the 5 V lead in, read two rows (§2a).

## 6. Every week

| Check | How | Record |
|---|---|---|
| Copy the data | see below | date, number of files |
| What happened | Open `/events.csv` and look at the last week for `file_bad` (test or change the card), `ring_full` and `ring_flushed` with more than "0 given up" (rows lost), `ring_error` (the memory inside the logger does not answer: rows without a card are lost), `ring_formatted` (after the first start: the internal flash was damaged, rows may be lost), `sensor_fail`, and `boot` with `BROWNOUT` (the supply dips) or `TASK_WDT` / `PANIC` (the program stopped). | what was found |
| RTC offset | Compare the UTC time of a fresh row with the PC's UTC clock (PC synced to internet time); a row is written every 10 s, so compare the moment it appears. Without a laptop on the USB: press the button when the phone's minute changes, write the line "sync event", and compare it with `/markers.csv` later. | offset in seconds, to 1 s. Set the clock again only if it is more than 5 s off (`BRINGUP.md` §2), and write the time of it |
| Row count | Each full day should have ≈ 4320 rows between 06:00 and 18:00 local: "Data received" on the daily report (`docs/daily-report.md`). | days below 95 % |
| Tilt and azimuth | Inclinometer on the module frame and on the PYR20 bracket; compass app corrected to true south. | degrees; flag any change above 1° |
| Sensors | Tape and covers of T1..T5 still tight; BME280 shield clean; PYR20 level with the module. | photo if anything was fixed |
| Load (once fitted) | Heatsink and resistor connections, no discoloration; cable lugs tight. | — |

**Copying the card**

1. A **new folder** in `data/raw/`, named by date and card, for example `2027-01-07_card1`. Never over an older copy.
2. Copy **everything** on the card into it, not only the day files: a damaged file goes on in a second one (`NAME_2.csv`),
   and the PC programs read both.
3. A second copy in another place. Never edit the copies. Make a SHA-256 list (in Git Bash: `sha256sum * > SHA256SUMS`).
4. Delete nothing from the card and do not format it until the campaign is over (never before both copies are there): a day
   takes about 1.8 MB. So the newest copy holds every day, and it is the one folder for the PC programs
   (`--data data/raw/2027-01-07_card1`; for `daily-report.bat` write the path in `daily-report.cfg`).
5. **After a change of card** the newest copy no longer holds every day. Make one folder for the PC programs: all files of
   the old card's last copy, then the files of the new card's newest copy. A name that is already there gets the next
   number: `markers_2.csv`, `20270107_2.csv`, then `_3` and so on up to `_9`. **Never answer "replace"** when Windows asks.

## 7. Day validity (decided by the analysis script, not by hand)

A day enters the statistics when: the cleaning was logged; ≥ 95 % of rows are present
between 06:00 and 18:00 local; no sensor is missing for more than 5 min; the log sheet
exists. Days that fail are listed in the paper with the reason.

## 8. Log-sheet template (one page per day — paper, or the same columns in a phone note)

```
PV rig daily log                      Date (local): ____-__-__     Observer: __________

Morning check   time: __:__    sixteen zeros?   Y / N     notes: ____________________
Cleaning        start __:__  (marker #__)   end __:__  (marker #__)   or  NOT CLEANED
Lamp            on __:__   off __:__
Sky at start    clear / haze / dust / scattered cloud / overcast
Wind as felt    calm / light / breezy

One line for every press, in the order of the presses. Line 1 = the first press of the day, whatever it was for.

 #  | local time | event type                                   | notes
----+------------+----------------------------------------------+---------------------------
 1  |   __:__    |                                              |
 2  |   __:__    |                                              |
 3  |   __:__    |                                              |
 4  |   __:__    |                                              |
 5  |   __:__    |                                              |
 6  |   __:__    |                                              |
 7  |   __:__    |                                              |
 8  |   __:__    |                                              |

Event types: cleaning start / cleaning end / dust storm / mesh on / mesh off /
windbreak on / windbreak off / negative control / gamma shade on / gamma uncover /
gamma end / sync event / maintenance / accidental / other (describe)

Sky during the day (clouds? dust? when?): ____________________________________________
Dust storm today or last night?  N / Y -> marker #__ , line "dust storm" above
PYR20 dome cleaned with the module?  Y / N
Evening check   time: __:__    sixteen zeros?   Y / N     SD copied?  Y / N
Anything unusual: _____________________________________________________________________
```

The `#` column is the marker number of the day: the first press is 1. The analysis script
reads `/markers.csv`, numbers the presses of each local day in order, and joins them to
the typed copy of this sheet (`data/logsheets/YYYY-MM-DD.csv`, columns
`marker,local_time,event,notes`). If the number of lines is not the number of presses, or a time on the sheet is more
than 3 minutes from its press, the script reports it and guesses nothing: then compare the times in the file with
the sheet.

**Rows and presses without a time** (`/nodate.csv`, lines in `/markers.csv` that start with two commas): the script does not
count such a press, so leave its line out of the typed copy and number the others 1, 2, 3 … The time of a row is
the phone's time at that press + (`uptime_ms` of the row − `millis` of the press) / 1000 seconds. This holds only
for rows of the same switching-on.

## 9. Soiling: what the analysis does with these lines (a check, not a result)

Added 2026-11-13. Code: `analysis/soiling.py`; constants `SOIL_*` in `config.py`, all
`[ASSUMPTION]`.

| What | Rule | Output |
|---|---|---|
| Cleaning | every `cleaning start` … `cleaning end` pair, as before: excluded until 30 min after the end | `events.csv`, detector scoring |
| Days after a dust storm | the local day of each `dust storm` line and every following day up to and including the day of the next `cleaning end` (its morning was still dusty). No cleaning since: flagged to the end of the data | column `after_dust` in `day_quality.csv`; a note in `summary.md`. **Flagged, not excluded** |
| Power before and after a cleaning | for each cleaning: median of `power / irradiance` between 11:30 and 12:30 local, on the last day before the cleaning and on the first day after it; rows with G ≥ 600 W/m², power > 1 W, load not off / tripped / sweeping; at least 60 rows each. `change` = after / before − 1; above 3 % it is marked `check` | `soiling_check.csv`; the count in `summary.md` |

How to read the check, and what it cannot show:
- It needs the load. Today (no load, module at open circuit) every line reads "no power".
- The dome and the module are cleaned together, so `power / irradiance` shows dust on the
  module **minus** dust on the dome. Equal dust on both cancels and the check sees nothing.
- With a cleaning every morning the "before" midday is normally a clean day too, so the
  change is one day of dust: expect ≈ 0. A storm that comes in the afternoon and is
  cleaned off the next morning never shows either. The check mainly catches a **skipped**
  cleaning and a slow problem (a dome that is not being wiped, a film that does not
  come off).
- Not corrected for temperature (γ of this module is unknown): `dT_module_C` is given
  next to each line; 5 °C between the two middays is ≈ 2 % by itself `[EST, illustrative
  γ]`.
- A day marked `after_dust` or a cleaning marked `check` is a reason to look at that day,
  nothing more.

**Flagged days stay in the results (decision by Asim, 2026-11-13).** No day is excluded
for dust. Instead `summary.md` reports the main results twice, as a sensitivity check
(section "Sensitivity - with and without the days flagged after a dust storm"; files
`sensitivity_dust_spikes.csv`, `sensitivity_dust_detection.csv`):

| Result | First line (the result of the paper) | Second line |
|---|---|---|
| Spikes: number, per day, median size, count by cause | all days | the same without the `after_dust` days |
| Detection on the test days: spikes, recall, F1, false alarms per day, median delay, per detector | all test days | the test days without the `after_dust` ones |

The detectors are not retrained or retuned for the second line: the same alarms are
scored on fewer days, so the two lines differ only by the days left out. Training and
validation days keep their flagged days in both. If no day is flagged, or no test day is,
the summary says so in one sentence. If the two lines differ by more than the
bootstrap intervals of the main results (Table 2), that is to be stated in the paper.
