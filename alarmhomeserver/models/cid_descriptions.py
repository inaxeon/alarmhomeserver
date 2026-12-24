"""
--------------------------------------------------------------------------------
Alarm Home Server
Reverse engineered server for Climax alarm systems
Matthew Millman (inaxeon@hotmail.com)
--------------------------------------------------------------------------------
cid_descriptions.py:
Contact ID event descriptions
It is actually possibly to redirect CID traffic from a yamga alarm to this
service, thus a few extra event codes which the "small yaukoz" firmware doesn't
send are listed in here.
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

import dataclasses
import enum
from typing import Optional


class EventType(enum.IntEnum):
    Medical = 1100
    Emergency = 1101
    Fire = 1110
    Smoke = 1111
    Heat = 1114
    Panic = 1120
    Duress = 1121
    SilentPanic = 1122
    Burglar = 1130
    BurglarPerimeter = 1131
    BurglarEntry = 1132
    Burglar24Hour = 1133
    BurglarEntryExit = 1134
    WaterLeak = 1154
    WaterLeakRestore = 3154
    HubPowerLost = 1301
    HubPowerRestored = 3301
    HubBatteryLow = 1302
    HubBatteryGood = 3302
    HubBatteryDead = 1311
    HubBatteryAlive = 3311
    Interference = 1344
    InterferenceRestore = 3344
    TelephoneLineFault = 1351
    TelephoneLineRestore = 3351
    Tamper = 1383
    TamperRestore = 3383
    SupervisionLost = 1381
    SupervisionRestore = 3381
    LowBattery = 1384
    BatteryGood = 3384
    SensorWatch = 1391
    SensorWatchRestore = 3391
    DisarmByRc = 1400
    ArmByRc = 3400
    ArmByPanel = 3401  # MZ-1 only
    DisarmByApp = 1401
    DisarmByKeypad = 1407
    AlarmCancelled = 1406
    ArmByApp = 1493
    HomeArmGeneral = 3456  # Needed for MZ-1. "Zone" param can be user or device - no way to tell.
    ArmByKeypad = 1491
    HomeArmByRc = 1494
    HomeArmByApp = 1496
    AccessReport = 1422
    PeriodicTest = 1602  # Ignored


_DESCRIPTIONS = {
    EventType.Medical: "MEDICAL",
    EventType.Emergency: "EMERGENCY",
    EventType.Fire: "FIRE",
    EventType.Smoke: "SMOKE",
    EventType.Heat: "HEAT",
    EventType.Panic: "PANIC",
    EventType.Duress: "DURESS",
    EventType.SilentPanic: "Silent Panic",
    EventType.Burglar: "BURGLAR",
    EventType.BurglarPerimeter: "BURGLAR",
    EventType.BurglarEntry: "BURGLAR",
    EventType.Burglar24Hour: "24 HOUR ALARM",
    EventType.BurglarEntryExit: "BURGLAR",
    EventType.WaterLeak: "WATER LEAK",
    EventType.WaterLeakRestore: "Water Leak Restored",
    EventType.HubPowerLost: "Hub Power Lost",
    EventType.HubPowerRestored: "Hub Power Restored",
    EventType.HubBatteryLow: "Hub Battery Low",
    EventType.HubBatteryGood: "Hub Battery Good",
    EventType.HubBatteryDead: "Hub Battery Missing/Dead",
    EventType.HubBatteryAlive: "Hub Battery Present",
    EventType.Interference: "Interference Detected",
    EventType.InterferenceRestore: "Interference Cleared",
    EventType.TelephoneLineFault: "Telephone Line Fault",
    EventType.TelephoneLineRestore: "Telephone Line Restored",
    EventType.Tamper: "Tamper",
    EventType.TamperRestore: "Tamper Restore",
    EventType.SupervisionLost: "Device Missing",
    EventType.SupervisionRestore: "Device Found",
    EventType.LowBattery: "Low Battery",
    EventType.BatteryGood: "Battery Good",
    EventType.SensorWatch: "Mobility Timer Expired",
    EventType.SensorWatchRestore: "Mobility Timer Restored",
    EventType.DisarmByRc: "Disarm",
    EventType.ArmByRc: "Away Arm",
    EventType.ArmByPanel: "Away Arm",
    EventType.DisarmByApp: "Disarm",
    EventType.DisarmByKeypad: "Disarm",
    EventType.AlarmCancelled: "Alarm Cancelled",
    EventType.ArmByApp: "Away Arm",
    EventType.HomeArmGeneral: "Home Arm",
    EventType.ArmByKeypad: "Away Arm",
    EventType.HomeArmByRc: "Home Arm",
    EventType.HomeArmByApp: "Home Arm",
    EventType.AccessReport: "Door Unlock",
}

# i.e. Away Arm [by] Keypad
# i.e. BURGLAR [at] Front door
_PREPOSITIONS: dict[EventType, Optional[str]] = {
    EventType.Medical: "by",
    EventType.Emergency: "by",
    EventType.Fire: "at",
    EventType.Smoke: "at",
    EventType.Heat: "at",
    EventType.Panic: "by",
    EventType.Duress: "by",
    EventType.SilentPanic: "by",
    EventType.Burglar: "at",
    EventType.BurglarPerimeter: "at",
    EventType.BurglarEntry: "at",
    EventType.Burglar24Hour: "at",
    EventType.BurglarEntryExit: "at",
    EventType.WaterLeak: "at",
    EventType.WaterLeakRestore: "at",
    EventType.HubPowerLost: None,
    EventType.HubPowerRestored: None,
    EventType.HubBatteryLow: None,
    EventType.HubBatteryGood: None,
    EventType.HubBatteryDead: None,
    EventType.HubBatteryAlive: None,
    EventType.Interference: None,
    EventType.InterferenceRestore: None,
    EventType.TelephoneLineFault: None,
    EventType.TelephoneLineRestore: None,
    EventType.Tamper: "at",
    EventType.TamperRestore: "at",
    EventType.SupervisionLost: "at",
    EventType.SupervisionRestore: "at",
    EventType.LowBattery: "at",
    EventType.BatteryGood: "at",
    EventType.SensorWatch: "at",
    EventType.SensorWatchRestore: "at",
    EventType.DisarmByRc: "by",
    EventType.ArmByRc: "by",
    EventType.ArmByPanel: "by",
    EventType.DisarmByApp: "by",
    EventType.DisarmByKeypad: "by",
    EventType.AlarmCancelled: "by",
    EventType.ArmByApp: "by",
    EventType.HomeArmGeneral: "by",
    EventType.ArmByKeypad: "by",
    EventType.HomeArmByRc: "by",
    EventType.HomeArmByApp: "by",
    EventType.AccessReport: "by",
}

# Periodic Tests are sent every 24 hours and get quite annoying so silence them
_IGNORED = {EventType.PeriodicTest, EventType.HomeArmGeneral, EventType.AccessReport}

# Translation table to map between Tele panel/smart hub events
_TELE_EVENTS: dict[tuple[int, bool], EventType] = {
    (0, False): EventType.Medical,
    (1, False): EventType.Emergency,
    (2, False): EventType.Fire,
    (3, False): EventType.Smoke,
    (4, False): EventType.Panic,
    (5, False): EventType.Duress,
    (6, False): EventType.Burglar,
    (7, False): EventType.BurglarPerimeter,
    (8, False): EventType.BurglarEntry,
    (9, False): EventType.Burglar24Hour,
    (10, False): EventType.BurglarEntryExit,
    (11, False): EventType.Tamper,
    (11, True): EventType.TamperRestore,
    (12, False): EventType.SupervisionLost,
    (12, True): EventType.SupervisionRestore,
    (13, False): EventType.HubPowerLost,
    (13, True): EventType.HubPowerRestored,
    (14, False): EventType.LowBattery,
    (14, True): EventType.BatteryGood,
    (15, False): EventType.DisarmByRc,
    (16, False): EventType.DisarmByRc,
    (17, False): EventType.DisarmByRc,
    (18, False): EventType.DisarmByRc,
    (15, True): EventType.ArmByRc,
    (16, True): EventType.ArmByRc,
    (17, True): EventType.ArmByRc,
    (18, True): EventType.HomeArmByRc,
    (19, False): EventType.PeriodicTest,
    (21, False): EventType.AlarmCancelled,
    (22, False): EventType.WaterLeak,
    (22, True): EventType.WaterLeakRestore,
    (23, False): EventType.Interference,
    (23, True): EventType.InterferenceRestore,
    (24, False): EventType.TelephoneLineFault,
    (24, True): EventType.TelephoneLineRestore,
    (26, False): EventType.SensorWatch,
    (26, True): EventType.SensorWatchRestore,
    (28, False): EventType.Duress,
    (29, False): EventType.AccessReport,
}


class EventTypeHelper:
    @staticmethod
    def get_description(value: EventType) -> str:
        return _DESCRIPTIONS.get(value, f"Event {value.name if isinstance(value, EventType) else value}")

    @staticmethod
    def get_preposition(value: EventType) -> Optional[str]:
        return _PREPOSITIONS.get(value)

    @staticmethod
    def is_ignored(value: EventType) -> bool:
        return value in _IGNORED

    @staticmethod
    def from_tele_event(event_type: int, restore: bool) -> Optional[EventType]:
        return _TELE_EVENTS.get((event_type, restore))


@dataclasses.dataclass
class CidMessage:
    account_number: str = ""
    event_code: int = 0
    partition: int = 0
    zone: int = 0
