# ma_galaxy.py - THE AI ASSISTANT (Uses config.py for secrets)

import tkinter as tk
import threading
import time
import sys
import webbrowser
import pythoncom
import win32com.client
import datetime
import requests
import pyautogui
import os
import subprocess

# Voice & AI libraries
import speech_recognition as sr
from textblob import TextBlob
import spotipy
from spotipy.oauth2 import SpotifyOAuth

# ---------- IMPORT THE SECRETS FROM CONFIG.PY ----------
try:
    from config import SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REDIRECT_URI
except ImportError:
    print("ERROR: config.py not found! Create it with your Spotify keys.")
    sys.exit(1)

# ---------- SEARCH ENGINE ----------
try:
    from duckduckgo_search import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False
    print("Install duckduckgo-search: pip install duckduckgo-search")

# ---------- VOLUME ----------
try:
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    VOLUME_AVAILABLE = True
except ImportError:
    VOLUME_AVAILABLE = False

# ---------- GLOBAL ----------
current_status = "idle"
current_mood = None
is_awake = True
is_running = True
last_query = ""

# ---------- VOLUME FUNCTIONS ----------
def get_volume_controller():
    if not VOLUME_AVAILABLE:
        return None
    try:
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return interface.QueryInterface(IAudioEndpointVolume)
    except:
        return None

def set_volume(level):
    vol = get_volume_controller()
    if vol is None:
        speak("Volume unavailable.")
        return
    try:
        vol.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level / 100.0)), None)
        speak(f"Volume {int(level)}.")
    except:
        speak("Volume error.")

def change_volume(delta):
    vol = get_volume_controller()
    if vol is None:
        speak("Volume unavailable.")
        return
    try:
        current = vol.GetMasterVolumeLevelScalar() * 100
        set_volume(max(0, min(100, current + delta)))
    except:
        speak("Volume error.")

# ---------- VOICE ----------
def speak(text):
    global current_status
    print(f"\n🤖 Ma: {text}")
    current_status = "speaking"
    update_ball_animation()
    try:
        pythoncom.CoInitialize()
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        speaker.Rate = 3
        speaker.Speak(text)
        time.sleep(0.2)
        pythoncom.CoUninitialize()
    except:
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.setProperty('rate', engine.getProperty('rate') + 50)
            engine.say(text)
            engine.runAndWait()
        except:
            pass
    current_status = "idle"
    update_ball_animation()

# ---------- LISTEN ----------
def listen():
    global current_status
    r = sr.Recognizer()
    with sr.Microphone() as source:
        current_status = "listening"
        update_ball_animation()
        r.adjust_for_ambient_noise(source, duration=0.5)
        try:
            audio = r.listen(source, timeout=4, phrase_time_limit=5)
        except:
            current_status = "idle"
            update_ball_animation()
            return ""
    try:
        text = r.recognize_google(audio)
        print(f"🗣️ You: {text}")
        current_status = "idle"
        update_ball_animation()
        return text.lower()
    except:
        return ""

# ---------- MOOD & LANG ----------
def detect_mood(text):
    if not text: return "calm"
    happy = ["happy", "joy", "excited", "great", "good", "awesome"]
    sad = ["sad", "down", "depressed", "lonely", "blue"]
    energetic = ["energetic", "pumped", "workout", "party", "dance"]
    calm = ["calm", "chill", "relax", "peaceful", "sleepy"]
    for w in happy:
        if w in text: return "happy"
    for w in sad:
        if w in text: return "sad"
    for w in energetic:
        if w in text: return "energetic"
    for w in calm:
        if w in text: return "calm"
    blob = TextBlob(text)
    return "happy" if blob.sentiment.polarity > 0.2 else "sad" if blob.sentiment.polarity < -0.2 else "calm"

def detect_language(text):
    if "tamil" in text: return "tamil"
    elif "malayalam" in text: return "malayalam"
    elif "kannada" in text: return "kannada"
    elif "telugu" in text: return "telugu"
    elif "hindi" in text: return "hindi"
    elif "english" in text: return "english"
    else: return None

