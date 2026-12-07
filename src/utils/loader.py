"""My loader"""

import discord
from pathlib import Path
import os
import json
from typing import TYPE_CHECKING

# Audio
from discord import FFmpegPCMAudio

# Logger
from .logger import Logger

BASE_DIR = Path(os.path.abspath(".")).resolve()
ASSETS_DIR = Path("assets").resolve()
SAVES_DIR = Path("saves").resolve()

# [MAKEDIR] Try make saves dir if not exist
if not os.path.exists(SAVES_DIR):
    Logger.info("The directory 'saves' does not exist")
    SAVES_DIR.mkdir(parents=True, exist_ok=True)
    if not os.path.exists(SAVES_DIR):
        Logger.error("The directory 'saves' does not exist")
    else:
        Logger.info("Successfully maked the directory")

INFO_JSON_PATH: str = ASSETS_DIR / "data/info0.json"

def load_html_file(file_name: Path) -> str:
    Logger.info(f"Loading HTML: {file_name}")
    path = Path(file_name)

    base_path = ASSETS_DIR / "templates"

    if not path.is_absolute():
        path = base_path / path
    
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            content = f.read()
    else:
        content = f"""<h1>Very sorry</h1><br>But the <b>file '{file_name}'</b> is not found"""
        Logger.warning(f"Failed to load html: {path}")
    
    return content

def load_data(path: str, is_asset: bool = True) -> dict | None:
    Logger.info(f"Loading data: {path}")
    if is_asset:
        direct_path = ASSETS_DIR / path
    else:
        direct_path = path
    with open(direct_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not data:
        Logger.warning(f"Failed to load data: {path}")
        return None
    return data

# --- Audios ---
AUDIO_ENDS: list[str] = [".wav", ".mp3"]

def load_audio(name: str) -> FFmpegPCMAudio | None:
    audio_ends = AUDIO_ENDS
    for audio_end in audio_ends:
        audio_path = name+audio_end
        path = ASSETS_DIR / "sounds" / audio_path
        Logger.info(f"Try loading audio: {audio_path}")
        print(f"Try loading audio: {path}")
        if os.path.exists(path):
            path_str = str(path)
            audio = FFmpegPCMAudio(path_str)
            Logger.info(f"Loaded audio: {audio_path}")
            return audio
        else:
            Logger.info(f"Audio {audio_path} not found")
    Logger.info(f"Audio named '{name}' not found")
    return None

def load_audio_path(audio_path: str) -> FFmpegPCMAudio | None:
    path = ASSETS_DIR / "sounds" / audio_path
    Logger.info(f"Try loading audio: {audio_path}")
    print(f"Try loading audio: {path}")
    if os.path.exists(path):
        path_str = str(path)
        audio = FFmpegPCMAudio(path_str)
        Logger.info(f"Loaded audio: {audio_path}")
        return audio
    else:
        Logger.info(f"Audio {audio_path} not found")
        return None

def is_audio(audio_path: str) -> bool:
    audio_ends = AUDIO_ENDS
    for audio_end in audio_ends:
        if audio_path.endswith(audio_end):
            return True
    return False

def list_audio() -> list[str]:
    path = ASSETS_DIR / "sounds"
    audio_list = [audio_path for audio_path in os.listdir(path) if is_audio(audio_path)]
    return audio_list

def list_audio_name() -> list[str]:
    audio_list = list_audio()
    audio_ends = AUDIO_ENDS
    for audio_end in audio_ends:
        audio_list = [audio_path.replace(audio_end, "") for audio_path in audio_list]
    return audio_list

# -- Images --
IMAGE_ENDS = [".png", ".jpg"]
def load_image(image_path: str) -> discord.File | None:
    path = ASSETS_DIR / "images" / image_path
    Logger.info(f"Try loading image: {image_path}")
    if not os.path.exists(path):
        Logger.info(f"Image not found: {image_path}")
        return None
    # 'rb' means Read Binary, which is required for images
    try:
        with open(path, "rb") as img:
            image = discord.File(img, filename=image_path)
        return image
    except Exception as error:
        Logger.warning(f"Error loading image: {error}")
    return None

def is_image(image_path: str) -> bool:
    image_ends = IMAGE_ENDS
    for image_end in image_ends:
        if image_path.endswith(image_end):
            return True
    return False

def list_image(dir_name: str = "") -> list[str]:
    if dir_name == "":
        path = ASSETS_DIR / "images"
    else:
        path = ASSETS_DIR / "images" / dir_name
    if os.path.exists(path):
        image_list = [image_path for image_path in os.listdir(path) if is_image(image_path)]
        #print(f"image_list = {image_list}")
    else:
        image_list = []
        Logger.info(f"Such image directory does not exist: {path}")
    return image_list

def list_image_name(dir_name: str = "") -> list[str]:
    image_list = list_image(dir_name)
    image_ends = IMAGE_ENDS
    for image_end in image_ends:
        image_list = [image_path.replace(image_end, "") for image_path in image_list]
    return image_list

# Test (uh)
if __name__ == "__main__":
    print("Audios:")
    for audio in list_audio():
        print(audio)
    print()
    
    print("Audio names:")
    for audio_name in list_audio_name():
        print(audio_name)
    print()
