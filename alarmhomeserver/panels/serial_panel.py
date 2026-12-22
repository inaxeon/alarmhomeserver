"""
--------------------------------------------------------------------------------
Alarm Home Server
Reverse engineered server for Climax alarm systems
Matthew Millman (inaxeon@hotmail.com)
--------------------------------------------------------------------------------
serial_panel.py:

Interface for CTC-1160 and CTC-8000. Both require a firmware patch before
this can be used. Details TBC.

- CTC-1160 is sold as the Yale HSA6400
- CTC-8000 is sold as the Yale EF-PANEL
--------------------------------------------------------------------------------
This program is free software; you can redistribute it and/or
modify it under the terms of the GNU General Public License
as published by the Free Software Foundation; either version 2
of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; If not, see <http://www.gnu.org/licenses/>.
--------------------------------------------------------------------------------
"""

from __future__ import annotations

import datetime
import logging
import math
import re
import threading
from typing import Callable, Optional

from alarmhomeserver.interfaces import Panel, PanelTransport
from alarmhomeserver.models.alarm import (
    MODE_OPTION_VALUES,
    Device,
    DeviceState,
    DeviceStatus,
    DeviceType,
    LearnedDevice,
    PanelBackendConfig,
    PanelError,
    PanelMode,
    PanelType,
    PanelUser,
    SirenSetting,
    SystemConfiguration,
    WalkNotification,
    mode_options_collection,
)
from alarmhomeserver.models.history_descriptions import HistoryEntry, HistoryEventType
from alarmhomeserver.panels.base_panel import BasePanel

PROTOCOL_VERSION = 1
COMMAND_TIMEOUT_SECONDS = 5.0
USER_SLOTS = 4
MAX_USER_NAME_LENGTH = 10
MAX_DEVICE_NAME_LENGTH = 11

# The type of panel is discovered prefix of the firmware version string
_FIRMWARE_PANEL_TYPES = {"E8K": PanelType.CTC_8000, "E1160": PanelType.CTC_1160}


def serial_panel_type(firmware_version: str) -> Optional[PanelType]:
    return next((t for prefix, t in _FIRMWARE_PANEL_TYPES.items() if firmware_version.startswith(prefix)), None)

CTC_8000_MAX_SIGNAL_STRENGTH = 60
MAX_SIGNAL_STRENGTH = 10

# Delays are held in the panel in units of ten seconds: 0 (disabled) to 70 seconds.
DELAY_STEP_SECONDS = 10
MAX_DELAY_VALUE = 7

MAX_ALARM_LENGTH_MINUTES = 16

_SERVICE_PIN_MESSAGE = (
    "This PIN is used by the alarm home server to control the panel, so it can't be changed or deleted here. "
    "Change it on the panel itself and update the pin setting in config.toml."
)

_NAME_CHARACTERS = re.compile(r"[0-9A-Za-z \"&'*+\-./:]*")

_DEVICE_LINE = re.compile(r"(\d+) ([0-9A-F]{10}|[0-9A-F]{14}|[0-9A-F]{16}|-) (\d+) ([0-4-]) ([0-9A-F]{2}) `(.*)`")
_USER_LINE = re.compile(r"(\d+) (\d{4}) `(.*)`")
_LOG_LINE = re.compile(r"(\d+) (\d+) ([01]) (\d\d):(\d\d) (\d\d)/(\d\d)")

_ARM_DISARM_LOG_TYPES = (15, 16, 17, 18)

# Event log types by (type, restore). Entries with no equivalent here (i.e. door open, line faults) are left out of history.
_HISTORY_TYPES = {
    (0, False): HistoryEventType.MedicalAlarm,
    (1, False): HistoryEventType.EmergencyAlarm,
    (2, False): HistoryEventType.FireAlarm,
    (3, False): HistoryEventType.SmokeAlarm,
    (4, False): HistoryEventType.PanicAlarm,
    (5, False): HistoryEventType.SilentPanicAlarm,
    (6, False): HistoryEventType.Burglar,
    (7, False): HistoryEventType.BurglarPerimeter,
    (8, False): HistoryEventType.BurglarInterior,
    (9, False): HistoryEventType.Burglar24Hour,
    (10, False): HistoryEventType.Burglar,
    (11, False): HistoryEventType.Tamper,
    (11, True): HistoryEventType.TamperRestore,
    (12, False): HistoryEventType.SupervisionFailure,
    (12, True): HistoryEventType.SupervisionOK,
    (13, False): HistoryEventType.PanelACFail,
    (13, True): HistoryEventType.PanelACOK,
    (14, False): HistoryEventType.BatteryLow,
    (14, True): HistoryEventType.BatteryNormal,
    (15, False): HistoryEventType.Disarm,
    (16, False): HistoryEventType.Disarm,
    (17, False): HistoryEventType.Disarm,
    (18, False): HistoryEventType.Disarm,
    (15, True): HistoryEventType.Arm,
    (16, True): HistoryEventType.Arm,
    (17, True): HistoryEventType.Arm,
    (18, True): HistoryEventType.HomeArm,
    (22, False): HistoryEventType.WaterAlarm,
    (23, False): HistoryEventType.JamDetect,
    (23, True): HistoryEventType.NoJam,
    (26, False): HistoryEventType.NoResponse,
    (28, False): HistoryEventType.SilentPanicAlarm,
    (29, False): HistoryEventType.DoorUnlock,
}

