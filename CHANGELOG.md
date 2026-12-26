# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.10.0] - 2026-12-26

### Fixed
- Precipitation totals were several times too low. ČHMÚ publishes the amount
  fallen in each 10 minutes, but the sensor passed the newest amount off as a
  running total, so Home Assistant counted only the rises between readings. In
  November 2026 the station Plzeň, Mikulka measured 39 mm and Home Assistant
  showed under 5.

### Changed
- The **Precipitation** sensor now shows the rain since local midnight. The
  amount of the newest 10 minutes, its state until now, moved to the
  `last_10_minutes` attribute: automations that asked "is it raining" by
  comparing the state with zero should read the attribute instead.

### Added
- Hourly precipitation statistics, `chmu:{station}_precipitation`. The past
  year is filled in from the ČHMÚ archive in the background on the first start
  (about 30 MB for a full weather station, once), and so is any later time Home
  Assistant was off. The sensor's own older statistics stay as they were
  recorded; use the new ones for history.

## [1.9.0] - 2026-11-27

### Added
- ČHMÚ weather warnings (výstrahy SIVS) for the station's ORP (#36). Each
  station gets a **Weather warning** binary sensor (on while a warning is in
  force, every warning that has not ended in its `warnings` attribute, the
  outlook in `outlook`), a **Warning level** sensor (`none`, `yellow`,
  `orange`, `red`), an **Active warnings** sensor naming what is in force in
  ČHMÚ's words ("Ledovka, Silný vítr", most severe first) and a
  **Warning change** event entity that fires `issued`
  as soon as ČHMÚ issues a warning, usually hours before it starts, and
  `cancelled` when one is dropped early. States switch at each warning's exact
  onset and end. The message is polled every 5 minutes and downloaded only
  when ČHMÚ issues a new one, once for all stations; the open data archive
  stands in when the primary file is unavailable, and a short outage of both
  keeps the last message instead of making the entities unavailable.
- The ORP comes from the station's coordinates and ORP boundaries shipped with
  the integration (ČÚZK RÚIAN, CC BY 4.0). **Configure** on the integration
  picks another ORP for a home across the border from its station. Stations
  set up earlier look their coordinates up once.

### Fixed
- Adding a station while the ČHMÚ station list cannot be downloaded no longer
  offers a built-in list of three stations and pre-selects the "nearest" of
  them. The form now says the list could not be loaded and tries again on
  submit. One of those three also had the wrong id: "Brno-Tuřany" was 11782,
  which is Mošnov (Brno-Tuřany is 11723), so choosing it set up Mošnov.

## [1.8.1] - 2026-10-14

### Fixed
- Today's daily tile no longer loses its low from about noon onwards. The
  model's overnight minimum covers 18Z-06Z, so only the 00Z run carries one for
  today; the 06Z, 12Z and 18Z runs left it empty, and Home Assistant's weather
  card then printed the high twice. Once the night is over, the low is now the
  minimum the station actually measured between 00Z and 06Z - a measurement,
  not an estimate. Later days are unchanged.

### Documentation
- README: a "How far ahead" table explaining why the forecast reaches 62-70
  hours hourly and 3 days daily, and why nothing past that is offered; shorter
  feature sections; screenshots retaken on Home Assistant 2026.10.

## [1.8.0] - 2026-09-27

