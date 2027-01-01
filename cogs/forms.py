import asyncio
from datetime import datetime, timedelta, timezone
import sys
import traceback
from enum import Enum

from bson import ObjectId
import discord
from discord.ext import commands
from helpers.utils import format_tag, resolve_users


class SubmissionStatus(Enum):
    UNDER_REVIEW = 0
    REJECTED = 1
    ACCEPTED = 2
    MARKED_ORANGE = 4
    MARKED_YELLOW = 5
    MARKED_BLUE = 3
    MARKED_PURPLE = 6


CHANNEL_ID = 888320631890931732
WATCH_MAX_AWAIT_MS = 10_000
WATCH_TIMEOUT_SECONDS = 30
WATCH_CLOSE_TIMEOUT_SECONDS = 5
BACKFILL_LOOKBACK = timedelta(days=7)
RETRY_BACKOFF_SECONDS = 5

COLORS = {
    SubmissionStatus.UNDER_REVIEW.value: None,
    SubmissionStatus.REJECTED.value: discord.Color.red(),
    SubmissionStatus.ACCEPTED.value: discord.Color.green(),
    SubmissionStatus.MARKED_ORANGE.value: discord.Color.orange(),
    SubmissionStatus.MARKED_YELLOW.value: discord.Color.yellow(),
    SubmissionStatus.MARKED_BLUE.value: discord.Color.blue(),
    SubmissionStatus.MARKED_PURPLE.value: discord.Color.purple(),
}

TEXT = {
    SubmissionStatus.UNDER_REVIEW.value: "New Form Submission",
    SubmissionStatus.REJECTED.value: "Rejected",
    SubmissionStatus.ACCEPTED.value: "Accepted",
    SubmissionStatus.MARKED_ORANGE.value: "Marked for Review (Orange)",
    SubmissionStatus.MARKED_YELLOW.value: "Marked for Review (Yellow)",
    SubmissionStatus.MARKED_BLUE.value: "Marked for Review (Blue)",
    SubmissionStatus.MARKED_PURPLE.value: "Marked for Review (Purple)",
}


class Forms(commands.Cog):
    """For posting form submissions."""

    def __init__(self, bot):
        self.bot = bot
        self._task = bot.loop.create_task(self.watch_submissions())

    async def cog_unload(self):
        self._task.cancel()

    async def send_submission(self, channel, submission):
        status = submission.get("status", 0)
        reviewer_id = submission.get("reviewer_id")
        unresolved_reviewer = None if submission.get("reviewer_tag") else reviewer_id
        user_ids = [x for x in (submission["user_id"], unresolved_reviewer) if x is not None]
        users = await resolve_users(self.bot, channel.guild.id, user_ids, fetch=True)
        user = users[submission["user_id"]]

        embed = discord.Embed(
            title=f"{TEXT[status]} ({submission['form_id']})",
            url=f"https://forms.poketwo.net/a/{submission['form_id']}/submissions/{submission['_id']}",
            color=COLORS[status],
        )
        name, _, discriminator = submission["user_tag"].partition("#")
        embed.set_author(name=format_tag(name, discriminator), icon_url=user.display_avatar.url)
        embed.set_footer(text=f"User ID • {user.id}")

        if reviewer_id is not None:
            reviewer = submission.get("reviewer_tag") or users[reviewer_id]
            embed.set_footer(text=embed.footer.text + f"\nReviewed by • {reviewer}")

        if embedded_id := submission.get("embedded_id"):
            message = await channel.fetch_message(embedded_id)
            return await message.edit(embed=embed)
        else:
            message = await channel.send(embed=embed)
            await self.bot.mongo.db.submission.update_one(
                {"_id": submission["_id"]}, {"$set": {"embedded_id": message.id}}
            )

    async def _resolve_channel(self):
        channel = self.bot.get_channel(CHANNEL_ID)
        if channel is None:
            channel = await self.bot.fetch_channel(CHANNEL_ID)
        return channel

    async def backfill_missing(self, channel):
        cutoff = ObjectId.from_datetime(datetime.now(timezone.utc) - BACKFILL_LOOKBACK)
        cursor = self.bot.mongo.db.submission.find({"_id": {"$gte": cutoff}, "embedded_id": None}).sort("_id", 1)
        backfilled = set()
        async for submission in cursor:
            await self.send_submission(channel, submission)
            backfilled.add(submission["_id"])
        return backfilled

    async def _watch_submissions(self, channel):
        coll = self.bot.mongo.db.submission
        pipeline = [{"$match": {"operationType": {"$in": ["insert", "replace", "update"]}}}]
        stream = coll.watch(
            pipeline,
            full_document="updateLookup",
            max_await_time_ms=WATCH_MAX_AWAIT_MS,
        )
        try:
            await asyncio.wait_for(stream.__aenter__(), timeout=WATCH_TIMEOUT_SECONDS)
            backfilled_ids = await self.backfill_missing(channel)
            while stream.alive:
                change = await asyncio.wait_for(stream.try_next(), timeout=WATCH_TIMEOUT_SECONDS)
                if change is None:
                    continue
                if (doc := change.get("fullDocument")) is None:
                    continue
                if change.get("operationType") == "insert" and doc["_id"] in backfilled_ids:
                    backfilled_ids.discard(doc["_id"])
                    continue
                await self.send_submission(channel, doc)
        finally:
            try:
                await asyncio.wait_for(stream.close(), timeout=WATCH_CLOSE_TIMEOUT_SECONDS)
            except Exception:
                pass

    async def watch_submissions(self):
        await self.bot.wait_until_ready()
        while True:
            try:
                channel = await self._resolve_channel()
                await self._watch_submissions(channel)
            except asyncio.CancelledError:
                return
            except Exception as error:
                print("Ignoring exception in watch submissions", file=sys.stderr)
                traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
            await asyncio.sleep(RETRY_BACKOFF_SECONDS)


async def setup(bot):
    await bot.add_cog(Forms(bot))
