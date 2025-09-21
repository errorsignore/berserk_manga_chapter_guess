#!/usr/bin/env python3
# app.py
import os
import uuid
import time
import random
import threading
import requests
from io import BytesIO
from PIL import Image
from flask import Flask, request, jsonify, send_from_directory, render_template, abort

# ---------- Config ----------
API_BASE = "https://api.mangadex.org"
REQUEST_SLEEP = 0.25
MAX_RETRIES = 5
LANG_PRIORITY = ["en", "pt-br", "ja"]
BUFFER_SIZE = 5
CACHE_DIR = "cache"
PORT = int(os.environ.get("PORT", 5000))

os.makedirs(CACHE_DIR, exist_ok=True)

# In-memory games store: { game_id: { 'manga_name':..., 'manga_id':..., 'chapters': [...],
#                                    'buffer':[{'file':..., 'chapter':...},...], 'current':..., 'score':...,
#                                    'lock': threading.Lock() } }
GAMES = {}

app = Flask(__name__, static_folder="static", template_folder="templates")

# ---------- Helpers (MangaDex wrappers) ----------
def headers_for():
    return {"User-Agent": "mangadex-web-game/0.1"}

def search_manga(name):
    params = {"title": name, "limit": 10}
    for attempt in range(MAX_RETRIES):
        try:
            r = requests.get(f"{API_BASE}/manga", params=params, headers=headers_for(), timeout=15)
            r.raise_for_status()
            data = r.json().get("data", [])
            out = []
            for item in data:
                attrs = item.get("attributes", {}) or {}
                title_map = attrs.get("title") or {}
                title = title_map.get("en") if isinstance(title_map, dict) else str(title_map)
                if not title:
                    # if no en, take first available
                    if isinstance(title_map, dict) and title_map:
                        title = next(iter(title_map.values()))
                out.append({"id": item.get("id"), "title": title})
            return out
        except requests.RequestException:
            time.sleep(REQUEST_SLEEP * (attempt + 1))
    return []

def list_chapters(manga_id, langs=LANG_PRIORITY):
    chapters = []
    for lang in langs:
        offset = 0
        limit = 100
        while True:
            params = {
                "manga": manga_id,
                "translatedLanguage[]": lang,
                "limit": limit,
                "offset": offset,
                "order[chapter]": "asc"
            }
            try:
                r = requests.get(f"{API_BASE}/chapter", params=params, headers=headers_for(), timeout=15)
                r.raise_for_status()
                data = r.json().get("data", [])
                if not data:
                    break
                for ch in data:
                    attrs = ch.get("attributes", {}) or {}
                    chap_val = attrs.get("chapter")
                    # accept only numeric-looking chapter strings (e.g. "1", "12", "12.5")
                    if chap_val and (chap_val.replace(".", "", 1).isdigit()):
                        chapters.append({"id": ch.get("id"), "chapter": float(chap_val)})
                offset += len(data)
                if len(data) < limit:
                    break
            except requests.RequestException:
                time.sleep(REQUEST_SLEEP)
                break
        if chapters:
            # prefer first language that returned chapters
            break
    return chapters

def get_at_home(chapter_id):
    for attempt in range(MAX_RETRIES):
        try:
            r = requests.get(f"{API_BASE}/at-home/server/{chapter_id}", headers=headers_for(), timeout=15)
            r.raise_for_status()
            j = r.json()
            base_url = j.get("baseUrl")
            chap = j.get("chapter", {})
            chap_hash = chap.get("hash")
            data = chap.get("data") or []
            data_saver = chap.get("dataSaver") or []
            return base_url, chap_hash, data, data_saver
        except requests.RequestException:
            time.sleep(REQUEST_SLEEP * (attempt + 1))
    return None, None, [], []

# Save image to cache dir, return filename
def cache_image_from_url(img_url):
    try:
        r = requests.get(img_url, headers=headers_for(), timeout=20)
        r.raise_for_status()
        data = r.content
    except Exception:
        return None
    fname = f"{uuid.uuid4().hex}.jpg"
    path = os.path.join(CACHE_DIR, fname)
    try:
        # Optionally verify & re-encode image (Pillow) to ensure it's a jpg
        img = Image.open(BytesIO(data)).convert("RGB")
        img.save(path, format="JPEG", quality=85)
        return fname
    except Exception:
        # fallback: write raw bytes
        try:
            with open(path, "wb") as f:
                f.write(data)
            return fname
        except Exception:
            return None