### Added
- Every 10 minute measurement is now kept, as hourly statistics. ČHMÚ measures
  every 10 minutes but rewrites a station's file only once an hour, adding the
  previous hour's six rows at once, and only the newest row can become a sensor
  state - so five of every six measurements were downloaded and dropped, and
  the history graph sat flat for an hour and then jumped.

  Those rows are now folded into one row per hour carrying the real mean,
  minimum and maximum, and imported as external statistics under
  `chmu:{station}_{element}` for temperature, humidity, pressure, wind speed
  and wind direction (circular mean). Add them to a Statistics graph card.
  Precipitation is not included yet: whether a ČHMÚ 10 minute row is the
  amount fallen in those 10 minutes or a running total is still unsettled.
  Without a recorder the sensors work as before and only the statistics are
  skipped, with a warning (#18).

## [1.7.3] - 2026-09-17

### Fixed
- The published forecast is no longer up to a day behind the model. The
  publishing workflow ran four fixed slots placed on the assumption that an
  ALADIN run reaches opendata 75 minutes after its 00/06/12/18Z reference hour;
  measured on the directory listing the lag is three to four and a half hours
  and it drifts by an hour from one cycle to the next, so the slots never
  tracked publication. GitHub delaying scheduled runs by hours covered for that
  most of the time and stopped covering for it once: a slot started eight
  minutes before the 18Z run finished uploading, took the 12Z run instead and
  left it served overnight - a run old enough to carry two days rather than
  three, which the frontend discards outright.

  The schedule no longer tries to predict when a run appears. It looks every
  hour, and the build asks the site which run it is already serving and stops
  before the download when opendata has nothing newer, so a new run is
  published within an hour of appearing and a delayed job costs the wait rather
  than the cycle.

## [1.7.2] - 2026-09-17

### Fixed
- The daily forecast tab no longer spins from the day after a model run is
  published until the next one lands. Home Assistant's frontend discards any
  forecast of two entries or fewer and renders the tab as a spinner instead, so
  a forecast has to carry at least three days to be shown at all. A 72 hour
  ALADIN run launched at 12:00Z reaches 14:00 local on its last day and
  publishes no 12 hour maximum for it, and that day was dropped for want of a
  high - one hour short of the 15:00 test - leaving exactly two days.

  A day that is not today now only has to be covered to 13:00 local for its
  hourly rows to stand in for the missing maximum. Such a day runs from
  midnight to wherever the model stops, so the one thing the 15:00 test was
  guarding against - today's rows being an evening suffix of hours that have
  already cooled - cannot arise there; today is still held to 15:00. A high
  read off the hourly rows is also no longer allowed to fall below that day's
  own published overnight low, which would draw a tile with its high under its
  low

## [1.7.1] - 2026-09-14

### Fixed
- A forecast download that fails outright is now retried within minutes instead
  of at the next hourly poll, as long as it left nothing to show. The first
  download runs as a background task so it cannot hold up startup, and when it
  failed there was nothing to serve until the hour was up - which the frontend
  renders as a Daily tab spinning for that entire hour. Once a forecast lands
  the interval drops back to hourly, and a failure that leaves a usable forecast
  in place keeps polling hourly too: there is no reason to poll harder than the
  publisher when the card already has something to draw.

  Only a download that did not work is hurried. A forecast that arrives too old
  to use stays on the hourly cadence, because the download did work: until the
  publisher regenerates the file an unchanged one answers 304 and the same
  cached bytes are replayed, so a sooner request would re-parse a document
  already known to be unusable, twelve times an hour, without being able to
  recover any earlier than the hourly poll would

## [1.7.0] - 2026-09-11

### Fixed
- The daily forecast tab no longer spins forever when a model run arrives
  without its 12 hour maxima. A day with no published high used to be dropped,
  so a run missing that one field left no days at all - and Home Assistant
  reports an empty forecast the same way it reports one that has not been
  fetched yet, which the frontend renders as a spinner that never resolves.
  A missing high is now taken from the day's own hourly rows; the published
  12 hour value is still preferred wherever the run carries it. The fallback
  only applies where the hourly rows cover the afternoon from both sides, so
  the current day is not given the temperature of whatever evening hour
  happens to be left - a number that can land below that day's own overnight
  low and draw an inverted tile

### Changed
- Stations no longer suggest an "Outdoors" area. An area name is stored
  verbatim and cannot be translated, so it put an English word above every
  entity regardless of the configured language - and from Home Assistant
  2026.9, which builds entity ids from the area as well, in front of every
  entity id too (`weather.outdoors_plzen_mikulka`). `suggested_area` is also
  deprecated in Home Assistant as of 2026.9. Existing installations keep the
  area they already have; it can be renamed or cleared in Settings → Areas

## [1.6.1] - 2026-09-09

### Fixed
- The forecast publishing job no longer loses a whole model cycle to one
  dropped connection. It makes about fifteen requests to ČHMÚ per run and made
  each of them exactly once, so a single TCP timeout failed the job and left
  the published forecast on the previous run until the next scheduled slot -
  which GitHub delays by up to five hours on top of the six hour interval.
  A failed download is now attempted three more times with a growing backoff,
  and the retrying is bounded so it cannot eat the time the job needs to
  publish. A refusal such as 404 still comes straight back, so the station
  metadata fallback keeps working; 408, 425 and 429 are the server asking to be
  asked again, so they are retried like any other transport failure

## [1.6.0] - 2026-09-09

### Added
- A measurement is only served while it is fresh enough to mean anything: one
  more than 2 hours old logs a warning, and one more than 6 hours old is
  refused, so the sensors go unavailable rather than presenting a stale reading
  as current. A station that stops reporting used to leave its last value
  standing all day
- `measured_at` attribute on every measurement sensor, carrying the time ČHMÚ
  measured the value. A sensor state is stamped with the time of the poll, so
  this is the only place the real age is visible

### Fixed
- Measurements no longer disappear for the first hours of the day (#5). ČHMÚ
  names the 10 minute data file after the UTC day and publishes a new day's
  first chunk only at about 01:02 UTC, while the integration asked for the
  file named after the host's *local* day - so from local midnight until
  03:02 CEST (02:02 CET) every poll 404'd. The file name now follows the UTC
  day and falls back to the previous one, so the sensors keep the last real
  measurement and a restart inside that window no longer leaves the
  integration unloaded
- Station metadata is likewise requested for the UTC day rather than the local
  one, so adding or reconfiguring a station in that window no longer needs a
  second request to succeed
- A malformed response body or a change to ČHMÚ's document shape is reported
  as itself instead of being retried as a missing day and served as yesterday's
  data

## [1.5.0] - 2026-09-08

### Added
- `weather.` entity per station: 72 hours hourly and 3 days daily, from the
  ALADIN CZ_1km model (~1 km grid) sampled at the station's own coordinates.
  Current conditions stay measured; only the condition comes from the model,
  because ČHMÚ stations report no cloud cover
- Per-station forecast data pipeline (`.github/workflows/forecast-data.yml`):
  a scheduled job decodes one ALADIN GRIB run and publishes about 1.5 kB per
  station as a static site, so the integration downloads its own station's file
  instead of ~70 MB of GRIB. Revalidated with an ETag, so an unchanged forecast
  transfers no body
- Day and night conditions from the sun's actual position at the station
- A `Tests` job in CI, which previously ran no tests at all

### Changed
- Forecast age is surfaced rather than hidden: data published more than 18 hours
  ago logs a warning, and a model run older than 48 hours is refused instead of
  being served as a week old forecast
- The forecast and the measurements fail independently - neither outage takes
  the other down - and the first forecast download no longer delays startup

## [1.4.0] - 2026-09-06

### Added
- Support for ČHMÚ automatic stations (`0-203-0-...`), expanding the station
  list from 40 to ~474 stations (#6)
- Station element metadata (`meta2`) is used to offer only stations that
  publish usable 10-minute data

### Changed
- Sensors are created only for elements a station actually measures; existing
  config entries keep all sensors
- Stations sharing a name are disambiguated by station id in the picker
- Measurements a station does not report are omitted instead of reported as
  `None`/`0`

## [1.3.0] - 2026-03-05

### Added
- Weather Description sensor with text forecast from ČHMÚ forecast API
- Full forecast text available as `full_text` extra attribute when exceeding 255 characters
- Forecast update timestamp exposed as `forecast_updated_at` extra attribute

## [1.2.0] - 2026-01-02

### Added
- Pytest infrastructure and initial API test suite
- Pre-commit hook for automated testing

### Fixed
- Metadata fetching now falls back to previous day when current day unavailable (#1)
- Improved reliability in early morning hours when ČHMÚ metadata not yet published

### Changed
- Updated GitHub Actions workflows
- Enhanced documentation (README, ARCHITECTURE, IMPLEMENTATION-SUMMARY)

## [1.1.0] - 2025-11-24

### Added
- HACS Action validation to CI workflow for enhanced integration validation

### Changed
- Specified country to CZ in hacs.json for better regional categorization
- Added *.code-workspace to .gitignore for cleaner repository

## [1.0.2] - 2025-11-17

### Changed
- Enhanced README with bilingual descriptions (Czech and English)
- Added flag emojis to emphasize Czech audience focus
- Improved documentation clarity about geographic station availability

## [1.0.1] - 2025-11-17

### Fixed
- Fixed manifest.json key ordering for hassfest validation
- Fixed hacs.json format (removed invalid fields)
- Added local linting and validation tools
- Added pre-commit hooks for automatic linting
- Simplified CI workflow (Lint + Hassfest)

## [1.0.0] - 2025-11-17

### Added
- Initial release of ČHMÚ Weather integration
- Config flow for easy UI-based configuration
- Sensor entities for ČHMÚ weather data
- Support for Czech Hydrometeorological Institute API
- HACS integration support
- Automated GitHub Actions for validation and releases
