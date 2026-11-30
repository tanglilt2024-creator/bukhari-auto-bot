import os
import json
import asyncio
import textwrap
import requests
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
import edge_tts
from moviepy.editor import ImageClip, AudioFileClip
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

WIDTH, HEIGHT = 1080, 1920
BG_COLOR = (18, 28, 38)
TEXT_COLOR = (255, 255, 255)
ACCENT_COLOR = (212, 175, 55)
FONT_PATH = "arabic_font.ttf"

DATA_FILE = "bukhari.json"
STATE_FILE = "state.json"


def ensure_arabic_font():
    if os.path.exists(FONT_PATH):
        return FONT_PATH
    url = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Regular.ttf"
    try:
        r = requests.get(url, timeout=30)
        if r.status_code == 200 and len(r.content) > 10000:
            with open(FONT_PATH, "wb") as f:
                f.write(r.content)
            return FONT_PATH
    except Exception as e:
        print("تعذر تحميل الخط تلقائياً:", e)
    return None


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def prepare_arabic(text: str, max_chars: int = 32) -> str:
    lines = textwrap.wrap(text, width=max_chars)
    out = []
    for line in lines:
        reshaped = arabic_reshaper.reshape(line)
        out.append(get_display(reshaped))
    return "\n".join(out)


def create_image(hadith_text: str, source_text: str, out_img: str):
    font_file = ensure_arabic_font()
    img = Image.new("RGB", (WIDTH, HEIGHT), color=BG_COLOR)
    draw = ImageDraw.Draw(img)

    if font_file:
        title_font = ImageFont.truetype(font_file, 54)
        body_font = ImageFont.truetype(font_file, 50)
        source_font = ImageFont.truetype(font_file, 38)
    else:
        title_font = ImageFont.load_default()
        body_font = ImageFont.load_default()
        source_font = ImageFont.load_default()

    short_text = hadith_text if len(hadith_text) <= 420 else hadith_text[:417] + "..."

    header = prepare_arabic("قَالَ رَسُولُ اللَّهِ ﷺ", 38)
    body = prepare_arabic(short_text, 30)
    footer = prepare_arabic(source_text, 42)

    draw.multiline_text((WIDTH / 2, 340), header, font=title_font, fill=ACCENT_COLOR, anchor="mm", align="center")
    draw.multiline_text((WIDTH / 2, HEIGHT / 2), body, font=body_font, fill=TEXT_COLOR, anchor="mm", align="center", spacing=22)
    draw.multiline_text((WIDTH / 2, HEIGHT - 300), footer, font=source_font, fill=ACCENT_COLOR, anchor="mm", align="center")

    img.save(out_img)


async def create_audio(spoken_text: str, out_mp3: str):
    comm = edge_tts.Communicate(spoken_text, "ar-SA-HamedNeural", rate="-5%")
    await comm.save(out_mp3)


def build_video(hadith_id, hadith_text, source_text):
    img_path = f"temp_{hadith_id}.png"
    mp3_path = f"temp_{hadith_id}.mp3"
    mp4_path = f"hadith_{hadith_id}.mp4"

    spoken = f"قال رسول الله صلى الله عليه وسلم: {hadith_text}. {source_text}"
    asyncio.run(create_audio(spoken, mp3_path))
    create_image(hadith_text, source_text, img_path)

    audio = AudioFileClip(mp3_path)
    clip = ImageClip(img_path).set_duration(audio.duration).set_audio(audio)
    clip.write_videofile(mp4_path, fps=24, codec="libx264", audio_codec="aac", logger=None)

    clip.close()
    audio.close()
    return mp4_path, img_path, mp3_path


def upload_to_youtube(video_path: str, title: str, description: str):
    client_id = os.getenv("YT_CLIENT_ID")
    client_secret = os.getenv("YT_CLIENT_SECRET")
    refresh_token = os.getenv("YT_REFRESH_TOKEN")
    if not all([client_id, client_secret, refresh_token]):
        print("تخطي يوتيوب: مفاتيح API غير مضبوطة.")
        return False

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": ["صحيح البخاري", "حديث شريف", "Shorts"],
            "categoryId": "27",
        },
        "status": {"privacyStatus": "public"},
    }
    media = MediaFileUpload(video_path, chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = request.execute()
    print("تم الرفع إلى يوتيوب بنجاح. ID:", response.get("id"))
    return True


def upload_to_facebook(video_path: str, description: str):
    page_id = os.getenv("FB_PAGE_ID")
    access_token = os.getenv("FB_ACCESS_TOKEN")
    if not all([page_id, access_token]):
        print("تخطي فيسبوك: مفاتيح API غير مضبوطة.")
        return False

    url = f"https://graph-video.facebook.com/v21.0/{page_id}/videos"
    with open(video_path, "rb") as f:
        res = requests.post(
            url,
            data={"access_token": access_token, "description": description},
            files={"source": f},
            timeout=300,
        )
    if res.status_code == 200:
        print("تم الرفع إلى فيسبوك بنجاح.")
        return True
    print("فشل رفع فيسبوك:", res.text)
    return False


def upload_to_tiktok(video_path: str, title: str):
    access_token = os.getenv("TT_ACCESS_TOKEN")
    if not access_token:
        print("تخطي تيك توك: مفتاح الوصول غير مضبوط.")
        return False

    file_size = os.path.getsize(video_path)
    init_url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    payload = {
        "post_info": {
            "title": title[:150],
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": file_size,
            "chunk_size": file_size,
            "total_chunk_count": 1,
        },
    }
    init_res = requests.post(init_url, headers=headers, json=payload, timeout=60).json()
    upload_url = init_res.get("data", {}).get("upload_url")
    if not upload_url:
        print("فشل تهيئة رفع تيك توك:", init_res)
        return False

    with open(video_path, "rb") as f:
        put_res = requests.put(
            upload_url,
            headers={
                "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                "Content-Type": "video/mp4",
            },
            data=f,
            timeout=300,
        )
    if put_res.status_code in (200, 201, 204):
        print("تم إرسال الفيديو إلى تيك توك بنجاح.")
        return True
    print("فشل رفع ملف تيك توك:", put_res.status_code, put_res.text)
    return False


def cleanup_files(*paths):
    for p in paths:
        if p and os.path.exists(p):
            os.remove(p)


def main():
    hadiths = load_json(DATA_FILE, [])
    state = load_json(STATE_FILE, {"last_index": 0})
    idx = state.get("last_index", 0)

    if idx >= len(hadiths):
        print("تم نشر جميع الأحاديث في الملف.")
        return

    item = hadiths[idx]
    hadith_id = item.get("id", idx + 1)
    hadith_text = item.get("arabic", "").strip()
    source_text = item.get("source", f"صحيح البخاري - حديث {hadith_id}")

    title = f"صحيح البخاري | حديث رقم {hadith_id} #shorts"
    description = f"{hadith_text}\n\n{source_text}\n#صحيح_البخاري #حديث_شريف #القرآن_والسنة"

    mp4_path, img_path, mp3_path = build_video(hadith_id, hadith_text, source_text)

    try:
        upload_to_youtube(mp4_path, title, description)
        upload_to_facebook(mp4_path, description)
        upload_to_tiktok(mp4_path, title)
    finally:
        cleanup_files(mp4_path, img_path, mp3_path)

    state["last_index"] = idx + 1
    save_json(STATE_FILE, state)
    print(f"اكتمل معالجة الحديث رقم {hadith_id}. المؤشر التالي: {state['last_index']}")


if __name__ == "__main__":
    main()
