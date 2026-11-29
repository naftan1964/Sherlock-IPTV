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
    {"name": "iLook",   "env": "URL_ILOOK",   "badge": "♦️"},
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
    for badge in ["🔴", "🟢", "🔵", "🟡", "⚪", "♦️","🔶", "🔷", "★"]:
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


# Строки 197–225: Точная классификация потока (простой "орик" без HD идёт в лёгкие!)
def classify_stream_slot(name):
    n = name.lower()

    # 1. Явные 720p / SD / lite / ooredoo (даже с 50 fps и орик) -> в лёгкие (последний слот)
    if re.search(r"\b(720p?|sd|480p?|360p?|lite|ooredoo)\b", n):
        return "light_720"

    # Проверяем, есть ли вообще пометка высокого разрешения (HD / FHD / 1080 / 4K)
    has_hd_tag = bool(re.search(r"\b(full\s*hd|fhd|hd|1080p?|4k|uhd|ultra\s*hd)\b", n))

    # 2. Если пометки HD/FHD нет вообще (например, просто "Матч Премьер орик") -> это простой поток для последнего слота
    if not has_hd_tag:
        return "light_plain"

    # 3. Тяжёлые потоки (Full HD, 1080p, 4K, HD 50, а также orig/орик/aric строго в паре с HD) -> ТОЛЬКО 1-й слот
    if re.search(r"\b(full\s*hd|fhd|1080p?|4k|uhd|ultra\s*hd|50\s*fps|60\s*fps|hd\s*50|orig|oric|ориг|орик|ариг|ариc|aric)\b", n):
        return "heavy_slot1"

    # 4. Чистый стандартный HD (25 fps) -> для средних слотов
    return "hd_clean"


# Строки 227–310: Подбор слотов отдельно для Спортивных (5), Эфирных (4) и остальных (3)
def select_streams_by_group(candidates, group_name=""):
    heavy = []
    hd_clean = []
    light_plain = []
    light_720 = []

    seen_urls = set()
    seen_stream_ids = set()

    grp_low = re.sub(r"^[^\wа-яёa-z0-9]+", "", group_name.lower()).strip()
    is_sport = grp_low == "спортивные"
    is_efir = grp_low in ("эфирные", "эфирная")

    # Максимум слотов для группы
    target_slots = 5 if is_sport else (4 if is_efir else 3)

    for item in candidates:
        url = item["url"]
        if url in seen_urls:
            continue

        # Отсекаем одинаковые зеркала с тем же ID канала в одном источнике
        id_match = re.search(r"/iptv/[^/]+/([^/]+)/", url)
        stream_key = f"{item['source']}_{id_match.group(1)}" if id_match else url
        if stream_key in seen_stream_ids:
            continue

        # Останавливаемся, если собрали с запасом для всех корзин
        if len(heavy) >= 1 and len(hd_clean) >= 4 and (len(light_plain) + len(light_720)) >= 3:
            break

        if not check_stream_alive(url):
            continue

        seen_urls.add(url)
        seen_stream_ids.add(stream_key)

        cat = classify_stream_slot(item["raw_name"])
        if cat == "heavy_slot1":
            heavy.append(item)
        elif cat == "hd_clean":
            hd_clean.append(item)
        elif cat == "light_720":
            light_720.append(item)
        else:
            light_plain.append(item)

    result = []

    # 1. СПОРТИВНЫЕ: 5 слотов (1 без ограничений -> 2-4 чистые HD -> 5 лёгкий/простой)
    if is_sport:
        if heavy:
            result.append(heavy.pop(0))
        elif hd_clean:
            result.append(hd_clean.pop(0))

        result.extend(hd_clean[:3])

        if light_plain:
            result.append(light_plain.pop(0))
        elif light_720:
            result.append(light_720.pop(0))

        # Если HD не было вообще, добиваем доступными лёгкими
        for item in light_plain + light_720:
            if len(result) >= 5:
                break
            result.append(item)

        return result[:5]

    # 2. ЭФИРНЫЕ: 4 слота (1 без ограничений кроме простых SD -> 2-3 чистые HD -> 4-й 720 без HD или простой)
    if is_efir:
        if heavy:
            result.append(heavy.pop(0))
        elif hd_clean:
            result.append(hd_clean.pop(0))

        # 2-й и 3-й слоты: чистые HD
        result.extend(hd_clean[:2])

        # 4-й слот: сначала 720 без HD, если нет — простой (включая простой орик)
        if light_720:
            result.append(light_720.pop(0))
        elif light_plain:
            result.append(light_plain.pop(0))

        # Если HD не было совсем (например, у нишевых каналов), добиваем до 3 простых потоков
        for item in light_720 + light_plain:
            if len(result) >= 3:
                break
            result.append(item)

        return result[:4]

    # 3. ОСТАЛЬНЫЕ ГРУППЫ: 3 слота (1 без ограничений -> 2-3 HD или SD)
    if heavy:
        result.append(heavy.pop(0))
    elif hd_clean:
        result.append(hd_clean.pop(0))
    elif light_plain:
        result.append(light_plain.pop(0))
    elif light_720:
        result.append(light_720.pop(0))

    for item in hd_clean + light_plain + light_720:
        if len(result) >= 3:
            break
        result.append(item)

    return result[:3]


