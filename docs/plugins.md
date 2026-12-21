# Plugins

Plugins let separately packaged code add behaviour to the server without being part of this source tree. They are ordinary Python packages which are installed into the same environment as this project and listed in `config.toml`. This project never imports anything that is not listed.

## Enabling a plugin

```toml
[settings]
plugins = ["my_plugin"]

# Settings for the plugin. The table name is the module name.
[plugin.my_plugin]
anything = "the plugin wants"
```

Any other keys in a panel's `[settings.panels.xxx]` section which this service doesn't use are kept and made available to plugins (`PanelSettings.extra`).

A plugin which fails to load or start is logged and skipped; the alarm server carries on without it.

## Writing a plugin

A plugin is an importable module with a `create_plugin(context)` function returning an object with `async start()` and `async stop()`:

```python
from alarmhomeserver.plugins import NotifyEvent, PluginContext


class MyPlugin:
    def __init__(self, context: PluginContext):
        self._context = context
        context.on_alarm_event(self._on_alarm_event)

    async def start(self) -> None:
        ...  # start listeners, scheduled tasks etc.

    async def stop(self) -> None:
        ...  # and stop them

    async def _on_alarm_event(self, event: NotifyEvent) -> None:
        print(event.subject)


def create_plugin(context: PluginContext) -> MyPlugin:
    return MyPlugin(context)
```

`PluginContext` provides:

| Member | Purpose |
|---|---|
| `config` | The loaded `Config`. |
| `settings` | The plugin's own `[plugin.<module name>]` table. |
| `panel_settings(panel_or_identifier)` | A panel's `PanelSettings`, including its `extra` keys. |
| `panel_manager` | Connected panels: `get_panel()`, `get_default_panel()`, `get_panels()`. |
| `email_service` | The service used for notification emails. |
| `loop` | The event loop the service runs on. Panels call back on other threads, so use `loop.call_soon_threadsafe` / `asyncio.run_coroutine_threadsafe` to get back onto it. |
| `on_alarm_event(handler)` | Registers a handler called after each alarm event has been emailed. |

Panel methods (`set_mode`, `get_history` etc.) block while they talk to the alarm, so call them from async code with `asyncio.to_thread`.

### Alarm events

`NotifyEvent` has the `panel`, the human readable `subject`, the CID `event_type`, `email_ok` (false if the email could not be sent), `recorded_at` and the `original` message. Handlers run in the background, so a slow one cannot delay the alarm's acknowledgement, and an exception in one is logged and ignored. Duplicate events (the same subject twice in a row) are not reported.
