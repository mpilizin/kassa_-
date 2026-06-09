"""
Модуль управления настройками программы.
Хранит параметры подключения и печати в JSON-файле.
"""
import json
import os
from pathlib import Path


class SettingsManager:
    """Класс для загрузки/сохранения настроек программы."""

    DEFAULT_SETTINGS = {
        "connection": {
            "port_type": "COM",
            "com_port": "COM1",
            "baud_rate": 115200,
            "ip_address": "192.168.1.100",
            "ip_port": 7777,
            "usb_path": "",
            "timeout": 3000,
        },
        "print": {
            "font": "Normal",
            "receipt_width": 36,
            "bold_header": True,
            "auto_cut": True,
            "logo_text": "",
        },
        "fiscal": {
            "fn_type": "ФН-1.1",
            "tax_system": "ОСН",
            "cashier_name": "Администратор",
            "cashier_inn": "",
        },
        "ui": {
            "theme": "light",
            "auto_log": True,
            "log_path": "logs",
        },
    }

    def __init__(self, settings_path="settings.json"):
        self.settings_path = Path(settings_path)
        self.settings = self.load()

    def load(self):
        if self.settings_path.exists():
            try:
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                return self._merge(self.DEFAULT_SETTINGS, loaded)
            except Exception as e:
                print(f"[Settings] Ошибка чтения настроек: {e}. Используются значения по умолчанию.")
                return json.loads(json.dumps(self.DEFAULT_SETTINGS))
        else:
            self.save(self.DEFAULT_SETTINGS)
            return json.loads(json.dumps(self.DEFAULT_SETTINGS))

    def save(self, settings=None):
        if settings is not None:
            self.settings = settings
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=4)
            return True
        except Exception as e:
            print(f"[Settings] Ошибка сохранения настроек: {e}")
            return False

    def get(self, section, key=None, default=None):
        try:
            if key is None:
                return self.settings.get(section, default)
            return self.settings[section][key]
        except KeyError:
            return default

    def set(self, section, key, value):
        if section not in self.settings:
            self.settings[section] = {}
        self.settings[section][key] = value
        self.save()

    def update_section(self, section, values: dict):
        if section not in self.settings:
            self.settings[section] = {}
        self.settings[section].update(values)
        self.save()

    def _merge(self, default, loaded):
        result = json.loads(json.dumps(default))
        for k, v in loaded.items():
            if isinstance(v, dict) and k in result and isinstance(result[k], dict):
                result[k] = self._merge(result[k], v)
            else:
                result[k] = v
        return result
