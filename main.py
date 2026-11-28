# Строки 1–35: Импорты и конфигурация источников
import os
import re
import time
import urllib.parse
import requests

# Очередь источников: строго iLook -> Cleaner -> MyTV
SOURCES = [
    {"name": "iLook",   "env": "URL_ILOOK",   "badge": "🔴"},
    {"name": "Cleaner", "env": "URL_CLEANER", "badge": "🟢"},
    {"name": "MyTV",    "env": "URL_MYTV",    "badge": "🔵"},
]

CHANNELS_FILE = "channels.txt"
OUTPUT_FILE = "master.m3u"
EPG_URL = "https://githubusercontent.com"

# Слова-маркеры заглушек в названиях или ссылках
STUB_KEYWORDS = [
    "заглушка", "stub", "offline", "no signal", "нет сигнала",
    "профилактика", "banner", "promo", "тест", "test card",
    "error", "unavailable", "не работает", "временно"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


# Строки 37–65: Чтение списка нужных групп и каналов из channels.txt
def load_target_channels(filepath):
    targets = []
    current_group = "Избранное"
    if not os.path.exists(filepath):
        print(f"Файл {filepath} не найден!")
        return targets

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current_group = line[1:-1].strip()
            else:
                targets.append({
                    "group": current_group,
                    "name": line,
                    "norm": normalize_name(line)
                })
    return targets


# Строки 67–85: Нормализация имени канала для точного поиска без учёта качества
def normalize_name(name):
    s = name.lower()
    for badge in ["🔴", "🟢", "🔵", "🟡", "⚪"]:
        s = s.replace(badge, "")
    # Убираем приписки качества для сопоставления базового имени
    s = re.sub(r"\b(hd|full\s*hd|fhd|uhd|4k|sd|lite|orig|original|50|60|fps|hq|lq)\b", "", s)
    s = re.sub(r"[^a-zа-яё0-9]+", "", s)
    return s.strip()


# Строки 87–135: Скачивание и разбор одного плейлиста из репозитория
def fetch_and_parse_playlist(source_cfg):
    url = os.environ.get(source_cfg["env"], "").strip()
    if not url:
        print(f"[{source_cfg['name']}] Переменная {source_cfg['env']} пуста, пропускаем.")
        return []

    print(f"[{source_cfg['name']}] Загружаем плейлист...")
    try:
        resp = requests.get(url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        lines = resp.text.splitlines()
    except Exception as e:
        print(f"[{source_cfg['name']}] Ошибка загрузки: {e}")
        return []

    entries = []
    current_inf = None

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            current_inf = line
        elif not line.startswith("#") and current_inf:
            # Извлекаем отображаемое название после последней запятой
            parts = current_inf.split(",", 1)
            raw_title = parts[1].strip() if len(parts) > 1 else "Без названия"
            meta = parts[0]

            # Извлекаем tvg-id и tvg-logo, если есть
            tvg_id_m = re.search(r'tvg-id="([^"]*)"', meta)
            tvg_logo_m = re.search(r'tvg-logo="([^"]*)"', meta)

            entries.append({
                "source": source_cfg["name"],
                "badge": source_cfg["badge"],
                "raw_title": raw_title,
                "norm": normalize_name(raw_title),
                "tvg_id": tvg_id_m.group(1) if tvg_id_m else "",
                "tvg_logo": tvg_logo_m.group(1) if tvg_logo_m else "",
                "url": line
            })
            current_inf = None

    print(f"[{source_cfg['name']}] Найдено записей: {len(entries)}")
    return entries
# Строки 137–162: Классификация качества потока (orig / hd / lite / simple)
def classify_quality(title, url):
    text = f"{title} {url}".lower()
    if any(k in text for k in ["orig", "original", "4k", "uhd", "full hd", "fhd", "50fps", "60fps", "hevc"]):
        return "orig"
    if any(k in text for k in ["lite", "sd", "720", "480", "360", "low", "lq", "mobile", "эконом", "легк"]):
        return "lite"
    if any(k in text for k in ["hd", "1080", "hq"]):
        return "hd"
    return "simple"


# Строки 164–215: Неспешная и тщательная проверка потока на заглушки и работоспособность
def is_stream_alive(entry):
    url = entry["url"]
    title_low = entry["raw_title"].lower()
    url_low = url.lower()

    # 1. Отсев по стоп-словам в названии и URL
    for word in STUB_KEYWORDS:
        if word in title_low or word in url_low:
            return False

    # Пауза, чтобы не торопиться и не словить бан от серверов
    time.sleep(0.35)

    try:
        with requests.get(url, headers=HEADERS, timeout=12, stream=True, allow_redirects=True) as resp:
            if resp.status_code != 200:
                return False

            final_url = resp.url.lower()
            for word in STUB_KEYWORDS:
                if word in final_url:
                    return False

            ctype = resp.headers.get("Content-Type", "").lower()
            # Если отдали картинку или HTML-страницу ошибки вместо видео/плейлиста
            if any(bad in ctype for bad in ["image/", "text/html"]):
                return False

            # Читаем первые 2 КБ содержимого потока
            chunk = b""
            for part in resp.iter_content(chunk_size=1024):
                if part:
                    chunk += part
                if len(chunk) >= 2048:
                    break

            if len(chunk) < 64:
                return False

            # Если это HLS-манифест (.m3u8), проверяем наличие реальных сегментов или подпотоков
            if "mpegurl" in ctype or ".m3u8" in final_url or chunk.lstrip().startswith(b"#EXTM3U"):
                manifest = chunk.decode("utf-8", errors="ignore")
                if "#EXT-X-ENDLIST" in manifest and manifest.count("#EXTINF") <= 1:
                    # Короткий зацикленный ролик-заглушка из 1 сегмента
                    return False
                if "#EXTINF" not in manifest and "#EXT-X-STREAM-INF" not in manifest:
                    return False

            return True
    except Exception:
        return False


# Строки 217–268: Каскадный подбор ровно 5 рабочих потоков по твоей схеме
def select_five_streams(candidates):
    origs, hds, lites, simples = [], [], [], []
    seen_urls = set()

    # Проходим строго по очереди iLook -> Cleaner -> MyTV и проверяем только нужное
    for item in candidates:
        if item["url"] in seen_urls:
            continue
        # Если уже набрали с запасом для всех слотов, дальше не дёргаем серверы
        if len(origs) >= 2 and len(hds) >= 5 and len(lites) >= 2:
            break

        if not is_stream_alive(item):
            continue

        seen_urls.add(item["url"])
        q = classify_quality(item["raw_title"], item["url"])
        if q == "orig":
            origs.append(item)
        elif q == "hd":
            hds.append(item)
        elif q == "lite":
            lites.append(item)
        else:
            simples.append(item)

    selected = []
    used = set()

    def pick_from(pools):
        for pool in pools:
            for item in pool:
                if item["url"] not in used:
                    used.add(item["url"])
                    selected.append(item)
                    return True
        return False

    # Слот 1: Без отсеивания (любой лучший: orig -> hd -> simple -> lite)
    pick_from([origs, hds, simples, lites])

    # Слоты 2, 3, 4: Чистые HD (если не хватает — простые, затем остатки)
    for _ in range(3):
        pick_from([hds, simples, origs, lites])

    # Слот 5: Лёгкий (если нет лёгких -> 5-й HD -> простые)
    pick_from([lites, hds, simples, origs])

    return selected


# Строки 270–320: Сборка master.m3u, отправка отчёта в Telegram и точка входа
# Строки 270–285: Сборка master.m3u, отправка отчёта в Telegram и точка входа
def send_telegram_report(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Telegram секреты не заданы, отчёт выведен только в консоль.")
        return

    # Очищаем токен, если в секрет случайно вставили полный URL
    if "/bot" in token:
        token = token.split("/bot", 1)[1].split("/")[0]

    api_url = f"https://telegram.org{token}/sendMessage"
    try:
        resp = requests.post(api_url, data={"chat_id": chat_id, "text": text}, timeout=15)
        if resp.status_code != 200:
            print(f"Telegram API вернул ошибку {resp.status_code}: {resp.text}")
    except Exception as e:
        print(f"Ошибка отправки в Telegram: {e}")



def main():
    targets = load_target_channels(CHANNELS_FILE)
    if not targets:
        print("Список каналов пуст. Завершаем работу.")
        return

    all_entries = []
    for src in SOURCES:
        all_entries.extend(fetch_and_parse_playlist(src))

    output_lines = [f'#EXTM3U url-tvg="{EPG_URL}"']
    total_streams = 0
    found_channels = 0
    missing_channels = []

    for target in targets:
        matches = [e for e in all_entries if e["norm"] == target["norm"]]
        if not matches:
            missing_channels.append(target["name"])
            continue

        chosen = select_five_streams(matches)
        if not chosen:
            missing_channels.append(target["name"])
            continue

        found_channels += 1
        for stream in chosen:
            total_streams += 1
            tvg_id = f' tvg-id="{stream["tvg_id"]}"' if stream["tvg_id"] else ""
            tvg_logo = f' tvg-logo="{stream["tvg_logo"]}"' if stream["tvg_logo"] else ""
            group = f' group-title="{target["group"]}"'
            display_name = f'{stream["badge"]} {stream["raw_title"]}'

            output_lines.append(f'#EXTINF:-1{tvg_id}{tvg_logo}{group},{display_name}')
            output_lines.append(stream["url"])

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(output_lines) + "\n")

    report = (
        f"🕵️‍♂️ Sherlock IPTV: сборка завершена!\n"
        f"📺 Каналов собрано: {found_channels} из {len(targets)}\n"
        f"📡 Всего рабочих потоков: {total_streams}\n"
    )
    if missing_channels:
        report += f"⚠️ Не найдены / отсеяны: {', '.join(missing_channels[:10])}"

    print(report)
    send_telegram_report(report)


if __name__ == "__main__":
    main()

