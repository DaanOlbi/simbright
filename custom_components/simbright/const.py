"""Vaste waarden van SimBright."""

DOMAIN = "simbright"
PLATFORMS = ["sensor", "switch"]

CONF_DEVICES = "devices"
CONF_PERSONS = "persons"
CONF_AWAY_ENTITIES = "away_entities"

CONF_AWAY_MATCH = "away_match"
CONF_AWAY_DELAY = "away_delay"
CONF_ON_RETURN = "on_return"
CONF_LINGER = "linger"
CONF_VARIATION = "variation"
CONF_SPREAD = "spread"
CONF_WINDOW_START = "window_start"
CONF_WINDOW_END = "window_end"

CONF_KEEP_DAYS = "keep_days"
CONF_ENOUGH_DAYS = "enough_days"
CONF_FREE_DAYS = "free_days"
CONF_DAY_START = "day_start"
CONF_MIX = "mix"
CONF_FALLBACK = "fallback"
CONF_WAKE = "wake"
CONF_BEDTIME = "bedtime"

CONF_TYPES = "types"
CONF_AREAS = "areas"
CONF_FLOORS = "floors"
CONF_LABELS = "labels"
CONF_GROUPS = "groups"
CONF_EXCLUDE = "exclude"
CONF_SETTINGS = "settings"
CONF_NAME = "name"

CONF_DEVICE_SETTINGS = "device_settings"
CONF_MAX_ON = "max_on"
CONF_FOLLOW_SUN = "follow_sun"
CONF_ONLY_DARK = "only_dark"
CONF_BRIGHTNESS = "brightness"
CONF_MEDIA = "media"
CONF_SOURCE = "source"
CONF_VOLUME = "volume"
CONF_ON_ENTITY = "on_entity"

MATCH_ALL = "all"
MATCH_ANY = "any"
RETURN_OFF = "turn_off"
RETURN_LEAVE = "leave"
DARK_YES = "yes"
DARK_NO = "no"
SUN_LEARN = "learn"
SUN_ALWAYS = "always"
SUN_NEVER = "never"
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# Wat geldt zolang de gebruiker niets anders kiest.
DEFAULTS = {
    CONF_AWAY_MATCH: MATCH_ALL,
    CONF_AWAY_DELAY: 60,
    CONF_ON_RETURN: RETURN_OFF,
    CONF_LINGER: 10,
    CONF_VARIATION: 12,
    CONF_SPREAD: 120,
    CONF_KEEP_DAYS: 56,
    CONF_ENOUGH_DAYS: 7,
    CONF_FREE_DAYS: ["sat", "sun"],
    # Een late avond hoort bij de dag waarop hij begon.
    CONF_DAY_START: "04:00:00",
    CONF_MIX: True,
    CONF_FALLBACK: True,
    CONF_WAKE: "07:00:00",
    CONF_BEDTIME: "23:00:00",
}

DEVICE_DOMAINS = ["light", "switch", "cover", "media_player"]
AWAY_DOMAINS = [
    "alarm_control_panel",
    "binary_sensor",
    "calendar",
    "input_boolean",
    "schedule",
    "switch",
]
DEVICE_TYPES = ["light", "cover", "switch", "tv", "speaker"]
TV_CLASSES = ("tv", "projector")
SUBENTRY_SELECTION = "selection"
SAVE_DELAY = 300
RECHECK_DELAY = 5

SERVICE_PREVIEW = "preview"
SERVICE_FORGET = "forget"
