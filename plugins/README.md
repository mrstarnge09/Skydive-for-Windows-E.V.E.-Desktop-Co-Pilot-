# Skydive Custom Plugins

Drop any `.py` file (not starting with `_`) into this `plugins/` folder to add your own Windows app actions or interactive **Guide** playbooks automatically on startup.

## Example (`plugins/my_app_plugin.py`)

```python
from skydive.plugins import AppGuidePlaybook, GuideStep, SkydivePlugin


def register(registry):
    plugin = SkydivePlugin(
        plugin_id="my_custom_app",
        name="My Custom App",
        description="Custom shortcuts and step-by-step guide.",
        apps=["Obsidian", "Notion"],
    )

    plugin.add_action(
        name="ping",
        description="Simple health-check action.",
        handler=lambda params: {"ok": True, "pong": params},
        read_only=True,
    )

    plugin.add_guide(
        AppGuidePlaybook(
            guide_id="obsidian",
            app_name="Obsidian",
            summary="Open Quick Switcher and Command Palette.",
            steps=[
                GuideStep("Quick Switcher", "Press Ctrl+O to jump to any note.", "Quick switcher", "Ctrl+O"),
                GuideStep("Command Palette", "Press Ctrl+P to run any Obsidian command.", "Command palette", "Ctrl+P"),
            ],
        )
    )

    registry.register(plugin)
```