# Records about the panel itself (zone 0) have their own history types.
_PANEL_HISTORY_TYPES = {
    HistoryEventType.Tamper: HistoryEventType.PanelTamper,
    HistoryEventType.TamperRestore: HistoryEventType.HubTamperRestore,
    HistoryEventType.BatteryLow: HistoryEventType.PanelBatteryLow,
    HistoryEventType.BatteryNormal: HistoryEventType.PanelBatteryNormal,
}

# Device types as reported by the panel (the TYPE field of 'S' and 'I').
_DEVICE_TYPES = {
    0: DeviceType.KeyFob,
    1: DeviceType.DoorContact,
    3: DeviceType.PIR,
    7: DeviceType.Keypad,
    21: DeviceType.PIR,
    22: DeviceType.Siren,
}

# The order of the fields of the G and H commands.
_EF_PANEL_SETTINGS = (
    "entry_time", "exit_time", "entry_sound", "exit_sound", "door_chime", "dc_open_close", "lcd_backlight",
    "key_tone", "alarm_length", "cu_siren", "jamming_det", "kf_entry", "tamper_alarm", "mobility_check",
    "siren_delay", "warning_beep", "supervision", "final_door",
)
_HSA6400_SETTINGS = (
    "entry_time", "exit_time", "entry_sound", "exit_sound", "door_chime", "lcd_backlight", "alarm_length",
    "cu_siren", "kf_entry", "tamper_alarm", "mobility_check", "siren_delay", "warning_beep", "final_door",
)

_SIREN_SETTING_CODES = {
    SirenSetting.ComfortLed: "L",
    SirenSetting.TamperDetection: "T",
    SirenSetting.EntryExitConfirm: "C",
}

# Added to the exit delay before assuming an arm has completed when no log entry has said so.
_ARM_COMPLETE_GRACE_SECONDS = 15

LogEventCallback = Callable[[Panel, int, int, bool], None]


