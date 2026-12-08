# Agentic AI Final Project
## Python Code Structure
### Code Sturcture
```
dat/
  |_ instructions.txt       # Instructions for the LLM Agent

src/
  |_ agent/
       |_ agent_service.py     # Handles OpenAI Client
       |_ agent_toolbox.py     # Collects tools and generates schemas & handles tool calls & tool restores
  |_ data
       |_ api.py               # Collects environment variables
  |_ chats/
       |_ chat_session.py      # Handles continuous chats & tool calls & tool restores
  |_ extension/
       |_ errors.py            # Don't Change
       |_ extension_engine.py  # Don't Change if not necessary: Collects Tool Cogs
       |_ tool_cog.py          # Tool Cog and Tool() object
  |_ core/
       |_ managers/
            |_ family_manager.py     # Handles notes and groceries (Temp)
            |_ history_manager.py    # Don't Change: Converts chat histories to rows for databases
            |_ resource_manager.py   # Handles resources
            |_ spread_manager.py     # Don't Change: Upload & downloads data to and from Google Spreadsheets
        
        |_ bot_engine.py   # Don't Change if not necessary: Discord bot engine
        |_ bot_service.py  # Don't Change if not necessary: Instantiate the bot engine and some commands
        |_ services.py     # Instantiate managers
        
  |_ utils/
       |_ data_utils.py     # Load some datas
       |_ definition.py     # Some data structures and Typed Dicts
       |_ helper.py         # Helper for Discord Bot handling
       |_ loader.py         # Load files
       |_ logger.py         # The Logger
       |_ tool_utils.py     # Auto-generates schemas for tool 
       functions
       |_ weather_utils.py  # Weather
  |_ cogs/
       ** Cog files for Bot Interface **
  |_ tools/
       ** Tool files that contains tools, some of which may have snapshotter and restorer**

mainbot.py          # Run the Bot
requirements.txt
```

### Private or Sensitive Confidential Files
```
.env        # Environment Variables
creds.json  # Google Credentilals
```
