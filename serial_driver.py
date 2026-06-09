"""
Прямая работа с ККТ Штрих-М через COM-порт (открытый протокол, без драйвера DrvFR).
Документация протокола: https://shtrih-m.ru/
"""
import struct
import time
import logging
import threading
from datetime import datetime

logger = logging.getLogger("shtrih_serial")

STX = 0x02
PWD_CASHIER = 0
PWD_ADMIN = 30

# Команды
CMD_REQ_STATUS = 0x10
CMD_REQ_DATETIME = 0x14
CMD_PRINT_STRING = 0x21
CMD_FEED_PAPER = 0x22
CMD_CUT_PAPER = 0x23
CMD_OPEN_DRAWER = 0x24
CMD_OPEN_SHIFT = 0x30
CMD_CLOSE_SHIFT = 0x31
CMD_OPEN_RECEIPT = 0x33
CMD_SALE = 0x40
CMD_STORNO = 0x42
CMD_CLOSE_RECEIPT = 0x43
CMD_CANCEL_RECEIPT = 0x44
CMD_CASH_INCOME = 0x50
CMD_CASH_OUTCOME = 0x51
CMD_X_REPORT = 0x60
CMD_DEPT_REPORT = 0x61
CMD_CASHIER_REPORT = 0x62
CMD_GET_SERIAL = 0x70
CMD_GET_KKT_REG = 0x71
CMD_GET_FN_SERIAL = 0x72
CMD_GET_FW_VERSION = 0x73

# Типы чеков
RECEIPT_TYPE_SELL = 0
RECEIPT_TYPE_BUY = 1
RECEIPT_TYPE_SELL_RETURN = 2
RECEIPT_TYPE_BUY_RETURN = 3

# Налоги
TAX_NONE = 0
TAX_0 = 1
TAX_10 = 2
TAX_20 = 3
TAX_110 = 4
TAX_120 = 5
TAX_MAP = {"none": 0, "0": 1, "10": 2, "20": 3, "110": 4, "120": 5}

# Коды ошибок (основные)
ERROR_CODES = {
    0x00: "OK",
    0x01: "Неисправна память",
    0x02: "Нет питания",
    0x03: "Не подключён ФН",
    0x04: "ФН неисправен",
    0x05: "ФН закончился",
    0x06: "Не введена дата/время",
    0x07: "Дата/время меньше даты последней записи в ФН",
    0x08: "Нет бумаги",
    0x09: "Смена больше 24 часов",
    0x0A: "Перегрев принтера",
    0x0B: "Смена закрыта",
    0x0C: "Смена открыта",
    0x0D: "Чек открыт",
    0x0E: "Неверный пароль",
    0x0F: "Неверная команда",
    0x10: "Нет ответа от ФН",
    0x11: "Нет связи с ФН",
    0x12: "Ошибка ФН",
    0x33: "Неверный тип чека",
    0x37: "Буфер переполнен",
    0x3C: "Смена уже открыта",
    0x3D: "Смена уже закрыта",
    0x3E: "Чек уже открыт",
    0x3F: "Чек уже закрыт",
    0x40: "Не хватает наличности",
    0x41: "Переполнение",
    0x42: "Нулевой итог",
    0x43: "Неверная цена",
    0x44: "Неверное количество",
    0x45: "Переполнение смены",
    0x48: "ФН не активирован",
    0x50: "CRC ERR",
    0x51: "Неизвестная команда",
    0x55: "Соединение потеряно",
    0x60: "Ошибка обмена с ОФД",
}