# Background buffer fill for a game
def fill_buffer(game_id):
    game = GAMES.get(game_id)
    if not game:
        return
    while True:
        with game['lock']:
            cur_len = len(game['buffer'])
        if cur_len >= BUFFER_SIZE:
            return
        # fetch one page
        chapters = game['chapters']
        if not chapters:
            return
        # try a few times to get a valid page
        for _ in range(8):
            chap = random.choice(chapters)
            base, chap_hash, data, data_saver = get_at_home(chap['id'])
            pages = data_saver if data_saver else data
            if not pages or len(pages) <= 2:
                time.sleep(0.1)
                continue
            # choose random page excluding first and last
            page = random.choice(pages[1:-1]) if len(pages) > 2 else pages[0]
            mode = "data-saver" if (data_saver) else "data"
            img_url = f"{base}/{mode}/{chap_hash}/{page}"
            fname = cache_image_from_url(img_url)
            if fname:
                entry = {"file": fname, "chapter": chap['chapter']}
                with game['lock']:
                    game['buffer'].append(entry)
                break
            time.sleep(0.1)
        # polite pause
        time.sleep(REQUEST_SLEEP)

# ------------- Flask routes / API -------------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/search")
def api_search():
    q = request.args.get("name") or request.args.get("q")
    if not q:
        return jsonify({"error": "missing name"}), 400
    hits = search_manga(q.strip())
    return jsonify(hits)

@app.route("/api/start", methods=["POST"])
def api_start():
    data = request.json or {}
    manga_id = data.get("manga_id")
    manga_name = data.get("manga_name", "")
    if not manga_id:
        return jsonify({"error": "manga_id required"}), 400
    chapters = list_chapters(manga_id)
    if not chapters:
        return jsonify({"error": "no chapters found"}), 404
    game_id = uuid.uuid4().hex
    GAMES[game_id] = {
        "manga_name": manga_name,
        "manga_id": manga_id,
        "chapters": chapters,
        "buffer": [],
        "current": None,
        "score": 0,
        "lock": threading.Lock()
    }
    # fill buffer in background
    t = threading.Thread(target=fill_buffer, args=(game_id,), daemon=True)
    t.start()

    # wait briefly for first image (up to ~5s)
    waited = 0.0
    first = None
    while waited < 5.0:
        with GAMES[game_id]['lock']:
            if GAMES[game_id]['buffer']:
                first = GAMES[game_id]['buffer'].pop(0)
                GAMES[game_id]['current'] = first
                break
        time.sleep(0.2)
        waited += 0.2

    # if still nothing, return started but empty buffer
    resp = {"game_id": game_id, "started": True}
    if first:
        resp["image_url"] = f"/image/{first['file']}"
        resp["has_image"] = True
    else:
        resp["has_image"] = False
    return jsonify(resp)

@app.route("/api/next")
def api_next():
    game_id = request.args.get("game_id")
    if not game_id or game_id not in GAMES:
        return jsonify({"error": "invalid game_id"}), 400
    game = GAMES[game_id]
    with game['lock']:
        if not game['buffer']:
            # spawn fill in background and tell client to wait
            t = threading.Thread(target=fill_buffer, args=(game_id,), daemon=True)
            t.start()
            return jsonify({"status": "loading"}), 202
        nxt = game['buffer'].pop(0)
        game['current'] = nxt
    # trigger one more fill in background
    threading.Thread(target=fill_buffer, args=(game_id,), daemon=True).start()
    return jsonify({"image_url": f"/image/{nxt['file']}", "has_image": True})

def calculate_score(guess: float, actual: float, total_chapters: int) -> int:
    distance = abs(guess - actual)
    if distance == 0:
        return 10
    thresholds = [
        (0.005, 9),
        (0.01, 8),
        (0.02, 7),
        (0.05, 5),
        (0.10, 3),
        (0.20, 1),
    ]
    for frac, pts in thresholds:
        if distance <= total_chapters * frac:
            return pts
    return 0

@app.route("/api/guess", methods=["POST"])
def api_guess():
    data = request.json or {}
    game_id = data.get("game_id")
    guess = data.get("guess")
    if not game_id or game_id not in GAMES:
        return jsonify({"error": "invalid game_id"}), 400
    game = GAMES[game_id]
    with game['lock']:
        cur = game.get("current")
        if not cur:
            return jsonify({"error": "no current image"}), 400
        actual = float(cur['chapter'])
        try:
            g = float(guess)
        except Exception:
            return jsonify({"error": "invalid guess"}), 400
        pts = calculate_score(g, actual, len(game['chapters']))
        game['score'] += pts
        return jsonify({"points": pts, "total_score": game['score'], "actual": actual})

@app.route("/image/<path:filename>")
def serve_image(filename):
    # very simple file serve from local cache dir
    safe_path = os.path.join(CACHE_DIR, filename)
    if not os.path.exists(safe_path):
        abort(404)
    return send_from_directory(CACHE_DIR, filename)

# run
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=True)