# ---------- KNOWLEDGE ----------
def search_knowledge(query, length="short"):
    if not DDGS_AVAILABLE:
        return "Search engine not available. Install duckduckgo-search."
    try:
        with DDGS() as ddgs:
            answers = list(ddgs.answers(query))
            if answers:
                answer = answers[0].text
                words = answer.split()
                if length == "short":
                    return " ".join(words[:30])
                else:
                    return " ".join(words[:150])
            else:
                try:
                    import wikipedia
                    summary = wikipedia.summary(query, sentences=3 if length=="short" else 6)
                    return summary
                except:
                    return "No information found."
    except Exception as e:
        return f"Search error: {e}"

# ---------- OPEN COMMANDS ----------
def open_app_or_website(cmd):
    site_map = {
        "youtube": "https://youtube.com",
        "google": "https://google.com",
        "gmail": "https://gmail.com",
        "facebook": "https://facebook.com",
        "instagram": "https://instagram.com",
        "twitter": "https://twitter.com",
        "reddit": "https://reddit.com",
        "amazon": "https://amazon.com",
        "flipkart": "https://flipkart.com",
        "wikipedia": "https://wikipedia.org",
        "github": "https://github.com",
        "stackoverflow": "https://stackoverflow.com",
    }
    for name, url in site_map.items():
        if name in cmd:
            webbrowser.open(url)
            speak(f"Opening {name}")
            return True
    if any(ext in cmd for ext in [".com", ".org", ".in", ".net", ".io", ".co"]):
        if not cmd.startswith("http"):
            cmd = "https://" + cmd
        webbrowser.open(cmd)
        speak(f"Opening {cmd}")
        return True
    app_map = {
        "chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "spotify": "spotify.exe",
        "vlc": "vlc.exe",
        "explorer": "explorer.exe",
        "cmd": "cmd.exe",
        "powershell": "powershell.exe",
        "settings": "ms-settings:",
        "task manager": "taskmgr.exe",
        "paint": "mspaint.exe",
        "word": "winword.exe",
        "excel": "excel.exe",
        "powerpoint": "powerpnt.exe",
    }
    for app, exe in app_map.items():
        if app in cmd:
            try:
                if exe.endswith(":"):
                    os.system(f"start {exe}")
                else:
                    os.system(f"start {exe}")
                speak(f"Opening {app}")
                return True
            except:
                speak(f"Couldn't open {app}")
                return False
    try:
        webbrowser.open(f"https://{cmd}.com")
        speak(f"Opening {cmd}")
        return True
    except:
        os.system(f"start {cmd}")
        speak(f"Opening {cmd}")
        return True

# ---------- SPOTIFY ----------
def get_spotify_client():
    scope = "user-modify-playback-state user-read-playback-state"
    return spotipy.Spotify(auth_manager=SpotifyOAuth(
        client_id=SPOTIFY_CLIENT_ID,
        client_secret=SPOTIFY_CLIENT_SECRET,
        redirect_uri=SPOTIFY_REDIRECT_URI,
        scope=scope,
        open_browser=True
    ))

def get_trending_playlist(sp, language):
    if language and language != "english":
        query = f"top 50 {language} songs playlist"
    else:
        query = "today's top hits playlist"
    results = sp.search(q=query, type='playlist', limit=5)
    playlists = results['playlists']['items']
    if not playlists and language and language != "english":
        query = f"trending {language} hits playlist"
        results = sp.search(q=query, type='playlist', limit=5)
        playlists = results['playlists']['items']
    return playlists[0]['uri'] if playlists else None

def get_playlist_for_mood(sp, mood, language):
    query = f"{mood} {language} songs playlist"
    results = sp.search(q=query, type='playlist', limit=5)
    playlists = results['playlists']['items']
    return playlists[0]['uri'] if playlists else None

def play_playlist(sp, playlist_uri):
    devices = sp.devices()
    if not devices['devices']:
        speak("No Spotify device. Opening web.")
        return False
    sp.start_playback(device_id=devices['devices'][0]['id'], context_uri=playlist_uri)
    speak("Enjoy!")
    return True

def fallback_play(query_text):
    webbrowser.open(f"https://www.youtube.com/results?search_query={query_text.replace(' ', '+')}")
    speak("Opening YouTube.")

