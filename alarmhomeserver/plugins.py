"""
--------------------------------------------------------------------------------
Alarm Home Server
Reverse engineered server for Climax alarm systems
Matthew Millman (inaxeon@hotmail.com)
--------------------------------------------------------------------------------
plugins.py:
Extension points. Lets separately packaged code add behaviour to the server
without being part of this source tree. See docs/plugins.md.

A plugin is any importable module which defines:

    def create_plugin(context: PluginContext) -> Plugin

Modules are named in config.toml:

    [settings]
    plugins = ["my_plugin"]

    [plugin.my_plugin]
    anything = "the plugin wants"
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

import asyncio
import dataclasses
import datetime
import importlib
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional, Protocol

from alarmhomeserver.config import Config, PanelSettings
from alarmhomeserver.interfaces import Panel
from alarmhomeserver.models.cid_descriptions import EventType

if TYPE_CHECKING:
    from alarmhomeserver.services.email_service import EmailService
    from alarmhomeserver.services.panel_manager import PanelManager

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class NotifyEvent:
    # Intended for SMS notification plugin

    panel: Panel
    subject: str
    event_type: EventType
    # False if the email could not be sent.
    email_ok: bool
    recorded_at: datetime.datetime
    # The message as received, i.e. the CID string.
    original: str


NotifyEventHandler = Callable[[NotifyEvent], Awaitable[None]]


class Plugin(Protocol):
    async def start(self) -> None:
        ...

    async def stop(self) -> None:
        ...


class PluginContext:

    def __init__(
        self,
        name: str,
        config: Config,
        panel_manager: "PanelManager",
        email_service: "EmailService",
        loop: asyncio.AbstractEventLoop,
        host: "PluginHost",
    ):
        self.name = name
        self.config = config
        self.panel_manager = panel_manager
        self.email_service = email_service
        # The event loop the service runs on. Use call_soon_threadsafe/run_coroutine_threadsafe
        # to get back onto it from the threads panels call back on.
        self.loop = loop
        self._host = host

    @property
    def settings(self) -> dict[str, Any]:
        return self.config.plugin_settings.get(self.name, {})

    def panel_settings(self, identifier_or_panel: "str | Panel") -> Optional[PanelSettings]:
        identifier = identifier_or_panel if isinstance(identifier_or_panel, str) else identifier_or_panel.identifier
        return self.config.panels.get(identifier.lower())

    def on_alarm_event(self, handler: NotifyEventHandler) -> None:
        self._host.add_alarm_event_handler(handler)


class PluginHost:
    def __init__(self, config: Config, panel_manager: "PanelManager", email_service: "EmailService"):
        self._config = config
        self._panel_manager = panel_manager
        self._email_service = email_service
        self._plugins: list[tuple[str, Plugin]] = []
        self._alarm_event_handlers: list[NotifyEventHandler] = []
        self._tasks: set[asyncio.Task] = set()

    def add_alarm_event_handler(self, handler: NotifyEventHandler) -> None:
        self._alarm_event_handlers.append(handler)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        for name in self._config.plugins:
            # A broken plugin must not stop the alarm server itself from running.
            try:
                module = importlib.import_module(name)
                factory = getattr(module, "create_plugin", None)
                if factory is None:
                    raise AttributeError(f"module '{name}' has no create_plugin(context) function")

                context = PluginContext(name, self._config, self._panel_manager, self._email_service, loop, self)
                plugin = factory(context)
            except Exception:
                logger.exception("Plugin '%s' could not be loaded", name)
                continue

            try:
                await plugin.start()
            except Exception:
                logger.exception("Plugin '%s' failed to start", name)
                continue

            self._plugins.append((name, plugin))
            logger.info("Started plugin '%s'", name)

    async def stop(self) -> None:
        for name, plugin in reversed(self._plugins):
            try:
                await plugin.stop()
            except Exception:
                logger.exception("Plugin '%s' failed to stop cleanly", name)
        self._plugins.clear()

        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def dispatch_alarm_event(self, event: NotifyEvent) -> None:
        for handler in self._alarm_event_handlers:
            task = asyncio.create_task(self._run_handler(handler, event))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _run_handler(handler: NotifyEventHandler, event: NotifyEvent) -> None:
        try:
            await handler(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("An alarm event handler failed")
