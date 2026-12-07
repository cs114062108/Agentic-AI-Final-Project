"""Manager Services"""

from .managers import ResourceManager
from .managers import SpreadManager
from .managers import HistoryManager
from .managers import FamilyManager


resource_manager = ResourceManager()
spread_manager = SpreadManager()
history_manager = HistoryManager(spread_manager)
family_manager = FamilyManager(spread_manager)



if __name__ == "__main__":
    import sys
    import tkinter as tk
    
    import asyncio
    
    from tkinter import filedialog
    from src.utils.loader import load_data, BASE_DIR
    
    argc = len(sys.argv)
    if argc < 2:
        print(f"Usage: {sys.argv[0]} <mode>")
        exit(1)
    
    try:
        mode = int(sys.argv[1])
        if mode not in [1, 2, 3]:
            exit(1)
    except Exception as err:
        print(f"{err.__class__.__name__}: {err}")
        exit(1)
    
    try:
        root = tk.Tk()
        root.withdraw()
        
        # Create rows from history | overwrite to spread
        if mode == 1:
            history_manager.json_save_history_dict()
            history_manager.json_save_mappings_dict()
            history_manager.json_save_rows_dict()
            
            history_paths = filedialog.askopenfilenames(
                filetypes=[("Chat History", ["*.json"])],
                initialdir=BASE_DIR / "histories"
            )
            print(f"selected files: {history_paths}")
            
            for history_path in history_paths:    
                histories = load_data(history_path, is_asset=False)
                name = input("Enter name: ").strip()
                if not name:
                    name = "test"
                
                history_manager.pass_history(name, histories)
            
            history_manager.create_rows()
            
            history_manager.json_save_history_dict()
            history_manager.json_save_mappings_dict()
            history_manager.json_save_rows_dict()
            
            do_save_spread = input("Overwrite to spreads?: ").strip()
            if do_save_spread.lower() == "y":
                asyncio.run(history_manager.save_histories_to_spread())
        
        # Load rows from spread
        elif mode == 2:
            history_manager.json_save_history_dict()
            history_manager.json_save_mappings_dict()
            history_manager.json_save_rows_dict()
            
            asyncio.run(history_manager.load_histories_from_spread())
            
            history_manager.json_save_history_dict()
            history_manager.json_save_mappings_dict()
            history_manager.json_save_rows_dict()
        
        # Load from local saved rows
        elif mode == 3:
            history_manager.load_rows_from_json()
            history_manager.json_save_rows_dict()
            
            history_manager.json_save_history_dict()
            history_manager.json_save_mappings_dict()
            
            history_manager.from_rows(json_debug=True)
            
            #history_manager.json_save_history_dict()
            #history_manager.json_save_mappings_dict()
            #history_manager.json_save_rows_dict()
            
    except KeyboardInterrupt:
        print("Looks like bye!")
    