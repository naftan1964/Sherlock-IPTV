# Строки 1–50: Импорты, очередь источников и словари синонимов
import os
import re
import time
import urllib.parse
import urllib.request
from urllib.parse import urljoin

# Очередь источников: строго iLook -> Cleaner -> MyTV
# Значок MyTV заменён на 🟡, чтобы старая прошивка приставки не рисовала перечёркнутый квадрат
SOURCES = [
    {"name": "iLook",   "env": "URL_ILOOK",   "badge": "🔴"},
    {"name": "Cleaner", "env": "URL_CLEANER", "badge": "🔶"},
    {"name": "MyTV",    "env": "URL_MYTV",    "badge": "🔷"},
]


CHANNELS_FILE = "channels.txt"
OUTPUT_FILE = "master.m3u"
EPG_URL = "https://githubusercontent.com"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TIMEOUT = 10

ALIASES = {
    "megogo спорт": ["megogo sport"],
    "окко прайм спорт": ["okko prime sport", "окко спорт прайм", "okko sport prime"],
    "окко спорт": ["okko sport"],
    "box sportcast": ["sportcast", "box sportcast 1", "бокс спорткаст"],
    "9-1-1": ["911", "911 служба спасения", "служба спасения", "служба спасения emergency services"],
    "history 2": ["viju history 2", "viju+ history 2", "viasat history 2", "h2", "хистори 2"],
    "viju tv1000": ["viju tv 1000", "tv1000", "tv 1000"],
    "viju tv1000 action": ["viju tv 1000 action", "tv1000 action", "tv 1000 action"],
    "viju tv1000 русское": ["viju tv 1000 русское", "tv1000 русское", "tv 1000 русское"],
    "cineman air crash": ["cineman aircrash", "cineman авиакатастрофы"],
    "z!russian": ["z русское", "z кинозал русское", "кинозал z russian"],
    "z!comedy": ["z комедия", "z кинозал комедия", "кинозал z comedy"],
    "z!thriller": ["z триллер", "z кинозал триллер", "кинозал z thriller"],
    "z!action": ["z боевик", "z кинозал боевик", "кинозал z action"],
    "z!adventure": ["z приключения", "z кинозал приключения", "кинозал z adventure"],
    "z!detective": ["z детектив", "z кинозал детектив", "кинозал z detective"],
    "z!fantastic": ["z фантастика", "z кинозал фантастика", "кинозал z fantastic"],
    "z!science": ["z science", "z наука", "z! наука", "z кинозал наука", "кинозал z science"],
    "z!travel": ["z путешествия", "z кинозал путешествия", "кинозал z travel"],
    "euronews россия": ["euronews", "euronews russia", "euronews по-русски", "евроньюс", "евроньюс россия"],
    "центральное телевидение": ["центральное тв", "цтв"],
    "инфоканал": ["инфо канал", "инфоканал триколор", "нтв+ инфоканал", "промо тв", "promo"],
    "bcu action": ["bcu боевик", "bcu экшн"],
    "bcu catastrophe": ["bcu катастрофы", "bcu катастрофа"],
    "box kosmo": ["box cosmo", "box космос", "бокс космо"],
    "box history": ["box история", "бокс хистори"],
    "travelxp": ["travel xp", "travelxp europe", "travelxp de"],
}


# Строки 52–95: Чтение channels.txt и сопоставление названий каналов
def read_grouped_channels(filename):
    channels = []
    current_group = "Избранное"
    if not os.path.exists(filename):
        print(f"Файл {filename} не найден!")
        return channels
    with open(filename, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current_group = line.strip("[]").strip()
            else:
                channels.append((line.lower(), current_group))
    return channels


def has_timezone_shift(name):
    return bool(re.search(r'[\s\(\[][\+\-]\d{1,2}[\)\]]?\b', name))


def clean_title(name):
    name = name.lower().strip()
    for badge in ["🔴", "🟢", "🔵", "🟡", "⚪", "🔶", "🔷", "★"]:
        name = name.replace(badge, "")
    name = re.sub(r'[\(\[].*?[\)\]]', ' ', name)
    name = re.sub(
        r'\b(full\s*hd|fhd|orig|oric|ориг|ариг|aric|4k|uhd|ultra\s*hd|50\s*fps|60\s*fps|hd\s*50|hd|sd|1080p?|720p?|hdr|russia|rus|ru|by|ua|es|cz|nl|de|pl|uk|md|bg|az|pt|kz)\b',
        ' ',
        name,
    )
    name = re.sub(r'[^\w\sа-яёa-z0-9]', ' ', name)
    name = re.sub(r'\btv\b', 'тв', name)
    return re.sub(r'\s+', ' ', name).strip()



def is_channel_match(wanted, channel_name):
    c_clean = clean_title(channel_name)
    if not c_clean:
        return False
    for variant in [wanted] + ALIASES.get(wanted, []):
        w_clean = clean_title(variant)
        if w_clean and (w_clean == c_clean or c_clean == f"{w_clean} тв"):
            return True
    return False


# Строки 97–165: Глубокая проверка MPEG-TS пакетов против заглушек и битых потоков
def is_valid_ts_data(data):
    if not data or len(data) < 1880:
        return False
    head = data.split(b"\n", 1).pop(0).lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"404", b"403", b"error", b"no signal")):
        return False
    sync_pos = data.find(0x47)
    if sync_pos == -1:
        return False
    mv = memoryview(data)
    packets = 0
    for pos in range(sync_pos, len(data) - 4, 188):
        if mv.__getitem__(pos) != 0x47:
            return False
        pid = ((mv.__getitem__(pos + 1) & 0x1F) << 8) | mv.__getitem__(pos + 2)
        scrambling = (mv.__getitem__(pos + 3) & 0xC0) >> 6
        has_payload = (mv.__getitem__(pos + 3) & 0x10) != 0
        if 0x0020 <= pid < 0x1FFF and scrambling == 0 and has_payload:
            packets += 1
            if packets >= 3:
                return True
    return False


