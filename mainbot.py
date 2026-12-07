from __future__ import annotations

from src.data.api import *
from src.utils import Logger
from src.core.bot_service import BotService

import os
import asyncio

# --- Run the bot ---
async def main():
    Logger.info("On cloud, use bot token")
    token = TOKEN
    
    async with BotService:
        #await bot.start(token) # Must be commented off
        await BotService.start_with_retry(token)

if __name__ == "__main__":
    if (TOKEN is not None):
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            Logger.info("The bot has been shut down! Bye!")
    else:
        Logger.error("Error: DISCORD_TOKEN not found. Please check the .env file.")
