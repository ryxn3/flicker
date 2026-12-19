"""Sleep Timer - an example Flicker plugin.

Pauses (or stops, or quits) playback after a chosen number of minutes. It shows how to:
  * add menu items, a circular-menu slice and a keyboard shortcut
  * add a control-bar button with a drop-down menu, and change its text while it runs
    (the minutes left), with an icon file from the plugin folder
  * add a settings page
  * use timers (api.after, api.every) and on-screen messages (api.ui.osd)
  * ask the user for input (api.ui.input)

It needs no permissions: it only talks to the player through the API.
See PLUGINS.md for the full API.
"""

PRESETS = (15, 30, 45, 60, 90)   # minutes offered in the menu


def activate(api):
    # Everything the plugin remembers while running. Plugin callbacks run one at a time
    # on the plugin's own thread, so a plain dict is safe here.
    state = {"timer": None, "warning": None, "ends_at": None}

    # ---------------------------------------------------------------- settings page
    # Shown in Settings > Plugins > Sleep Timer > Plugin settings. Values are saved
    # by Flicker and read back with api.settings.get().
    api.settings.page([
        {"key": "minutes", "label": "Default time", "type": "number", "default": 30,
         "min": 1, "max": 600, "suffix": " min",
         "help": "Used by \"Start\" and by the Ctrl+Shift+Z shortcut."},
        {"key": "action", "label": "When the time is up", "type": "dropdown",
         "default": "pause",
         "options": [["Pause", "pause"], ["Stop", "stop"], ["Quit Flicker", "quit"]]},
        {"key": "warn", "label": "Warn me one minute before", "type": "toggle",
         "default": True},
    ])

    # ---------------------------------------------------------------- helpers
    import time

    def minutes_left():
        if state["ends_at"] is None:
            return None
        return max(0, round((state["ends_at"] - time.monotonic()) / 60))

    def show_state():
        # The control-bar button shows the minutes left next to its moon icon.
        left = minutes_left()
        api.controls.update("timer", text="" if left is None else f"{left}m",
                            label="Sleep timer" if left is None
                            else f"Sleep timer: {left} min left")
        api.menu.update("toggle", checked=left is not None)

    def cancel(quiet=False):
        for key in ("timer", "warning"):
            if state[key] is not None:
                state[key].cancel()
                state[key] = None
        was_running = state["ends_at"] is not None
        state["ends_at"] = None
        api.menu.set_checked("cancel", False)
        show_state()
        if was_running and not quiet:
            api.ui.osd("Sleep timer cancelled")

    def start(minutes):
        cancel(quiet=True)
        seconds = float(minutes) * 60
        state["ends_at"] = time.monotonic() + seconds
        # api.after runs the function later, on this plugin's thread.
        state["timer"] = api.after(seconds, time_is_up)
        if api.settings.get("warn", True) and seconds > 90:
            state["warning"] = api.after(seconds - 60, warn)
        verb = {"pause": "pause", "stop": "stop", "quit": "quit Flicker"}[
            api.settings.get("action", "pause")]
        api.ui.osd(f"Sleep timer: will {verb} in {int(minutes)} min", 3000)
        show_state()

    def warn():
        state["warning"] = None
        api.ui.osd("Sleep timer: 1 minute left", 4000)

    def time_is_up():
        state["timer"] = None
        state["ends_at"] = None
        show_state()
        action = api.settings.get("action", "pause")
        if action == "stop":
            api.player.stop()
        elif action == "quit":
            api.player.quit()
        else:
            api.player.pause()
        api.ui.osd("Sleep timer: good night!", 4000)

    def custom():
        # api.ui.input shows a dialog and waits for the answer (None if cancelled).
        text = api.ui.input("Sleep timer", "Minutes until playback stops:",
                            str(int(api.settings.get("minutes", 30))))
        if text is None:
            return
        try:
            minutes = float(text.replace(",", "."))
            if not 0 < minutes <= 24 * 60:
                raise ValueError
        except ValueError:
            api.ui.osd("Sleep timer: please enter a number of minutes")
            return
        start(minutes)

    def show_left():
        left = minutes_left()
        api.ui.osd("Sleep timer is off" if left is None
                   else f"Sleep timer: {left} min left")

    def toggle():
        if state["ends_at"] is None:
            start(api.settings.get("minutes", 30))
        else:
            cancel()

    # ---------------------------------------------------------------- menu + shortcut
    # menu="tools" puts these under Tools > Plugins > Sleep Timer (and in the
    # video's right-click menu).
    api.menu.add("start", "Start (default time)",
                 lambda: start(api.settings.get("minutes", 30)))
    for m in PRESETS:
        api.menu.add(f"m{m}", f"{m} minutes", lambda m=m: start(m))
    api.menu.add("custom", "Custom time...", custom)
    api.menu.add("left", "Time left", show_left)
    api.menu.add("cancel", "Cancel timer", lambda: cancel())
    api.shortcuts.add("toggle", "Ctrl+Shift+Z", toggle, label="Sleep timer on/off")
    # menu="context" + radial=True: in the right-click menu and on the circular menu.
    api.menu.add("toggle", "Sleep timer", lambda: toggle(), menu="context",
                 checkable=True, radial=True, icon="icons/moon.svg")

    # ---------------------------------------------------------------- control bar
    # A button with a drop-down: its callback gets the id of the entry the user picked.
    def on_button(entry_id):
        if entry_id == "custom":
            custom()
        elif entry_id == "cancel":
            cancel()
        else:
            start(int(entry_id))

    api.controls.add("timer", "Sleep timer", on_button, icon="icons/moon.svg", menu=[
        *({"id": str(m), "label": f"{m} minutes"} for m in PRESETS),
        "-", {"id": "custom", "label": "Custom time..."},
        {"id": "cancel", "label": "Cancel timer"}])
    # Refresh the "minutes left" text twice a minute (api.every runs on this thread).
    api.every(30, lambda: state["ends_at"] is not None and show_state())


def deactivate():
    # Nothing to clean up: timers end with the plugin.
    pass