def fetch_bytes(url, max_bytes=16384, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return b""
        return resp.read(max_bytes)


def check_stream_alive(url):
    time.sleep(0.25)
    try:
        data = fetch_bytes(url, max_bytes=8192)
        if not data:
            return False

        if data.lstrip().startswith(b"#EXTM3U"):
            current_url = url
            text = data.decode("utf-8", errors="ignore")

            for _ in range(2):
                sub_links = [
                    line.strip() for line in text.splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                if not sub_links:
                    return False
                next_url = urljoin(current_url, sub_links.pop(0))
                if ".m3u8" in next_url.lower() and next_url != current_url:
                    sub_data = fetch_bytes(next_url, max_bytes=8192)
                    if not sub_data or not sub_data.lstrip().startswith(b"#EXTM3U"):
                        return False
                    current_url = next_url
                    text = sub_data.decode("utf-8", errors="ignore")
                else:
                    seg_data = fetch_bytes(next_url, max_bytes=16384)
                    return is_valid_ts_data(seg_data)
            return False

        return is_valid_ts_data(data)
    except Exception:
        return False
        
# Строки 167–195: Скачивание и разбор одного плейлиста из репозитория
def fetch_playlist(source_cfg):
    url = os.environ.get(source_cfg["env"], "").strip()
    if not url:
        print(f"[{source_cfg['name']}] Секрет {source_cfg['env']} пуст, пропускаем.")
        return []

    print(f"[{source_cfg['name']}] Загружаем плейлист...")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=25) as resp:
            lines = resp.read().decode("utf-8", errors="ignore").splitlines()
    except Exception as e:
        print(f"[{source_cfg['name']}] Ошибка загрузки: {e}")
        return []

    entries = []
    current_info = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            current_info = line
        elif line.startswith(("http://", "https://")) and current_info:
            raw_name = current_info.rsplit(",", 1).pop().strip()
            if not has_timezone_shift(raw_name):
                entries.append({
                    "source": source_cfg["name"],
                    "badge": source_cfg["badge"],
                    "raw_name": raw_name,
                    "info": current_info,
                    "url": line,
                })
            current_info = ""

    print(f"[{source_cfg['name']}] Найдено записей: {len(entries)}")
    return entries


# Строки 197–258: Твоя эталонная сортировка 5 слотов (тяжёлые — строго только в 1-й слот)
def classify_stream_slot(name):
    n = name.lower()
    # 1. Явные пометки 720 -> в 5-й слот
    if "720" in n:
        return "slot5_720"
    # 2. Full HD, HD 50 (50/60 fps), Aric, Orig -> строго ТОЛЬКО в 1-й слот
    if re.search(r"\b(full\s*hd|fhd|1080p?|50\s*fps|60\s*fps|hd\s*50|orig|ориг|ариг|aric)\b", n):
        return "slot1_only"
    # 3. Чистый HD (25 fps) -> в 2-4 слоты (или в 1-й, если нет тяжёлых)
    if re.search(r"\bhd\b", n):
        return "hd_general"
    # 4. Лёгкий поток без приставок -> в 5-й слот
    return "slot5_plain"


def select_five_streams(candidates):
    slot1_only = []
    hd_general = []
    slot5_720 = []
    slot5_plain = []

    seen_urls = set()
    seen_stream_ids = set()

    # Проходим строго по очереди iLook -> Cleaner -> MyTV
    for item in candidates:
        url = item["url"]
        if url in seen_urls:
            continue

        # Отсекаем дубли зеркал с одинаковым ID канала в одном источнике
        id_match = re.search(r"/iptv/[^/]+/([^/]+)/", url)
        stream_key = f"{item['source']}_{id_match.group(1)}" if id_match else url
        if stream_key in seen_stream_ids:
            continue

        # Если уже набрали максимум для всех слотов с запасом, не тратим время на лишние проверки
        if len(slot1_only) >= 1 and len(hd_general) >= 4 and (len(slot5_plain) + len(slot5_720)) >= 2:
            break

        if not check_stream_alive(url):
            continue

        seen_urls.add(url)
        seen_stream_ids.add(stream_key)

        cat = classify_stream_slot(item["raw_name"])
        if cat == "slot1_only":
            slot1_only.append(item)
        elif cat == "hd_general":
            hd_general.append(item)
        elif cat == "slot5_720":
            slot5_720.append(item)
        else:
            slot5_plain.append(item)

    result = []

    # Слот 1: 1 тяжёлый (Full HD / HD 50 / Orig) или, если их нет, 1 чистый HD
    if slot1_only:
        result.append(slot1_only.pop(0))
    elif hd_general:
        result.append(hd_general.pop(0))

    # Слоты 2, 3, 4: до трёх чистых HD (25 fps) — тяжёлые сюда строго не попадают
    result.extend(hd_general[:3])

    # Слот 5: лёгкий поток (сначала обычный без HD, если нет — 720p)
    if slot5_plain:
        result.append(slot5_plain.pop(0))
    elif slot5_720:
        result.append(slot5_720.pop(0))

    # Если у канала вообще нет HD (или их меньше трёх), добиваем до 5 слотов лёгкими/обычными потоками
    for item in slot5_plain + slot5_720:
        if len(result) >= 5:
            break
        result.append(item)

    return result[:5]


# Строки 260–285: Отправка отчёта в Telegram
def send_telegram_report(text):
    raw_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    raw_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

    m_token = re.search(r"\d+:[A-Za-z0-9_-]+", raw_token)
    chat_id = re.sub(r"[^0-9-]", "", raw_chat_id)

    if not m_token or not chat_id:
        print("Telegram секреты не заданы.")
        return

    token = m_token.group(0)
    api_url = "/".join(["https://telegram.org", f"bot{token}", "sendMessage"])
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:3800]}).encode("utf-8")

    try:
        req = urllib.request.Request(api_url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            print("Отчёт успешно отправлен в Telegram!")
    except Exception as e:
        print(f"Ошибка отправки в Telegram: {e}")



def main():
    wanted_list = read_grouped_channels(CHANNELS_FILE)
    if not wanted_list:
        print("Список channels.txt пуст.")
        return

    all_entries = []
    for src in SOURCES:
        all_entries.extend(fetch_playlist(src))

    output_lines = [f'#EXTM3U url-tvg="{EPG_URL}"']
    found_channels = 0
    total_streams = 0
    missing = []

    for wanted_name, group_name in wanted_list:
        matches = [e for e in all_entries if is_channel_match(wanted_name, e["raw_name"])]
        if not matches:
            missing.append(wanted_name)
            continue

        chosen = select_five_streams(matches)
        if not chosen:
            missing.append(wanted_name)
            continue

        found_channels += 1
        for stream in chosen:
            total_streams += 1
            info = stream["info"]
            m_id = re.search(r'tvg-id="([^"]*)"', info)
            m_logo = re.search(r'tvg-logo="([^"]*)"', info)

            id_part = f' tvg-id="{m_id.group(1)}"' if (m_id and m_id.group(1)) else ""
            logo_part = f' tvg-logo="{m_logo.group(1)}"' if (m_logo and m_logo.group(1)) else ""
             
            clean_raw = re.sub(r"^[🔴🟢🔵🟡⚪🔶🔷★\s]+", "", stream["raw_name"]).strip()

            display_name = f'{stream["badge"]} {clean_raw}'

            output_lines.append(f'#EXTINF:-1{id_part}{logo_part} group-title="{group_name}",{display_name}')
            output_lines.append(stream["url"])

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(output_lines) + "\n")

    report = (
        f"🕵️‍♂️ Sherlock IPTV: сборка завершена!\n"
        f"📺 Каналов собрано: {found_channels} из {len(wanted_list)}\n"
        f"📡 Всего рабочих потоков: {total_streams}\n"
    )
    if missing:
        report += f"⚠️ Не найдены / отсеяны: {', '.join(missing[:10])}"

    print(report)
    send_telegram_report(report)


if __name__ == "__main__":
    main()


