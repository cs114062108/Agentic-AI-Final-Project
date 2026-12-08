from __future__ import annotations

from src.extension import ExtensionEngine
from src.extension import ToolCog

from src.utils import Logger, ToolType
from src.core.services import family_manager
import json
from copy import deepcopy

cog: ToolCog[ToolType] = ToolCog("grocery_tool_cog")

@cog.tool()
def read_all_groceries() -> str:
    """Call this tool to read all the groceries recorded.
    It is recommended to call this tool before you record item using `record_groceries` if neccessary.
    You can report the unit of an item or the last person who updated an item.

    Args:
        This tool does not have any required arguments
    
    Returns:
        out (str):
        A jsonfied result to tell you all the grocery items recorded.
        Now you may also get the unit of an item or the last person who updated an item.
    """
    Logger.info("[Check Grocery Tool] The Gemini AI Agent called `read_all_groceries` to confirm")
    groceries_dict = family_manager.grocery_dict
    groceries_dict_text = json.dumps(groceries_dict, indent=2, ensure_ascii=False)
    output_text = "All groceries recorded recently:\n"
    output_text += f"{groceries_dict_text}"
    return output_text

@cog.tool(prefills=["user_name"])
def record_groceries(item_name: str, amount: int, user_name: str = "", unit: str = "") -> str:
    """Call this tool when the user want to record the amount to add or memove of a grocery item.
    Given that items may be added by other members or by manually,
    it is recommended to call `read_all_groceries` to confirm the items recorded recently, 
    so you don't append a second item that means the same thing.
    
    Args:
        item_name (str): The name of the grocery item, prefer English over Mandarin, also prefer singular over plural
        amount (int): The amout of the grocery item, it can be a negative number, but it must be an integer
        user_name (Optional[str]): The name or role of the user who is making the last change to the item. If role and name both exists, prefer role over name.
        unit (Optional[str]): The unit of the item. You can pass in an empty string if there is not specific unit. Passing this argument will overide the original unit.

    Returns:
        out (str):
        The function will tell you the result. 
        Make sure to report the result to the user and alert if something went wrong.
    """
    prev_unit = ""
    prev_item_dat = family_manager.grocery_dict.get(item_name)
    if prev_item_dat:
        prev_unit = prev_item_dat.get("unit", "")
    
    succeeded, final_amount = family_manager.add_or_use_item(item_name, amount, user_name=user_name, unit=unit)
    if succeeded:
        if amount >= 0:
            result = f"You ({user_name}) added {amount} '{unit}' of '{item_name}' to the list!"
        else:
            result = f"You ({user_name}) removed {amount} '{unit}' of '{item_name}' from the list!"
        result += f" Now you have {final_amount} '{unit}' of '{item_name}'!"
    else:
        result = f"Sorry, you don't have {amount} '{unit}' of '{item_name}' to remove, you only have {final_amount} '{prev_unit}'!"
    
    unit_changed = (unit != "") and unit != prev_unit
    if unit_changed and (prev_item_dat is not None):
        result += f" You have also changed the unit of '{item_name}' from '{prev_unit}' to '{unit}'!"
    
    Logger.info(f"[Add Grocery Tool] {result}")
    return result

@cog.tool(prefills=["user_name"])
def delete_grocery_item(item_name: str, user_name: str) -> str:
    """Call this tool only if the user wants delete a grocery item from the data entirely. 
    Call the other tool `clear_grocery_item` instead if the user just wants to clear the amount of an item.
    
    Args:
        item_name (str): The name of the grocery item
        user_name (str): The name or role of the user who is making the last change to the item. If role and name both exists, prefer role over name.

    Returns:
        out (str):
        The function will tell you the result.
        Make sure to report the result to the user and alert if something went wrong.
    """
    succeeded, prev_amount = family_manager.delete_item(item_name, user_name=user_name)
    if succeeded:
        result = f"Succeeded! You ({user_name}) have deleted the previous {prev_amount} '{item_name}'!"
    else:
        result = f"Failed! The is no '{item_name}' in the groceries data!"

    Logger.info(f"[Delete Grocery Tool] {result}")
    return result

# --- Shared Snapshotter & Restorer (only needs `item_name` from Agent args) ---
@record_groceries.snapshotter
@delete_grocery_item.snapshotter
def _snapshot_grocery_item(item_name: str) -> dict | None:
    item_data = family_manager.grocery_dict.get(item_name)
    return deepcopy(item_data) if item_data is not None else None

@record_groceries.restorer
@delete_grocery_item.restorer
def _restore_grocery_item(snapshot: dict | None, item_name: str):
    if snapshot is None:
        # The item did not exist before this tool call, so remove it on rollback
        family_manager.grocery_dict.pop(item_name, None)
    else:
        family_manager.grocery_dict[item_name] = deepcopy(snapshot)

# -- Setup --
def setup(engine: ExtensionEngine[ToolType]):
    engine.add_cog(cog)


if __name__ == "__main__":
    cog.show()