class SerialPanel(BasePanel):
    def __init__(
        self,
        logger: logging.Logger,
        transport: PanelTransport,
        backend_config: PanelBackendConfig,
        pin: str,
        panel_type: PanelType,
        protocol_version: int = PROTOCOL_VERSION,
        firmware_version: Optional[str] = None,
        log_event_callback: Optional[LogEventCallback] = None,
    ):
        super().__init__(logger, transport, backend_config)
        self._pin = pin
        self._type = panel_type
        self._protocol_version = protocol_version
        # What the web UI shows as the panel's version: the firmware's own version string (e.g. E8KBW17), not the protocol version.
        self._version = firmware_version
        self._log_event_callback = log_event_callback
        self._setting_names = _EF_PANEL_SETTINGS if panel_type == PanelType.CTC_8000 else _HSA6400_SETTINGS

        # Set when the panel replied '* ERROR' to a command which cannot fail: almost certainly the PIN is wrong.
        # Retrying would risk triggering the panel's lockout, so the manager must not.
        self.pin_rejected = False

        self._mode_change_timer: Optional[threading.Timer] = None
        self._special_state_context: object = None
        self._walk_test_notifier: Optional[Callable[[WalkNotification], None]] = None
        self._learned_device_notifier: Optional[Callable[[LearnedDevice], None]] = None
        self._last_learned_device: Optional[LearnedDevice] = None
        self._last_learn_code: Optional[str] = None

        transport.set_message_received(self._on_message_received)

    @property
    def address(self) -> Optional[str]:
        return self.transport.port_name

    @property
    def max_device_name_length(self) -> int:
        return MAX_DEVICE_NAME_LENGTH

    @property
    def max_signal_strength(self) -> int:
        return CTC_8000_MAX_SIGNAL_STRENGTH if self._type == PanelType.CTC_8000 else MAX_SIGNAL_STRENGTH

    def signal_strength(self, rssi: int) -> int:
        if self._type != PanelType.CTC_8000:
            return super().signal_strength(rssi)
        # Scaling the raw RSSI logarithmically seems to work pretty well. We could dig around in the EF-IPBOX firmware for the proper proper approach but eh...
        rssi = max(0, min(rssi, CTC_8000_MAX_SIGNAL_STRENGTH))
        return max(1, min(10, round(10 * math.log1p(rssi) / math.log1p(CTC_8000_MAX_SIGNAL_STRENGTH))))

    def initialise(self) -> bool:
        self._alarm_data_loaded = False
        self._devices = []
        self._users = []
        self._device_states = []
        self._config = SystemConfiguration()

        try:
            self._alarm_data_loaded = self._load_panel_data()
        except Exception:
            self.logger.exception("Failure loading alarm data")

        if self._alarm_data_loaded and self._mode == PanelMode.Disarm:
            # Refresh the clock if disarmed
            self.set_clock(datetime.datetime.now())

        return self._alarm_data_loaded

    def ping(self) -> bool:
        # Periodically send the version command to see if the panel is still there.
        for _ in range(2):
            reply = self.transport.send_command("V ?", "V", COMMAND_TIMEOUT_SECONDS)
            if reply is not None and re.fullmatch(r"V \d+ \S+", reply):
                return True
            if not getattr(self.transport, "is_open", True):
                break
        return False

    def close_connection(self) -> None:
        timer, self._mode_change_timer = self._mode_change_timer, None
        if timer is not None:
            timer.cancel()
        super().close_connection()

    def set_clock(self, now: datetime.datetime) -> bool:
        # The panel has no year and no seconds.
        if not self._succeeded(self._send(now.strftime("Z %H:%M %d/%m"), "Z"), "Z"):
            self.log_warning("Failed to set the panel clock")
            return False

        self.log_info(f"Set the panel clock to {now:%H:%M %d/%m}")
        return True

    def get_history(self) -> list[HistoryEntry]:
        lines = self._query_list("L ?", "L")
        if lines is None:
            return []

        # The panel's clock is set after every disarm, so this machine's time is the best stand-in for it.
        now = datetime.datetime.now()
        entries = []

        for line in lines:
            match = _LOG_LINE.fullmatch(line)
            if match is None:
                self.log_warning(f"Ignoring unrecognised log line: {line}")
                continue

            event_type, zone, restore = int(match[1]), int(match[2]), match[3] == "1"
            history_type = _history_type(event_type, restore, zone)
            when = _log_time(int(match[4]), int(match[5]), int(match[6]), int(match[7]), now)
            if history_type is None or when is None:
                continue

            # For arm/disarm records the "zone" may be a device or a user and the log doesn't say which, so it is not attributed.
            device = None
            if event_type not in _ARM_DISARM_LOG_TYPES and zone > 0:
                device = next((d for d in self._devices if d.index == zone), None)

            entries.append(
                HistoryEntry(type=history_type, when_occurred=when, alarm_clock_when_queried=now, device=device)
            )

        return entries

    # Command helpers

    def _send(self, command: str, letters: str) -> Optional[str]:
        reply = self.transport.send_command(f"{self._pin} {command}", letters, COMMAND_TIMEOUT_SECONDS)
        if reply is None:
            self.log_error(f"No reply to '{command.split()[0]}' command")
        return reply

    def _succeeded(self, reply: Optional[str], letter: str) -> bool:
        return reply == f"{letter} OK"

    @staticmethod
    def _list_entries(reply: str) -> list[str]:
        return reply.split("\n")[1:]

    def _query_list(self, command: str, letter: str) -> Optional[list[str]]:
        reply = self._send(command, letter)
        if reply is None:
            return None
        if not reply.startswith(letter):
            # List queries can't fail, so an error means the panel did not accept the PIN.
            self.log_error(f"The panel rejected '{command}'. The configured PIN may be incorrect.")
            self.pin_rejected = True
            return None
        return self._list_entries(reply)

    # Loading

    def _load_panel_data(self) -> bool:
        devices = self._query_list("S ?", "S")
        if devices is None:
            return False
        self._handle_devices(devices, startup=True)

        users = self._query_list("U ?", "U")
        if users is None:
            return False
        self._handle_users(users)

        if not self._read_settings():
            return False

        reply = self._send("Q ?", "Q")
        match = re.fullmatch(r"Q ([012])(?: \d+)*", reply or "")
        if match is None:
            self.log_error(f"Failed to get mode: {reply}")
            return False
        self._mode = PanelMode(int(match[1]))

        self.log_info(f"Type={self._type.value} Mode={self._mode}")
        return True

    def _read_settings(self) -> bool:
        reply = self._send("G ?", "G")
        if reply is None or not self._handle_settings(reply):
            self.log_error(f"Failed to get settings: {reply}")
            return False
        return True

    # Mode

    def set_mode(self, mode: PanelMode, user: int) -> tuple[bool, bool]:
        if mode not in (PanelMode.Disarm, PanelMode.AwayArm, PanelMode.HomeArm):
            self.log_error(f"Not in correct mode to change to: {mode}")
            return False, False

        self._last_mode_change_user = user
        self._last_mode_change_command = datetime.datetime.utcnow()

        # The mode is not updated here: the panel confirms the change with an 'O' message.
        reply = self._send(f"M {int(mode)}", "M")
        if not self._succeeded(reply, "M"):
            self.log_error(f"SetMode({mode}) failed")
            return False, False

        self.log_info(f"Set mode to: {mode}")
        return True, False

    # Users

    def set_user(self, index: int, name: str, pin: str, latch: bool) -> bool:
        if not any(u.index == index for u in self._users):
            self.log_error(f"No user at index {index} to edit")
            return False

        if not self._write_user(index, name, pin):
            return False

        self.log_info(f"Edited user {index} ('{name}')")
        return True

    def add_user(self, name: str, pin: str, latch: bool) -> int:
        used = {u.index for u in self._users}
        free_slot = next((i for i in range(1, USER_SLOTS + 1) if i not in used), None)

        if free_slot is None:
            self.log_error(f"All {USER_SLOTS} user slots are occupied")
            return -1

        if not self._write_user(free_slot, name, pin):
            return -1

        self.log_info(f"Added user '{name}' at slot {free_slot}")
        return free_slot

    def delete_user(self, index: int) -> bool:
        if index == 1:
            self.log_error("The master user cannot be deleted")
            return False

        existing = next((u for u in self._users if u.index == index), None)
        if existing is None:
            self.log_error(f"No user at index {index} to delete")
            return False

        if existing.pin == self._pin:
            self.log_warning(f"Refused to delete user {index}: its PIN is the one this service uses")
            raise PanelError(_SERVICE_PIN_MESSAGE)

        if not self._succeeded(self._send(f"P {index} *", "P"), "P"):
            self.log_error(f"Failed to delete user {index}")
            return False

        self._reload_users()
        self.log_info(f"Deleted user {index} ('{existing.name}')")
        return True

    def _write_user(self, index: int, name: str, pin: str) -> bool:
        self._check_service_pin_untouched(index, pin)

        if not _valid_name(name, MAX_USER_NAME_LENGTH):
            self.log_error(f"User names are up to {MAX_USER_NAME_LENGTH} characters of 0-9 A-Z a-z space \" & ' * + - . / :")
            return False
        if not re.fullmatch(r"[0-9]{4}", pin or ""):
            self.log_error("A PIN is exactly four digits")
            return False

        if not self._succeeded(self._send(f"P {index} {pin} `{name}`", "P"), "P"):
            self.log_error(f"Panel rejected update of user {index}. PIN may be in use by another user, or the panel is not disarmed.")
            return False

        self._reload_users()
        return True

    def _check_service_pin_untouched(self, index: int, new_pin: str) -> None:
        # Every command is authenticated with this PIN. Changing it (or giving it to someone else) would lock us out.
        owner = next((u for u in self._users if u.pin == self._pin), None)
        owns_pin = owner is not None and owner.index == index

        if (owns_pin and new_pin != self._pin) or (not owns_pin and new_pin == self._pin):
            self.log_warning(f"Refused to change PIN of user {index}: the PIN is the one this service uses")
            raise PanelError(_SERVICE_PIN_MESSAGE)

    def _reload_users(self) -> None:
        users = self._query_list("U ?", "U")
        if users is not None:
            self._handle_users(users)

    # Devices

    def set_device(
        self, index: int, name: str, attribute: Optional[int], bypass: Optional[bool], chime: Optional[bool]
    ) -> bool:
        device = next((d for d in self._devices if d.index == index), None)
        if device is None:
            self.log_error(f"No device at index {index}")
            return False

        # Bypass and Chime do not exist on these panels.
        attribute_field = "-"
        if attribute is not None:
            allowed = MODE_OPTION_VALUES[mode_options_collection(self._type, device.type)]
            if attribute not in allowed and attribute != device.attribute:
                self.log_error(f"{attribute} is not a valid mode for the {device.type.name} at index {index}")
                return False
            attribute_field = str(attribute)

        if not _valid_name(name, MAX_DEVICE_NAME_LENGTH):
            self.log_error(f"Device names are up to {MAX_DEVICE_NAME_LENGTH} characters of 0-9 A-Z a-z space \" & ' * + - . / :")
            return False

        if not self._succeeded(self._send(f"D {index} {attribute_field} `{name}`", "D"), "D"):
            self.log_error(f"Failed to save the device at index {index}")
            return False

        self._reload_devices()
        self.log_info(f"Set the device at index {index} to '{name}'")
        return True

    def delete_device(self, index: int) -> bool:
        existing = next((d for d in self._devices if d.index == index), None)
        if existing is None:
            self.log_error(f"No device at index {index} to delete")
            return False

        if not self._succeeded(self._send(f"D {index} *", "D"), "D"):
            self.log_error(f"Failed to delete device at index {index}")
            return False

        self._reload_devices()
        self.log_info(f"Deleted device '{existing.name}' at index {index}")
        return True

    def refresh_devices(self) -> bool:
        # Open/closed state is maintained from the panel's 'E' messages.
        return True

    def _reload_devices(self) -> None:
        devices = self._query_list("S ?", "S")
        if devices is not None:
            self._handle_devices(devices)

    def start_learn(self, notifier: Callable[[LearnedDevice], None], context: object) -> bool:
        if not self._succeeded(self._send("Y 1", "Y"), "Y"):
            self.log_error("Failed to enter learn mode")
            return False

        self._special_state_context = context
        self._learned_device_notifier = notifier
        self._last_learn_code = None
        self.log_info("Entered learn mode")
        return True

    def stop_learn(self) -> bool:
        if self._learned_device_notifier is None:
            return True

        if not self._succeeded(self._send("Y 0", "Y"), "Y"):
            self.log_error("Failed to exit learn mode")
            return False

        self._special_state_context = None
        self._learned_device_notifier = None
        self.log_info("Exited learn mode")
        return True

    def add_learned_device(self, new_device: Optional[LearnedDevice], name: str) -> bool:
        new_device = new_device or self._last_learned_device
        if new_device is None or not new_device.radio_identifier:
            self.log_error("No learned device to add")
            return False

        reply = self._send(f"N {new_device.radio_identifier}", "N")
        match = re.fullmatch(r"N (\d+)", reply or "")
        if match is None:
            self.log_error(f"Failed to add device: {reply}")
            return False

        index = int(match[1])
        self._reload_devices()

        if not self.set_device(index, name, None, None, None):
            self.log_warning(f"Device added at index {index} but naming it failed")
        else:
            self.log_info(f"Added device '{name}' at index {index} ({new_device.radio_identifier})")

        return True

    def start_walk_test(self, notifier: Callable[[WalkNotification], None], context: object) -> bool:
        if not self._succeeded(self._send("W 1", "W"), "W"):
            self.log_error("Failed to start walk test")
            return False

        self._special_state_context = context
        self._walk_test_notifier = notifier
        self.log_info("Walk test started")
        return True

    def stop_walk_test(self) -> bool:
        if self._walk_test_notifier is None:
            return True

        if not self._succeeded(self._send("W 0", "W"), "W"):
            self.log_error("Failed to stop walk test")
            return False

        self._special_state_context = None
        self._walk_test_notifier = None
        self.log_info("Walk test stopped")
        return True

    def request_media(self, device: int, flash: bool) -> Optional[str]:
        message = "Requesting media is not supported on this alarm type"
        self.log_warning(message)
        return message

    def set_power_switch(self, index: int, on: bool) -> Optional[str]:
        message = "Power switches are not supported on this alarm type"
        self.log_warning(message)
        return message

    # System configuration

    def get_system_config(self) -> Optional[SystemConfiguration]:
        if not self._read_settings():
            return None
        return self._config

    def set_away_arm_config(self, entry_delay: int, exit_delay: int, entry_delay_sound: int, exit_delay_sound: int) -> bool:
        # The delays are the only arm settings the panel has and they apply to every arm mode.
        entry_value = _delay_to_panel(entry_delay)
        exit_value = _delay_to_panel(exit_delay)
        if entry_value is None or exit_value is None:
            self.log_error(f"Delays must be 0 to {MAX_DELAY_VALUE * DELAY_STEP_SECONDS} seconds in steps of {DELAY_STEP_SECONDS}")
            return False

        changes = {
            "entry_time": entry_value,
            "exit_time": exit_value,
            "entry_sound": 1 if entry_delay_sound > 0 else 0,
            "exit_sound": 1 if exit_delay_sound > 0 else 0,
        }
        if not self._write_settings(changes):
            self.log_error("Failed to save the delays/sounds")
            return False

        self.log_info("Saved Away Arm configuration")
        return True

    def set_home_arm_config(self, entry_delay: int, exit_delay: int, entry_delay_sound: int, exit_delay_sound: int) -> bool:
        self.log_error("Home Arm has no separate configuration on this alarm type")
        return False

    def set_general_config(self, door_contact_sound: int, supervision: int, siren_length: int) -> bool:
        if not 1 <= siren_length <= MAX_ALARM_LENGTH_MINUTES:
            self.log_error(f"Siren length must be 1 to {MAX_ALARM_LENGTH_MINUTES} minutes")
            return False

        # Supervision is not offered for these panels so is left as it is.
        changes = {"door_chime": door_contact_sound, "alarm_length": siren_length}
        if not self._write_settings(changes):
            self.log_error("Failed to save General configuration")
            return False

        self.log_info("Saved General configuration")
        return True

    def send_siren_configuration(self, setting: SirenSetting, value: int) -> bool:
        code = _SIREN_SETTING_CODES.get(setting)
        if code is None:
            raise ValueError(f"Unsupported siren setting: {setting}")

        if setting == SirenSetting.ComfortLed and self._type == PanelType.CTC_1160:
            self.log_error("This alarm's siren does not support a comfort LED")
            return False

        if not self._succeeded(self._send(f"X {code} {value}", "X"), "X"):
            self.log_error(f"Failed to send the {setting} message")
            return False

        self.log_info(f"Set siren {setting} to {value}")
        return True

    def _write_settings(self, changes: dict[str, int]) -> bool:
        fields = [str(changes[name]) if name in changes else "-" for name in self._setting_names]
        if not self._succeeded(self._send("H " + " ".join(fields), "H"), "H"):
            return False

        self._read_settings()
        return True

    # Message handling

    def _on_message_received(self, message: str, is_xml: bool) -> None:
        # Called on the transport's dispatch thread, which is free to talk to the panel.
        lines = message.split("\n")
        handlers = {
            "K": self._handle_log_event,
            "O": self._handle_mode_event,
            "E": self._handle_device_event,
            "J": self._handle_walk_event,
            "I": self._handle_learn_event,
        }

        letter = message[:1]
        if letter == "U":
            self._handle_users(lines[1:])
        elif letter == "S":
            self._handle_devices(lines[1:])
        elif letter == "G":
            self._handle_settings(message)
        elif letter in handlers:
            handlers[letter](message)

    def _handle_log_event(self, line: str) -> None:
        match = re.fullmatch(r"K (\d+) (\d+) ([01])", line)
        if match is None:
            self.log_warning(f"Ignoring malformed log event: {line}")
            return

        event_type, zone, restore = int(match[1]), int(match[2]), match[3] == "1"
        self.log_info(f"Log event: type={event_type} zone={zone} restore={restore}")

        # 'O' messages start an arm; the log entry is written once it has completed.
        if event_type in (15, 16, 17, 18):
            if restore:
                self._finish_mode_change(PanelMode.HomeArm if event_type == 18 else PanelMode.AwayArm)
            else:
                self._finish_mode_change(PanelMode.Disarm)

        if self._log_event_callback is not None:
            self._log_event_callback(self, event_type, zone, restore)

    def _handle_mode_event(self, line: str) -> None:
        match = re.fullmatch(r"O ([012]) (\d+)(?: (\d+))?", line)
        if match is None:
            self.log_warning(f"Ignoring malformed mode event: {line}")
            return

        mode = PanelMode(int(match[1]))
        user = int(match[3]) if match[3] else 0

        # A change we asked for is already attributed to whoever used the web interface.
        recent = self._last_mode_change_command
        requested_here = recent is not None and (datetime.datetime.utcnow() - recent).total_seconds() < 10
        if not requested_here:
            self._last_mode_change_user = user
            self._last_mode_change_command = datetime.datetime.utcnow()

        timer, self._mode_change_timer = self._mode_change_timer, None
        if timer is not None:
            timer.cancel()

        if mode == PanelMode.Disarm:
            self._mode = mode
        else:
            # Arming takes the exit delay to complete. The log entry normally says when, this is the fallback.
            self._mode = PanelMode.HomeArmInProgress if mode == PanelMode.HomeArm else PanelMode.AwayArmInProgress
            delay = (
                self._config.home_arm_exit_delay if mode == PanelMode.HomeArm else self._config.away_arm_exit_delay
            ) + _ARM_COMPLETE_GRACE_SECONDS
            self._mode_change_timer = threading.Timer(delay, self._finish_mode_change, args=(mode,))
            self._mode_change_timer.daemon = True
            self._mode_change_timer.start()

        self.log_info(f"Mode changed to {self._mode}")

        if mode == PanelMode.Disarm:
            self._clear_alarm_screen()

    def _clear_alarm_screen(self) -> None:
        # Clear any pending on-screen alarms. As they are reported by email this feature is now redundant.
        if not self._succeeded(self._send("C S", "C"), "C"):
            self.log_warning("Failed to clear the alarm screen")

        # Just after disarm is a good time to update the clock. Just in case it has drifted...
        self.set_clock(datetime.datetime.now())

    def _finish_mode_change(self, mode: PanelMode) -> None:
        timer, self._mode_change_timer = self._mode_change_timer, None
        if timer is not None:
            timer.cancel()
        if self._mode != mode:
            self._mode = mode
            self.log_info(f"Mode changed to {self._mode}")

    def _handle_device_event(self, line: str) -> None:
        match = re.fullmatch(r"E (\d+)(?: ([01]))?", line)
        if match is None:
            self.log_warning(f"Ignoring malformed device event: {line}")
            return

        index = int(match[1])
        device = next((d for d in self._devices if d.index == index), None)
        if device is None:
            return

        device.last_activity = datetime.datetime.now(datetime.timezone.utc)

        if device.type != DeviceType.DoorContact:
            return  # Open/closed state only applies to door contacts.

        state = next((s for s in self._device_states if s.device and s.device.index == index), None)
        if state is None:
            state = DeviceState(device=device)
            self._device_states.append(state)

        # CTC-8000 contacts report open (1) and closed (0). CTC-1160 contacts only report opening.
        self._set_contact_open(state, match[2] != "0")

    @staticmethod
    def _set_contact_open(state: DeviceState, is_open: bool) -> None:
        was_open = bool(state.status & DeviceStatus.Open)
        if is_open:
            state.status |= DeviceStatus.Open
        else:
            state.status &= ~DeviceStatus.Open
        if is_open != was_open or state.status_last_changed is None:
            state.status_last_changed = datetime.datetime.now()

    @staticmethod
    def _status_byte_is_open(status: str) -> bool:
        # The last raw status byte of a door contact: bit 4 set and bit 3 clear is open.
        value = int(status, 16)
        return bool(value & 0x10) and not value & 0x08

    def _handle_walk_event(self, line: str) -> None:
        match = re.fullmatch(r"J (\d+)(?: (\d+))?", line)
        if match is None:
            return

        device = next((d for d in self._devices if d.index == int(match[1])), None)
        rssi = self.max_signal_strength
        if self._type == PanelType.CTC_8000 and match[2] is not None:
            rssi = min(int(match[2]), rssi)
        self.log_info(f"Walk test device notification: '{device and device.name}' RSSI: {rssi}")

        if self._walk_test_notifier:
            self._walk_test_notifier(
                WalkNotification(alarm=self, context=self._special_state_context, device=device, rssi=rssi)
            )

    def _handle_learn_event(self, line: str) -> None:
        match = re.fullmatch(r"I (\d+) ([0-9A-F]+)", line)
        if match is None:
            return

        # The panel repeats this for every RF frame the device sends.
        if match[2] == self._last_learn_code:
            return
        self._last_learn_code = match[2]

        learned_device = LearnedDevice(
            alarm=self,
            context=self._special_state_context,
            radio_identifier=match[2],
            type=_DEVICE_TYPES.get(int(match[1]), DeviceType.Unknown),
        )
        self.log_info(f"Learn: {learned_device.type} found ({learned_device.radio_identifier})")

        self._last_learned_device = learned_device
        if self._learned_device_notifier:
            self._learned_device_notifier(learned_device)

    # Parsing

    def _handle_users(self, lines: list[str]) -> None:
        users = []
        for line in lines:
            match = _USER_LINE.fullmatch(line)
            if match is not None:
                users.append(PanelUser(index=int(match[1]), pin=match[2], name=match[3], latch=False))

        self._users = users
        self.log_info(f"{len(users)} User(s) loaded")

    def _handle_devices(self, lines: list[str], startup: bool = False) -> None:
        devices = []
        statuses: dict[int, str] = {}
        for line in lines:
            match = _DEVICE_LINE.fullmatch(line)
            if match is None:
                self.log_warning(f"Ignoring unrecognised device line: {line}")
                continue

            device_type = _DEVICE_TYPES.get(int(match[3]), DeviceType.Unknown)
            attribute = int(match[4]) if match[4].isdigit() else None
            statuses[int(match[1])] = match[5]
            devices.append(
                Device(
                    index=int(match[1]),
                    type=device_type,
                    name=match[6],
                    radio_identifier=None if match[2] == "-" else match[2],
                    attribute=attribute,
                )
            )

        # A zone number can be reused by a different device after a delete, so only carry activity over for the same one.
        previous = {d.index: d for d in self._devices}
        for device in devices:
            old = previous.get(device.index)
            if old is not None and old.radio_identifier == device.radio_identifier:
                device.last_activity = old.last_activity

        self._devices = devices

        # Keep what we know about open contacts for devices which are still present.
        by_index = {d.index: d for d in devices}
        kept = []
        for state in self._device_states:
            if state.device is not None and state.device.index in by_index:
                state.device = by_index[state.device.index]
                kept.append(state)
        self._device_states = kept

        if startup and self._type == PanelType.CTC_8000:
            self._check_open_contacts(devices, statuses)

        self.log_info(f"{len(devices)} Device(s) loaded")

    def _check_open_contacts(self, devices: list[Device], statuses: dict[int, str]) -> None:
        for device in devices:
            if device.type != DeviceType.DoorContact:
                continue

            is_open = self._status_byte_is_open(statuses[device.index])
            state = next((s for s in self._device_states if s.device and s.device.index == device.index), None)
            if state is None:
                state = DeviceState(device=device)
                if is_open:
                    state.status_last_changed = datetime.datetime.now()
                self._device_states.append(state)
            if is_open != bool(state.status & DeviceStatus.Open):
                self._set_contact_open(state, is_open)

        open_doors = [s.device.name for s in self._device_states if s.device and s.status & DeviceStatus.Open]
        if open_doors:
            self.log_info(f"Open door contact(s): {', '.join(open_doors)}")

    def _handle_settings(self, line: str) -> bool:
        parts = line.split()
        if not parts or parts[0] != "G" or len(parts) - 1 != len(self._setting_names):
            return False
        if not all(p.isdigit() for p in parts[1:]):
            return False

        values = dict(zip(self._setting_names, (int(p) for p in parts[1:])))

        config = self._config
        config.away_arm_entry_delay = config.home_arm_entry_delay = values["entry_time"] * DELAY_STEP_SECONDS
        config.away_arm_exit_delay = config.home_arm_exit_delay = values["exit_time"] * DELAY_STEP_SECONDS
        config.away_arm_entry_delay_sound = config.home_arm_entry_delay_sound = values["entry_sound"]
        config.away_arm_exit_delay_sound = config.home_arm_exit_delay_sound = values["exit_sound"]
        config.door_contact_sound = values["door_chime"]
        config.siren_length = values["alarm_length"]
        return True


def _history_type(event_type: int, restore: bool, zone: int) -> Optional[HistoryEventType]:
    history_type = _HISTORY_TYPES.get((event_type, restore))
    if history_type is not None and zone == 0:
        history_type = _PANEL_HISTORY_TYPES.get(history_type, history_type)
    return history_type


def _log_time(hour: int, minute: int, day: int, month: int, now: datetime.datetime) -> Optional[datetime.datetime]:
    # The panel's log has no year: take the most recent one which doesn't put the record in the future.
    for year in (now.year, now.year - 1):
        try:
            when = datetime.datetime(year, month, day, hour, minute)
        except ValueError:
            continue
        if when <= now + datetime.timedelta(days=1):
            return when
    return None


def _valid_name(name: str, max_length: int) -> bool:
    return bool(name) and len(name) <= max_length and _NAME_CHARACTERS.fullmatch(name) is not None


def _delay_to_panel(seconds: int) -> Optional[int]:
    if seconds < 0 or seconds % DELAY_STEP_SECONDS != 0 or seconds // DELAY_STEP_SECONDS > MAX_DELAY_VALUE:
        return None
    return seconds // DELAY_STEP_SECONDS
