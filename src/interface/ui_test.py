from __future__ import annotations
import discord

from discord import Interaction, SelectOption, Message
from typing import Any

from discord import ui
import asyncio

# API
from src.data.api import *
# Logger
from src.utils import Logger
# View
from src.interface import AutoDisableView

# -- Views --
class SubmissionButtonsView(AutoDisableView):
    value: bool | None
    
    def __init__(self, interact: Interaction, timeout: float | None = 180):
        #super().__init__(timeout=None) # make buttons never expire
        super().__init__(interact=interact, timeout=timeout)
        self.value = None
    
    @ui.button(label="Submit", style=discord.ButtonStyle.red, emoji="🔝")
    async def submit(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"{interaction.user.mention} Thank you for submitting", ephemeral=False)
        self.value = True
        #self.stop() # ui.View.stop() is not async
        await self.stop() # but AutoDisableView(ui.View).stop() is
    
    @ui.button(label="You should submit", style=discord.ButtonStyle.blurple, emoji="⬇️")
    async def shouldsubmit(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"{interaction.user.mention} There is only one option and that is to submit", ephemeral=False)
        self.value = False
        #self.stop()
        await self.stop()
    

class SubmissionDropdown(ui.Select):
    def __init__(self):
        options: list[SelectOption] = [
            discord.SelectOption(label="Submit", value="0", description="Submit to the channel"),
            discord.SelectOption(label="DoSubmit", value="1", description="You have to Submit to the channel"),
            discord.SelectOption(label="MustSubmit", value="2", description="You MUST Submit to the channel")
        ]
        super().__init__(placeholder="Submit options:", min_values=1, max_values=1, options=options)
        
    async def callback(self, interaction: Interaction):
        # To Change placeholder to select
        selected_label = next(option.label for option in self.options if option.value == self.values[0])
        
        # Change to selected
        self.placeholder = f"Current: {selected_label}"
        Logger.info(self.placeholder)
        await interaction.response.edit_message(view=self.view)

        # Selected
        match (self.values[0]):
            case "0":
                await interaction.followup.send(f"{interaction.user.mention} Thank you for submitting")
            case "1":
                await interaction.followup.send(f"{interaction.user.mention} Thank you for double submitting")
            case "2":
                await interaction.followup.send(f"{interaction.user.mention} Thank you for triple submitting")
        
        # Wait 5 seconds and reset it
        #await asyncio.sleep(5)
        #self.placeholder = "Submit options:"
        #await interaction.edit_original_response(view=self.view)

class SubmissionDropdownView(AutoDisableView):
    def __init__(self, interact: Interaction, timeout: float | None = 180):
        super().__init__(interact=interact, timeout=timeout)
        self.add_item(SubmissionDropdown())

       
class ArrayButtonsView(AutoDisableView):
    items_list: list[str]
    
    def __init__(self, items_list: list[str], interact: Interaction, timeout: float | None = 180):
        super().__init__(interact=interact, timeout=timeout)
        
        self.items_list = list(items_list)[:25] # Always slice to 25
        count = 0
        for item_name in items_list:
            # Count
            count += 1
            if count >= 25:
                Logger.info(f"Lenth of array {len(items_list)} >= 25, exceeded items dropped.")
                return
            
            # Create a button instance for each item
            #label = f"Select {item_name}"
            #label = f"[{item_name}]"
            label = item_name
            index_str = str(count-1)
            
            button = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary,
                custom_id=index_str # Use this to identify which button was clicked
            )
            
            # Point the button's click event to our callback function
            button.callback = self.button_callback
            
            # Add the button to the view
            self.add_item(button) # Maximum 25-1=24 items

    async def button_callback(self, interaction: discord.Interaction):
        # Retrieve which button was clicked via the custom_id
        try:
            index_str = interaction.data["custom_id"]
            index = int(index_str)
            selected = self.items_list[index]
            print(f"index = {index}")
            print(interaction.data)
            await interaction.response.send_message(f"{interaction.user.mention} You picked: {selected}!")
        except Exception as error:
            Logger.warning("Callback error!")
            Logger.warning(type(error))
            Logger.warning(str(error))
            await interaction.response.send_message("Callback error")

class PaginatorView(AutoDisableView):
    data_list: list[str]
    items_per_page: int
    current_page: int
    total_pages: int
    
    def __init__(self, data_list: list[str], interact: Interaction, timeout: float | None = 180, items_per_page: int = 5):
        super().__init__(interact=interact, timeout=timeout)
        self.data_list = data_list
        self.items_per_page = min(items_per_page, 20)
        self.current_page = 0
        self.total_pages = (len(data_list) - 1) // items_per_page + 1
        
        # Initialize the first set of buttons
        self.update_buttons()

    def update_buttons(self):
        # 1. Clear existing dynamic buttons (but keep nav buttons)
        self.clear_items()
        
        # 2. Calculate the slice of items for the current page
        start = self.current_page * self.items_per_page
        end = start + self.items_per_page
        page_items = self.data_list[start:end]

        # 3. Add dynamic data buttons
        for item in page_items:
            btn = discord.ui.Button(label=item, style=discord.ButtonStyle.blurple)
            btn.callback = self.item_callback
            self.add_item(btn)

        # 4. Add Navigation Buttons (Back/Next)
        prev_disabled = (self.current_page == 0)
        if not prev_disabled:
            prev_btn = discord.ui.Button(label="⬅️", style=discord.ButtonStyle.green, disabled=(self.current_page == 0))
            prev_btn.callback = self.prev_page
            self.add_item(prev_btn)

        next_disabled = (self.current_page == self.total_pages - 1)
        if not next_disabled:
            next_btn = discord.ui.Button(label="➡️", style=discord.ButtonStyle.green, disabled=(self.current_page == self.total_pages - 1))
            next_btn.callback = self.next_page
            self.add_item(next_btn)

    async def item_callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(f"{interaction.user.mention} You selected an item!", ephemeral=True)

    async def prev_page(self, interaction: discord.Interaction):
        self.current_page -= 1
        self.update_buttons()
        await interaction.response.edit_message(view=self)

    async def next_page(self, interaction: discord.Interaction):
        self.current_page += 1
        self.update_buttons()
        await interaction.response.edit_message(view=self)

class UrlButtonView(AutoDisableView):
    label: str = "Play Wordle!"
    url: str = "https://www.nytimes.com/games/wordle"
    
    def __init__(self, interact: discord.Interaction, 
                 label: str | None = None,
                 url: str | None = None,
                 timeout: float | None = None):
        super().__init__(interact=interact, timeout=timeout)

        if label:
            self.label = label
        if url:
            self.url = url
        
        # Create a button that acts as a link
        url_button = discord.ui.Button(
            label=self.label, 
            url=self.url
        )
        url_button.callback = self.button_callback
        self.add_item(url_button)
    
    async def button_callback(self, interaction: discord.Interaction):
        Logger.info(f"{interaction.user.display_name} touched the url button!")

