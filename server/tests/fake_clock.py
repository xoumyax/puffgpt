"""A clock that only moves when told to, and whose sleep takes no real time."""

import asyncio
from datetime import UTC, datetime


class Clock:
    def __init__(self, text="2027-01-10 12:00"):
        self.set(text)
        self.slept = []

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)

    def set(self, text):
        self.now = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=UTC).timestamp()

    def __call__(self):
        return self.now

    def __iadd__(self, seconds):
        self.now += seconds
        return self
