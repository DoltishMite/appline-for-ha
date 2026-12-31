"""HedgepigEats deliveries: while the courier is online, their Home Assistant location goes to the app, sealed, for the customer's map.

Nothing is read or sent while it's off. It goes off by the switch here, the switch in the app, on arrival, or after the longest time
chosen in the app. Configure -> Delivery tracking sets it up (a courier code, whose location, and their phone's notify action if it
should be asked for its location once a minute).
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from . import api, delivery
from .const import CONF_CODE, CONF_ENTITY, CONF_NOTIFY, LOGGER
from .hpcrypto import SealError, keys_for, open_doc, seal_doc

GAP = 5          # seconds between positions, at least
EVERY = 60       # seconds: asks the phone, notices the longest time passing, and catches up if the live link was down


def now_ms() -> int:
    return int(time.time() * 1000)


class Courier:
    def __init__(self, hass: HomeAssistant, conf: dict[str, str]) -> None:
        self.hass = hass
        self.session = async_get_clientsession(hass)
        self.entity = conf[CONF_ENTITY]
        self.notify = conf.get(CONF_NOTIFY) or ""
        self.code = conf[CONF_CODE]
        self.keys = keys_for(self.code, delivery.RUN)
        self.run: dict[str, Any] | None = None
        self.v = 0
        self.begun: dict | None = None
        self.begun_trip = 0
        self._sent = 0.0
        self._stamp: Any = None
        self._lock = asyncio.Lock()
        self._listeners: set[Callable[[], None]] = set()

    # ---------- for the switch ----------
    @property
    def ready(self) -> bool:
        return self.run is not None

    @property
    def on(self) -> bool:
        return delivery.active(self.run, now_ms())

    @callback
    def listen(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(fn)
        return lambda: self._listeners.discard(fn)

    @callback
    def _tell(self) -> None:
        for fn in list(self._listeners):
            fn()

    # ---------- documents ----------
    async def _change(self, kind: str, code: str, fn: Callable[[dict], dict | None]) -> dict | None:
        """fn(document) gives the new one, or None to leave it. Again on the newest copy after a clash."""
        keys = keys_for(code, kind)
        v, doc = await api.get_doc(self.session, keys)
        for _ in range(6):
            if not v or doc is None:
                raise api.ApiError("that delivery isn't on the server any more")
            new = fn(await self.hass.async_add_executor_job(open_doc, doc, keys))
            if new is None:
                return None
            status, nv, cur = await api.put_doc(self.session, keys, v, await self.hass.async_add_executor_job(seal_doc, new, keys))
            if status == 200:
                if kind == delivery.RUN and nv > self.v:
                    self.v, self.run = nv, new
                    self._tell()
                return new
            v, doc = nv, cur
        raise api.ApiError("kept clashing with another change")

    async def refresh(self) -> None:
        """Fetch the switch's document; the first time, tell the app that Home Assistant is connected."""
        try:
            v, doc = await api.get_doc(self.session, self.keys)
            if not v or doc is None:
                self.run, self.v = None, 0
                self._tell()
                return
            await self._take(v, doc)
            if self.run is not None and not self.run.get("ha"):
                await self._change(delivery.RUN, self.code, lambda r: {**r, "ha": now_ms()})
        except (api.ApiError, SealError) as err:
            LOGGER.debug("Delivery tracking: %s", type(err).__name__)

    async def _take(self, v: int, doc: str) -> None:
        if v <= self.v:
            return
        self.run, self.v = await self.hass.async_add_executor_job(open_doc, doc, self.keys), v
        self._tell()

    async def on_message(self, m: dict) -> bool:
        """A live message: True if it was about this switch."""
        if m.get("id") != self.keys.id:
            return False
        if m.get("op") == "gone":
            self.run, self.v = None, 0
            self._tell()
        elif m.get("op") == "changed":
            try:
                if isinstance(m.get("doc"), str):
                    await self._take(int(m.get("v") or 0), m["doc"])
                else:
                    await self.refresh()
            except (SealError, ValueError):
                return True
            self.hass.async_create_task(self.send())
        return True

    # ---------- the location ----------
    async def send(self) -> None:
        """Send where the courier is now, if they're online, and move the delivery on."""
        if self._lock.locked():
            return
        async with self._lock:
            run = self.run
            if not isinstance(run, dict) or run.get("on") is not True:
                return
            try:
                if delivery.expired(run, now_ms()):
                    await self._finish("ended")
                    return
                st = self.hass.states.get(self.entity)
                if st is None or time.monotonic() - self._sent < GAP or (run["trip"], st.last_updated) == self._stamp:
                    return
                a = st.attributes
                pos = delivery.fix(run["trip"], a.get("latitude"), a.get("longitude"), a.get("gps_accuracy"),
                                   int(st.last_updated.timestamp() * 1000))
                if pos is None:
                    return
                if self.begun_trip != run["trip"]:
                    self.begun, self.begun_trip = None, run["trip"]
                if self.begun is None and pos["acc"] <= delivery.MAX_ACC:
                    self.begun = pos
                if await self._change(delivery.POS, run["view"], lambda d: delivery.put_pos(d, pos)) is None:
                    return
                self._sent, self._stamp = time.monotonic(), (run["trip"], st.last_updated)
                await self._advance(run, pos)
            except (api.ApiError, SealError, KeyError) as err:
                LOGGER.debug("Delivery tracking: a position wasn't sent (%s)", type(err).__name__)

    async def _advance(self, run: dict, pos: dict) -> None:
        arrived = False

        def move(d: dict) -> dict | None:
            nonlocal arrived
            stage = delivery.next_stage(d.get("stage"), run, self.begun, pos, d.get("from")) if d.get("trip") == run["trip"] else None
            arrived = stage == "here"
            if stage is None or arrived:
                return None
            delivery.set_stage(d, stage, now_ms())
            return d

        await self._change(delivery.VIEW, run["view"], move)
        if arrived:
            await self._finish("here")

    async def _finish(self, stage: str) -> None:
        """Off, in this order: the switch, the position, then what the customer is told."""
        run = self.run or {}
        trip, view = run.get("trip"), run["view"]

        def off(r: dict) -> dict | None:
            return {**r, "on": False} if r.get("trip") == trip and r.get("on") else None

        def told(d: dict) -> dict | None:
            if d.get("trip") != trip or d.get("stage") in ("here", "ended"):
                return None
            delivery.set_stage(d, stage, now_ms())
            return d

        await self._change(delivery.RUN, self.code, off)
        await self._change(delivery.POS, view, lambda d: {"format": 1, "trip": trip, "off": True} if d.get("trip") == trip else None)
        await self._change(delivery.VIEW, view, told)

    async def switch(self, on: bool) -> None:
        """The switch in Home Assistant."""
        async with self._lock:
            try:
                await self.refresh()
                run = self.run
                if run is None:
                    raise HomeAssistantError("That courier code isn't on the apps' server any more")
                if not on:
                    if run.get("on"):
                        await self._finish("ended")
                    return
                if self.on:
                    return
                trip = now_ms()

                def start(d: dict) -> dict:
                    delivery.begin(d, run, trip)
                    return d

                await self._change(delivery.POS, run["view"], lambda d: {"format": 1, "trip": trip, "off": False})
                await self._change(delivery.VIEW, run["view"], start)
                await self._change(delivery.RUN, self.code, lambda r: {**r, "on": True, "trip": trip})
            except (api.ApiError, SealError) as err:
                raise HomeAssistantError(f"Couldn't switch it {'on' if on else 'off'}: {err}") from err
        if on:
            await self.send()

    # ---------- running ----------
    @callback
    def start(self) -> list[Callable[[], None]]:
        async def moved(_event) -> None:
            await self.send()

        async def tick(_now) -> None:
            await self.refresh()
            await self.send()
            if self.on and self.notify and self.hass.services.has_service("notify", self.notify):
                try:
                    await self.hass.services.async_call("notify", self.notify, {"message": "request_location_update"})
                except HomeAssistantError:
                    LOGGER.debug("Delivery tracking: the phone couldn't be asked for its location")

        return [async_track_state_change_event(self.hass, [self.entity], moved),
                async_track_time_interval(self.hass, tick, timedelta(seconds=EVERY))]
