# Инструкции для ИИ-агента проекта RED VOZ INFO

- Общайся, пиши комментарии в коде и сообщения коммитов (`git commit`) строго на русском языке.
- Это Telegram/Viber-бот на Python, который парсит новости Srbijavoz, публикует краткие уведомления и обновляет JSON-статусы поездов в `data/status/` (а расписание хранится в `data/schedule/bg_voz.json`).
- Никогда не записывай токены (`TG_BOT_TOKEN`, `TG_CHAT_ID`, `GEMINI_API_KEY`, `VIBER_TOKEN`, `VIBER_USER_ID`) в код или JSON-файлы; используй только `os.environ`.
- Для запуска скриптов и проверок используй Python из виртуального окружения `.venv\Scripts\python.exe`.
- После любых правок в JSON-файлах (`data/schedule/*.json`, `data/status/*.json`) обязательно проверяй валидность синтаксиса через Python (`python -m json.tool <file> > nul`).
- Перед выполнением `git push` всегда показывай список изменённых файлов и краткое описание правки.