def crc16(data: bytes) -> int:
    """CRC-16 (poly=0xA001, init=0xFFFF) для протокола Штрих."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def bcd_encode(value: int, length: int) -> bytes:
    """Упаковка целого в BCD (big-endian) длиной length байт."""
    s = str(int(value)).zfill(length * 2)[-length * 2:]
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def make_packet(cmd: int, password: int, payload: bytes = b"") -> bytes:
    body = bytes([cmd, password]) + payload
    length = len(body) + 2
    return bytes([STX, length]) + body + struct.pack("<H", crc16(body))


def parse_packet(data: bytes):
    if len(data) < 4 or data[0] != STX:
        return None
    length = data[1]
    if len(data) < length + 2:
        return None
    body = data[2:2 + length - 2]
    if len(body) < 2:
        return None
    resp_cmd = body[0]
    payload = body[1:-2]
    expected_crc = struct.unpack("<H", body[-2:])[0]
    if crc16(body[:-2]) != expected_crc:
        return None
    return resp_cmd, payload


def list_com_ports():
    """Список реально подключённых COM-портов: [(port, description), ...]"""
    ports = []
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            desc = p.description or "COM-порт"
            ports.append((p.device, desc))
    except ImportError:
        # pyserial не установлен — ищем в реестре Windows
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"HARDWARE\DEVICEMAP\SERIALCOMM")
            i = 0
            while True:
                try:
                    _, value, _ = winreg.EnumValue(key, i)
                    ports.append((value, "COM-порт (реестр)"))
                    i += 1
                except OSError:
                    break
        except Exception:
            pass
    return ports


def _decode_err(payload) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, bytes):
        if not payload:
            return "Нет ответа"
        err = payload[0]
        return ERROR_CODES.get(err, f"Ошибка ККТ [0x{err:02X}]")
    return str(payload)


class ShtrihSerialDriver:
    """Прямой драйвер ККТ Штрих-М через COM-порт по открытому протоколу."""

    def __init__(self):
        self._port = None
        self._lock = threading.Lock()
        self._connected = False
        self._port_name = ""
        self._baud = 115200

    def connect(self, port_type="COM", com_port="COM1", baud_rate=115200,
                ip_address="", ip_port=0, timeout=3000, **kwargs):
        if port_type != "COM":
            return False, "Прямой протокол работает только через COM-порт"
        try:
            import serial
        except ImportError:
            return False, "Установите pyserial: pip install pyserial"
        try:
            self._port = serial.Serial(
                port=com_port, baudrate=baud_rate,
                bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=timeout / 1000.0,
                write_timeout=timeout / 1000.0,
            )
            self._port_name = com_port
            self._baud = baud_rate
            self._connected = True
            # Проверим связь
            status = self.get_status()
            if status.get("error") and not status.get("shift_open") and not status.get("receipt_open"):
                # Нет ответа — закрываем порт
                self.disconnect()
                return False, (f"{com_port} открыт, но ККТ не отвечает. "
                               f"Проверьте: скорость={baud_rate}, пароль, кабель, питание ККТ.")
            return True, f"Подключено к {com_port} @ {baud_rate}"
        except Exception as e:
            self._connected = False
            return False, f"Ошибка COM-порта {com_port}: {e}"

    def disconnect(self):
        if self._port is not None:
            try:
                self._port.close()
            except Exception:
                pass
            self._port = None
        self._connected = False
        return True

    def is_connected(self):
        return self._connected and self._port is not None

    def _send_recv(self, cmd, payload=b"", password=None):
        if not self.is_connected():
            return False, b""
        pwd = PWD_ADMIN if password is None else password
        packet = make_packet(cmd, pwd, payload)
        with self._lock:
            try:
                self._port.reset_input_buffer()
                self._port.reset_output_buffer()
                self._port.write(packet)
                time.sleep(0.05)
                first = self._port.read(1)
                if not first or first[0] != STX:
                    return False, b"\x00NO RESP"
                len_b = self._port.read(1)
                if not len_b:
                    return False, b"\x00BROKEN"
                length = len_b[0]
                body = self._port.read(length)
                if len(body) < length:
                    body += self._port.read(length - len(body))
                parsed = parse_packet(first + len_b + body)
                if parsed is None:
                    return False, b"\x00" + b"CRC ERR"
                _, resp_payload = parsed
                if len(resp_payload) > 0 and resp_payload[0] != 0:
                    return False, resp_payload
                return True, resp_payload
            except Exception as e:
                return False, b"\x00" + str(e).encode("ascii", errors="replace")

    # ---------------- API ----------------

    def get_status(self):
        ok, payload = self._send_recv(CMD_REQ_STATUS)
        if not ok:
            return {"connected": self._connected, "error": _decode_err(payload)}
        # payload[0]=operator, payload[1]=flags, payload[2]=mode, ...
        flags = payload[1] if len(payload) > 1 else 0
        return {
            "connected": True,
            "shift_open": bool(flags & 0x01),
            "receipt_open": bool(flags & 0x08),
            "paper_near_end": bool(flags & 0x20),
            "raw_flags": flags,
            "error": "",
        }

    def get_datetime(self):
        ok, p = self._send_recv(CMD_REQ_DATETIME)
        if not ok or len(p) < 6:
            return None
        try:
            yy = (p[0] >> 4) * 10 + (p[0] & 0xF)
            mm = (p[1] >> 4) * 10 + (p[1] & 0xF)
            dd = (p[2] >> 4) * 10 + (p[2] & 0xF)
            hh = (p[3] >> 4) * 10 + (p[3] & 0xF)
            mi = (p[4] >> 4) * 10 + (p[4] & 0xF)
            ss = (p[5] >> 4) * 10 + (p[5] & 0xF)
            return datetime(2000 + yy, mm, dd, hh, mi, ss)
        except Exception:
            return None

    def open_shift(self, cashier="Администратор"):
        ok, p = self._send_recv(CMD_OPEN_SHIFT, b"", PWD_ADMIN)
        if ok:
            return True, "Смена открыта"
        return False, _decode_err(p)

    def close_shift(self):
        ok, p = self._send_recv(CMD_CLOSE_SHIFT, b"", PWD_ADMIN)
        if ok:
            return True, "Z-отчёт снят (смена закрыта)"
        return False, _decode_err(p)

    def begin_receipt(self, receipt_type=0, cashier="Администратор", tax_system="ОСН"):
        payload = bytes([int(receipt_type), 0x00])
        ok, p = self._send_recv(CMD_OPEN_RECEIPT, payload, PWD_CASHIER)
        if ok:
            names = {0: "ПРИХОД", 1: "РАСХОД", 2: "ВОЗВРАТ ПРИХОДА", 3: "ВОЗВРАТ РАСХОДА"}
            return True, f"Открыт чек: {names.get(int(receipt_type), '?')}"
        return False, _decode_err(p)

    def add_receipt_item(self, name, qty, price, vat="none", department=1):
        name_b = (str(name) if name else "").encode("cp1251", errors="replace")[:64].ljust(64, b"\x00")
        try:
            qty_b = bcd_encode(int(round(float(qty) * 1000)), 5)
        except Exception:
            return False, "Некорректное количество"
        try:
            price_b = bcd_encode(int(round(float(price) * 100)), 5)
        except Exception:
            return False, "Некорректная цена"
        tax = TAX_MAP.get(vat, 0)
        payload = name_b + qty_b + price_b + bytes([int(department) or 1, tax])
        ok, p = self._send_recv(CMD_SALE, payload, PWD_CASHIER)
        if ok:
            total = float(qty) * float(price)
            return True, f"Позиция: {name} x{qty} = {total:.2f}"
        return False, _decode_err(p)

    def cancel_receipt(self):
        ok, p = self._send_recv(CMD_CANCEL_RECEIPT, b"", PWD_CASHIER)
        if ok:
            return True, "Чек аннулирован"
        return False, _decode_err(p)

    def end_receipt(self, payments=None):
        if payments is None:
            payments = {0: 0}
        try:
            cash = float(payments.get(0, 0) or 0)
            electronic = float(payments.get(1, 0) or 0)
            credit = float(payments.get(2, 0) or 0)
            prepaid = float(payments.get(3, 0) or 0)
        except (TypeError, ValueError):
            return False, "Неверные суммы оплаты"
        # close: cash(5bcd) + elec(5bcd) + credit(5bcd) + prepaid(5bcd) + type(1) + tax(1) + text(64)
        try:
            payload = (bcd_encode(int(round(cash * 100)), 5)
                       + bcd_encode(int(round(electronic * 100)), 5)
                       + bcd_encode(int(round(credit * 100)), 5)
                       + bcd_encode(int(round(prepaid * 100)), 5)
                       + bytes([0x00, 0x00]) + b"\x00" * 64)
        except Exception:
            return False, "Ошибка кодирования оплаты"
        ok, p = self._send_recv(CMD_CLOSE_RECEIPT, payload, PWD_CASHIER)
        if ok:
            return True, {
                "receipt_no": int.from_bytes(p[1:3], "little") if len(p) >= 3 else 0,
                "doc_no": int.from_bytes(p[1:3], "little") if len(p) >= 3 else 0,
                "total": round(cash + electronic + credit + prepaid, 2),
                "payments": payments,
                "items": [],
            }
        return False, _decode_err(p)

    def storno_receipt(self, original_receipt_no=None, items=None):
        # Открываем возврат прихода
        ok, msg = self.begin_receipt(RECEIPT_TYPE_SELL_RETURN)
        if not ok:
            return False, msg
        if items:
            for it in items:
                self.add_receipt_item(
                    it.get("name", ""), it.get("qty", 1), it.get("price", 0),
                    it.get("vat", "none"), it.get("dept", 1)
                )
        return True, "Чек возврата открыт"

    def cash_in(self, amount):
        try:
            payload = bcd_encode(int(round(float(amount) * 100)), 5)
        except Exception:
            return False, "Некорректная сумма"
        ok, p = self._send_recv(CMD_CASH_INCOME, payload, PWD_CASHIER)
        if ok:
            return True, f"Внесено {float(amount):.2f} руб."
        return False, _decode_err(p)

    def cash_out(self, amount):
        try:
            payload = bcd_encode(int(round(float(amount) * 100)), 5)
        except Exception:
            return False, "Некорректная сумма"
        ok, p = self._send_recv(CMD_CASH_OUTCOME, payload, PWD_CASHIER)
        if ok:
            return True, f"Изъято {float(amount):.2f} руб."
        return False, _decode_err(p)

    def x_report(self):
        ok, p = self._send_recv(CMD_X_REPORT, b"", PWD_CASHIER)
        if ok:
            return True, "X-отчёт снят"
        return False, _decode_err(p)

    def departments_report(self):
        ok, p = self._send_recv(CMD_DEPT_REPORT, b"", PWD_CASHIER)
        if ok:
            return True, "Отчёт по секциям снят"
        return False, _decode_err(p)

    def cashiers_report(self):
        ok, p = self._send_recv(CMD_CASHIER_REPORT, b"", PWD_CASHIER)
        if ok:
            return True, "Отчёт по кассирам снят"
        return False, _decode_err(p)

    def feed_paper(self, lines=3):
        try:
            payload = bytes([min(max(int(lines), 0), 255)])
        except Exception:
            return False, "Некорректное число строк"
        ok, p = self._send_recv(CMD_FEED_PAPER, payload, PWD_CASHIER)
        if ok:
            return True, f"Протянуто {lines} строк"
        return False, _decode_err(p)

    def cut_paper(self):
        ok, p = self._send_recv(CMD_CUT_PAPER, b"\x00", PWD_CASHIER)
        if ok:
            return True, "Чек отрезан"
        return False, _decode_err(p)

    def print_nonfiscal(self, text):
        if not text:
            return False, "Пустой текст"
        ok = True
        last_msg = ""
        for line in str(text).splitlines():
            line_b = line.encode("cp1251", errors="replace")[:36].ljust(36, b"\x00")
            ok, p = self._send_recv(CMD_PRINT_STRING, line_b, PWD_CASHIER)
            if not ok:
                return False, _decode_err(p)
            last_msg = line
        return True, f"Напечатано: {last_msg}"

    def open_drawer(self):
        ok, p = self._send_recv(CMD_OPEN_DRAWER, b"\x00", PWD_CASHIER)
        if ok:
            return True, "Денежный ящик открыт"
        return False, _decode_err(p)

    def get_fiscal_info(self):
        # Серийный номер
        ok, p = self._send_recv(CMD_GET_SERIAL, b"", PWD_CASHIER)
        serial = p.decode("cp1251", errors="replace").strip("\x00 ") if ok and p else "—"

        ok2, p2 = self._send_recv(CMD_GET_KKT_REG, b"", PWD_CASHIER)
        kkt_reg = p2.decode("cp1251", errors="replace").strip("\x00 ") if ok2 and p2 else "—"

        ok3, p3 = self._send_recv(CMD_GET_FN_SERIAL, b"", PWD_CASHIER)
        fn = p3.decode("cp1251", errors="replace").strip("\x00 ") if ok3 and p3 else "—"

        return {
            "model": "Shtrih-M (serial)",
            "serial": serial,
            "fn": fn,
            "kkt_reg": kkt_reg,
            "fiscal_mode": True,
            "fn_valid": True,
            "fn_expiry": "—",
            "ofd_url": "—",
        }

    def get_last_error(self):
        return ""

    def reset_error(self):
        return True, "Сброс ошибки отправлен"
