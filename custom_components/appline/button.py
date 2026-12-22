"""Buttons: do something in an app from Home Assistant (Petline: tick a task off, as its Done does). Use them on dashboards, or in
automations with button.press. The tick says who: the name linked to the pressing user's person in Configure → Who's who, else the
Home Assistant user's name, or "Home Assistant" for an automation."""
from __future__ import annotations

import time

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import ApplineConfigEntry
from .coordinator import new_id
from .entity import ApplineEntity
from .parsers import PARSERS
from .parsers.model import BUTTON
from .platform import follow


class ApplineButton(ApplineEntity, ButtonEntity):
    async def async_press(self) -> None:
        t = self.thing
        mod = PARSERS.get(t.app) if t else None
        if not t or not mod or not t.data:
            return
        uid = self._context.user_id if self._context else None
        user = await self.hass.auth.async_get_user(uid) if uid else None
        names = self.coordinator.names_for_user(uid, user.name if user else None)   # the app names linked in Who's who first
        by, now_ms, act = names[0], int(time.time() * 1000), dict(t.data, names=names)
        # one thing (act["target"]), or the same thing in several people's copies (act["targets"]: Binline's bins out, for everyone
        # in the household who has those bins, so none of them is reminded)
        for target in act.get("targets") or [act["target"]]:
            try:
                await self.coordinator.async_change(target, lambda item: mod.press(item, act, by, now_ms, new_id()))
            except ValueError as err:   # the app's own reason why not (no dose is due, a chore isn't due yet)
                raise HomeAssistantError(str(err)) from err


async def async_setup_entry(hass: HomeAssistant, entry: ApplineConfigEntry, async_add_entities) -> None:
    entry.async_on_unload(follow(entry.runtime_data, BUTTON, ApplineButton, async_add_entities))