def play_music_for_mood_language(mood, language):
    if not mood:
        speak("Mood?")
        return False
    speak(f"Playing {mood} {language}.")
    try:
        sp = get_spotify_client()
        playlist_uri = get_playlist_for_mood(sp, mood, language)
        if playlist_uri:
            if not play_playlist(sp, playlist_uri):
                fallback_play(f"{mood} {language} songs")
        else:
            fallback_play(f"{mood} {language} songs")
    except:
        fallback_play(f"{mood} {language} songs")
    return True

def play_trending(language=None):
    lang_name = language if language else "global"
    speak(f"Trending {lang_name}.")
    try:
        sp = get_spotify_client()
        playlist_uri = get_trending_playlist(sp, language)
        if playlist_uri:
            if not play_playlist(sp, playlist_uri):
                fallback_play(f"top hits {language if language else ''}")
        else:
            fallback_play(f"top hits {language if language else ''}")
    except:
        fallback_play(f"top hits {language if language else ''}")

# ---------- GUI ----------
def update_ball_animation():
    def _update():
        if not is_awake:
            canvas.itemconfig(ball, fill="#4a4a4a", outline="#666666")
            canvas.itemconfig(star, text="💤", fill="#888888")
            canvas.itemconfig(name_text, text="Sleeping", fill="#666666")
            canvas.itemconfig(ring, outline="#444444")
        else:
            canvas.itemconfig(ball, fill="#6d28d9", outline="#8b5cf6")
            canvas.itemconfig(star, text="✦", fill="#ffffff")
            canvas.itemconfig(name_text, text="Ma", fill="#c084fc")
            canvas.itemconfig(ring, outline="#a855f7")
    root.after(0, _update)

def start_glow():
    if is_awake:
        width = canvas.itemcget(ring, "width")
        if width == "2":
            canvas.itemconfig(ring, width=8, outline="#c084fc")
            root.after(500, lambda: canvas.itemconfig(ring, width=2, outline="#a855f7"))
            root.after(1000, start_glow)
        else:
            root.after(1000, start_glow)
    else:
        root.after(1000, start_glow)

root = tk.Tk()
root.title("Ma")
root.geometry("180x180")
root.config(bg='black')
root.overrideredirect(True)
root.attributes('-topmost', True)
root.wm_attributes('-transparentcolor', 'black')

canvas = tk.Canvas(root, width=180, height=180, bg='black', highlightthickness=0)
canvas.pack()

ring = canvas.create_oval(15, 15, 165, 165, outline="#a855f7", width=2)
ball = canvas.create_oval(20, 20, 160, 160, fill="#6d28d9", outline="#8b5cf6", width=3)
star = canvas.create_text(90, 90, text="✦", font=("Segoe UI", 20), fill="#ffffff")
name_text = canvas.create_text(90, 140, text="Ma", font=("Segoe UI", 10, "bold"), fill="#c084fc")

def start_move(e): root.x = e.x; root.y = e.y
def stop_move(e): root.x = None; root.y = None
def do_move(e):
    deltax = e.x - root.x; deltay = e.y - root.y
    root.geometry(f"+{root.winfo_x()+deltax}+{root.winfo_y()+deltay}")
root.bind("<ButtonPress-1>", start_move)
root.bind("<ButtonRelease-1>", stop_move)
root.bind("<B1-Motion>", do_move)

def exit_app(e): global is_running; is_running = False; root.quit(); sys.exit()
root.bind("<Button-3>", exit_app)

