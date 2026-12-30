"""Vaste waarden van SimBright."""

from datetime import time

DOMAIN = "simbright"
PLATFORMS = ["sensor", "switch"]

CONF_DEVICES = "devices"
CONF_PERSONS = "persons"
CONF_AWAY_DELAY = "away_delay"
CONF_VARIATION = "variation"
CONF_LINGER = "linger"
CONF_WAKE = "wake"
CONF_BEDTIME = "bedtime"
CONF_PLAYERS = "players"
CONF_MEDIA = "media"
CONF_SOURCE = "source"
CONF_VOLUME = "volume"
CONF_ON_ENTITY = "on_entity"

DEFAULT_AWAY_DELAY = 60
DEFAULT_VARIATION = 12
DEFAULT_LINGER = 10
DEFAULT_WAKE = "07:00:00"
DEFAULT_BEDTIME = "23:00:00"

DEVICE_DOMAINS = ["light", "switch", "cover", "media_player"]

# Een woondag loopt van 4 uur tot 4 uur, zodat een late avond bij de juiste dag hoort.
DAY_START = time(4, 0)
KEEP_DAYS = 56
ENOUGH_DAYS = 7
SAVE_DELAY = 300

SERVICE_PREVIEW = "preview"
