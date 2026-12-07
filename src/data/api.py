from __future__ import annotations
import discord
import os
from dotenv import load_dotenv

# Check environment: Detect if running on cloud
# Most cloud platforms automatically set some variables, for example, Render will set RENDER=true
# We can also set an ENV=production in the cloud ourselves
IS_CLOUD = os.getenv('RENDER') == 'true' or os.getenv('ENV') == 'production'

# Load in environmental variables (stores Token)
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

# LLM
LLM_MODEL = os.getenv("LLM_MODEL_DOTENV")
LLM_BASE_URL = os.getenv("LLM_BASE_URL")

# Google Sheets creds json, spreadsheet names
GOOGLE_SHEETS_CREDS_JSON = os.getenv("GOOGLE_SHEETS_CREDS_JSON")

HISTORY_SPREADSHEET_NAME = os.getenv("HISTORY_SPREADSHEET_NAME")
FAMILY_SPREADSHEET_NAME = os.getenv("FAMILY_SPREADSHEET_NAME")

# Development server ID for slash commands
DEVELOPMENT_SERVER_ID = int(os.getenv("DEVELOPMENT_SERVER_ID"))
GUILD = discord.Object(id=DEVELOPMENT_SERVER_ID)
GUILD_IDS = [DEVELOPMENT_SERVER_ID]
GUILDS = [GUILD]

# All for import
__all__ = [
    "IS_CLOUD",
    "TOKEN",
    "GUILD",
    "GUILD_IDS",
    "GUILDS",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "GOOGLE_SHEETS_CREDS_JSON",
    "HISTORY_SPREADSHEET_NAME",
    "FAMILY_SPREADSHEET_NAME",
    "DEVELOPMENT_SERVER_ID"
]