# ---------- THE MAIN LOOP ----------
def assistant_loop():
    global is_running, is_awake, current_mood, last_query
    
    time.sleep(1)
    speak("Hello Nayeem, I'm Ma.")
    speak("Say Hello Ma.")
    
    while is_running:
        text = listen()
        if not text:
            continue

        if "shutdown" in text or "close" in text:
            speak("Goodbye Nayeem!")
            is_running = False
            root.after(200, root.quit)
            break

        if "goodbye" in text or "sleep" in text:
            if is_awake:
                is_awake = False
                update_ball_animation()
                speak("Going to sleep.")
                continue
            else:
                continue

        if not is_awake:
            if "hello ma" in text or "hi ma" in text:
                is_awake = True
                update_ball_animation()
                speak("Welcome back! Mood?")
                time.sleep(1)
                mood_response = listen()
                current_mood = detect_mood(mood_response)
                speak(f"{current_mood}.")
                speak("Language?")
                time.sleep(1)
                lang_response = listen()
                language = detect_language(lang_response)
                if not language:
                    language = "english"
                    speak("English.")
                play_music_for_mood_language(current_mood, language)
                speak("Done.")
            continue

        # KNOWLEDGE
        question_triggers = ["what is", "tell me about", "who is", "define", "explain", "what are"]
        is_question = False
        query = ""
        for trigger in question_triggers:
            if trigger in text:
                parts = text.split(trigger, 1)
                if len(parts) > 1:
                    query = parts[1].strip()
                    is_question = True
                    break
        if is_question and query:
            last_query = query
            answer = search_knowledge(query, "short")
            speak(answer)
            speak("Say tell me more if you want details.")
            continue

        if "tell me more" in text and last_query:
            answer = search_knowledge(last_query, "long")
            speak(answer)
            continue

        # OPEN COMMANDS
        if text.startswith("open ") or "launch " in text or "start " in text:
            thing = ""
            if text.startswith("open "):
                thing = text[5:].strip()
            else:
                for cmd in ["launch ", "start "]:
                    if cmd in text:
                        thing = text.split(cmd, 1)[1].strip()
                        break
            if thing:
                open_app_or_website(thing)
                continue

        # TIME
        if "time" in text and ("what" in text or "tell" in text):
            now = datetime.datetime.now().strftime("%I:%M %p")
            speak(f"The time is {now}.")
            continue

        # WEATHER
        if "weather" in text:
            words = text.split()
            city = "Hyderabad"
            for word in words:
                if word in ["hyderabad", "delhi", "mumbai", "chennai", "bangalore", "kolkata", "pune"]:
                    city = word
                    break
            try:
                url = f"https://wttr.in/{city}?format=%C+%t"
                response = requests.get(url, timeout=5)
                if response.status_code == 200:
                    weather = response.text.strip()
                    speak(f"{weather} in {city.capitalize()}.")
                else:
                    speak("Weather unavailable.")
            except:
                speak("Weather unavailable.")
            continue

        # MEDIA CONTROLS
        if "pause" in text or "stop" in text:
            pyautogui.press('playpause')
            speak("Paused.")
            continue
        if "resume" in text or "play" in text and "trending" not in text and "switch" not in text:
            pyautogui.press('playpause')
            speak("Resumed.")
            continue
        if "next" in text or "skip" in text:
            pyautogui.press('nexttrack')
            speak("Next.")
            continue
        if "previous" in text or "back" in text:
            pyautogui.press('prevtrack')
            speak("Previous.")
            continue

        # VOLUME
        if "volume up" in text or "louder" in text:
            change_volume(10)
            continue
        if "volume down" in text or "softer" in text:
            change_volume(-10)
            continue
        if "mute" in text:
            vol = get_volume_controller()
            if vol:
                vol.SetMute(True, None)
                speak("Muted.")
            continue
        if "unmute" in text:
            vol = get_volume_controller()
            if vol:
                vol.SetMute(False, None)
                speak("Unmuted.")
            continue
        if "set volume" in text or "volume to" in text:
            for word in text.split():
                if word.isdigit():
                    set_volume(int(word))
                    break
            continue

        # LANGUAGE SWITCH
        lang = detect_language(text)
        if lang and current_mood:
            speak(f"Switching to {lang}.")
            play_music_for_mood_language(current_mood, lang)
            speak("Done.")
            continue
        elif lang and not current_mood:
            speak("Tell your mood first.")
            continue

        # TRENDING
        if "trending" in text or "top hits" in text:
            lang = detect_language(text)
            play_trending(lang)
            speak("Done.")
            continue

        # WAKE WORD
        if "hello ma" in text or "hi ma" in text:
            speak("Mood?")
            time.sleep(1)
            mood_response = listen()
            current_mood = detect_mood(mood_response)
            speak(f"{current_mood}.")
            speak("Language?")
            time.sleep(1)
            lang_response = listen()
            language = detect_language(lang_response)
            if not language:
                language = "english"
                speak("English.")
            play_music_for_mood_language(current_mood, language)
            speak("Done.")
            continue

# ---------- START ----------
start_glow()
assistant_thread = threading.Thread(target=assistant_loop, daemon=True)
assistant_thread.start()
root.mainloop()