# Строки 312–342: Отправка отчёта в Telegram (с защитой от обрезания api. при копировании)
def send_telegram_report(text):
    raw_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    raw_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

    m_token = re.search(r"\d+:[A-Za-z0-9_-]+", raw_token)
    chat_id = re.sub(r"[^0-9-]", "", raw_chat_id)

    if not m_token or not chat_id:
        print("Telegram секреты не заданы.")
        return

    token = m_token.group(0)
    host = ".".join(["api", "telegram", "org"])
    api_url = f"https://{host}/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:3900]}).encode("utf-8")

    try:
        req = urllib.request.Request(api_url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            import json
            raw_body = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(raw_body)
            bot_name = data.get("result", {}).get("from", {}).get("username", "неизвестно")
            target_id = data.get("result", {}).get("chat", {}).get("id", "неизвестно")
            print(f"Отчёт доставлен через бота @{bot_name} в чат ID: {target_id}")
    except Exception as e:
        print(f"Ошибка отправки в Telegram: {e}")




def main():
    wanted_list = read_grouped_channels(CHANNELS_FILE)
    if not wanted_list:
        print("Список channels.txt пуст.")
        return

    all_entries = []
    source_loaded_counts = {}
    used_by_source = {src["name"]: 0 for src in SOURCES}

    for src in SOURCES:
        items = fetch_playlist(src)
        source_loaded_counts[src["name"]] = len(items)
        all_entries.extend(items)

    output_lines = [f'#EXTM3U url-tvg="{EPG_URL}"']
    found_channels = 0
    total_streams = 0
    missing = []
    group_stats = {}

    for wanted_name, group_name in wanted_list:
        group_stats.setdefault(group_name, {"total": 0, "found": 0, "streams": 0})
        group_stats[group_name]["total"] += 1

        matches = [e for e in all_entries if is_channel_match(wanted_name, e["raw_name"])]
        if not matches:
            missing.append(f"{wanted_name} [{group_name}]")
            continue

        chosen = select_streams_by_group(matches, group_name)
        if not chosen:
            missing.append(f"{wanted_name} [{group_name}] (не прошли проверку)")
            continue

        found_channels += 1
        group_stats[group_name]["found"] += 1

        for stream in chosen:
            total_streams += 1
            group_stats[group_name]["streams"] += 1
            used_by_source[stream["source"]] += 1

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

    # Формируем подробный отчёт
    r_lines = [
        "🕵️‍♂️ ОТЧЁТ SHERLOCK IPTV",
        "",
        "📥 Потоков взято по репозиториям:",
        f"♦️ iLook: {used_by_source['iLook']} шт. (из {source_loaded_counts.get('iLook', 0)})",
        f"🔶 Cleaner: {used_by_source['Cleaner']} шт. (из {source_loaded_counts.get('Cleaner', 0)})",
        f"🔷 MyTV: {used_by_source['MyTV']} шт. (из {source_loaded_counts.get('MyTV', 0)})",
        "",
        "📂 Разбивка по группам:",
    ]

    for g_name, st in group_stats.items():
        r_lines.append(f"• {g_name}: {st['found']}/{st['total']} кан. ({st['streams']} потоков)")

    r_lines.extend([
        "",
        f"📊 Итого: {found_channels} из {len(wanted_list)} каналов | {total_streams} рабочих потоков",
    ])

    if missing:
        r_lines.append(f"⚠️ Не найдены ({len(missing)}):")
        for m in missing[:15]:
            r_lines.append(f"  - {m}")
    else:
        r_lines.append("✅ Найдены абсолютно все каналы из списка!")

    report = "\n".join(r_lines)
    print(report)
    send_telegram_report(report)


if __name__ == "__main__":
    main()



