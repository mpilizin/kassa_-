"""
Модуль работы с ККТ Штрих-М (Shtrih-M, АТОЛ-совместимый протокол).
Поддерживает два режима:
  1. Прямой протокол через COM-порт (pyserial) — ShtrihSerialDriver
  2. Официальный COM-драйвер DrvFR от Штрих-М — ShtrihCOMDriver

Демо-режим полностью удалён. Программа работает только с реальным аппаратом.
"""
import logging
from datetime import datetime

logger = logging.getLogger("shtrih")

# Типы оплаты
PAYMENT_CASH = 0
PAYMENT_ELECTRONIC = 1
PAYMENT_CREDIT = 2
PAYMENT_PREPAID = 3

# Типы чеков
RECEIPT_SELL = 0
RECEIPT_BUY = 1
RECEIPT_RETURN_SELL = 2
RECEIPT_RETURN_BUY = 3

# Налоги
VAT_NONE = "none"
VAT_0 = "0"
VAT_10 = "10"
VAT_20 = "20"
VAT_110 = "110"
VAT_120 = "120"
VAT_RATE_MAP = {
    # Старые ключи (обратная совместимость)
    VAT_NONE: 0, VAT_0: 0, VAT_10: 1, VAT_20: 2, VAT_110: 3, VAT_120: 4,
    # Новые русские строки
    "НДС не обл.": 0,
    "НДС 0%":      0,
    "НДС 10%":     1,
    "НДС 22%":     2,
    "НДС 10/110":  3,
    "НДС 22/122":  4,
    "НДС 5%":      5,
    "НДС 7%":      6,
    "НДС 5/105":   7,
    "НДС 7/107":   8,
}


# Расшифровка кодов ошибок DrvFR (Штрих-М)
DRVFR_ERRORS = {
    0:  "OK",
    1:  "Смена превысила 24 часа",
    2:  "Неверный пароль",
    3:  "Команда не поддерживается в данном состоянии",
    4:  "Неверное состояние ФР",
    5:  "Переполнение накопителя",
    6:  "Нет чековой ленты",
    7:  "Перегрев печатающей головки",
    8:  "Нет связи с фискальным регистром",
    9:  "Чек уже открыт",
    10: "Чек уже закрыт",
    11: "Нет открытого чека",
    12: "Смена уже открыта",
    13: "Смена уже закрыта",
    14: "Нехватка наличных",
    15: "Нулевой итог чека",
    16: "Буфер переполнен",
    17: "Неверная длина строки",
    18: "Нет данных",
    40: "Ошибка ФН",
    41: "ФН не подключён",
    42: "ФН закончился",
    43: "ФН не активирован",
    44: "Нет связи с ОФД",
    45: "Документ ФН не закрыт",
    50: "CRC ошибка",
    51: "Неверная команда",
    255: "Общая ошибка",
}


# ---------------- COM-драйвер Shtrih-M (Addin.ShtrihFR1C) ----------------

class ShtrihCOMDriver:
    """
    Обёртка над официальным COM-драйвером от Штрих-М.
    COM-объект: ShtrihM.DrvFR / Addin.ShtrihFR1C
    Требует: pip install pywin32, Windows, установленный DrvFR.
    """

    DRIVER_NAMES = [
        "ShtrihM.DrvFR",
        "Addin.ShtrihFR1C",
        "DrvFR",
        "Addin.DrvFR",
    ]

    def __init__(self):
        self._drv = None
        self._name = None
        self._connected = False
        try:
            import win32com.client  # type: ignore
            self._win32com = win32com.client
        except ImportError:
            self._win32com = None

    def _try_create(self):
        if self._win32com is None:
            return False, "pywin32 не установлен: pip install pywin32"
        for name in self.DRIVER_NAMES:
            try:
                self._drv = self._win32com.Dispatch(name)
                self._name = name
                return True, f"Драйвер создан: {name}"
            except Exception:
                continue
        return False, (
            "Не удалось создать COM-объект драйвера Штрих-М. "
            "Установите DrvFR с сайта shtrih-m.ru → Скачать → Драйвер ККТ."
        )

    def _set_prop(self, name, value):
        """Безопасная установка свойства COM-объекта.
        Некоторые версии DrvFR не поддерживают часть свойств — просто пропускаем."""
        try:
            setattr(self._drv, name, value)
            return True
        except Exception as e:
            logger.debug("DrvFR: свойство %s не поддерживается: %s", name, e)
            return False

    def _call(self, *method_names):
        """Вызов метода COM-объекта с fallback на альтернативные имена.
        Raises: RuntimeError с читаемым описанием ошибки."""
        last_err = None
        for name in method_names:
            try:
                method = getattr(self._drv, name)
                method()
                return name  # вернули имя успешно вызванного метода
            except AttributeError:
                last_err = f"Метод {name} не найден в данной версии DrvFR"
                continue
            except Exception as e:
                last_err = str(e)
                continue
        raise RuntimeError(last_err or "Метод не найден")

    def _check(self, fn_name=""):
        """Проверка ResultCode после вызова метода DrvFR."""
        if not self._connected:
            raise RuntimeError("Нет связи с ККТ")
        rc = getattr(self._drv, "ResultCode", 0)
        if rc != 0:
            desc = str(getattr(self._drv, "ResultDescription", "") or "").strip()
            human = DRVFR_ERRORS.get(rc, f"Код ошибки {rc}")
            if not desc:
                desc = human
            elif human and human not in desc:
                desc = f"{human} ({desc})"
            msg = f"{fn_name}: {desc}" if fn_name else desc
            raise RuntimeError(msg)

    def connect(self, port_type="COM", com_port="COM1", baud_rate=115200,
                ip_address="192.168.1.100", ip_port=7777, timeout=3000, **kwargs):
        ok, msg = self._try_create()
        if not ok:
            return False, msg
        try:
            d = self._drv
            self._set_prop("Timeout", int(timeout))
            self._set_prop("BaudRate", int(baud_rate))
            if port_type == "COM":
                self._set_prop("ConnectionType", 0)
                com_num = int(str(com_port).replace("COM", "").replace("com", "").strip() or "1")
                self._set_prop("ComNumber", com_num)
            elif port_type == "USB":
                self._set_prop("ConnectionType", 1)
                self._set_prop("USBPath", com_port)
            else:
                self._set_prop("ConnectionType", 2)
                self._set_prop("IPAddress", ip_address)
                self._set_prop("TCPPort", int(ip_port))
            self._set_prop("Password", 30)
            d.Connect()
            self._connected = True
            return True, f"Подключено через DrvFR ({self._name})"
        except Exception as e:
            self._connected = False
            return False, f"Ошибка подключения DrvFR: {e}"

    def disconnect(self):
        try:
            if self._drv is not None:
                self._drv.Disconnect()
        except Exception:
            pass
        self._connected = False
        return True, "Отключено"

    def is_connected(self):
        return self._connected

    def get_status(self):
        try:
            d = self._drv
            # GetStatus может называться по-разному
            for method in ("GetStatus", "GetShortECRStatus", "GetECRStatus"):
                try:
                    getattr(d, method)()
                    rc = getattr(d, "ResultCode", 0)
                    if rc == 0:
                        break
                except Exception:
                    continue
            try:
                d.GetCashRegisterInfo()
            except Exception:
                pass
            try:
                d.GetDateTime()
            except Exception:
                pass
            return {
                "connected": True,
                "shift_open": bool(getattr(d, "ShiftOpened", False) or
                                   getattr(d, "SessionOpened", False)),
                "shift_no": int(getattr(d, "ShiftNumber", 0) or
                                getattr(d, "SessionNumber", 0)),
                "receipt_no": int(getattr(d, "ReceiptNumber", 0) or
                                  getattr(d, "CheckNumber", 0)),
                "doc_no": int(getattr(d, "DocumentNumber", 0)),
                "model": str(getattr(d, "ModelName", "") or
                             getattr(d, "ECRModelName", "") or "Shtrih-M"),
                "serial": str(getattr(d, "SerialNumber", "") or
                              getattr(d, "ECRSerial", "")),
                "fn": str(getattr(d, "FNSerial", "") or
                          getattr(d, "FiscalStorageNumber", "")),
                "kkt_reg": str(getattr(d, "KKTRegNumber", "") or
                               getattr(d, "RNM", "")),
                "fiscal_mode": bool(getattr(d, "FiscalMode", True)),
                "date_time": (str(getattr(d, "Date", "") or "") + " " +
                              str(getattr(d, "Time", "") or "")).strip(),
                "cash_in_drawer": float(getattr(d, "CashInDrawer", 0.0) or 0.0),
                "paper_near_end": bool(getattr(d, "PaperNearEnd", False) or
                                       getattr(d, "ReceiptRibbonOpticalSensor", False)),
                "error": "",
            }
        except Exception as e:
            return {"connected": self._connected, "error": str(e)}

    def open_shift(self, cashier="Администратор"):
        try:
            d = self._drv
            # CashierName — read-only в большинстве версий DrvFR; пробуем, но не падаем
            self._set_prop("CashierName", cashier)
            self._set_prop("OperatorName", cashier)
            self._set_prop("Operator", cashier)
            # OpenShift — стандартный метод; в некоторых версиях — OpenSession
            called = self._call("OpenShift", "OpenSession")
            self._check(called)
            shift_no = getattr(d, "ShiftNumber", 0) or getattr(d, "SessionNumber", 0)
            return True, f"Смена №{shift_no} открыта"
        except Exception as e:
            return False, str(e)

    def close_shift(self):
        try:
            d = self._drv
            # В разных версиях DrvFR Z-отчёт называется по-разному
            called = self._call(
                "CloseShift",           # новые версии
                "PrintReportWithCleaning",  # классический DrvFR
                "ZReport",              # альтернативное название
                "CloseSession",         # ещё один вариант
            )
            self._check(called)
            receipts = getattr(d, "ReceiptNumber", 0) or getattr(d, "CheckNumber", 0)
            return True, f"Z-отчёт снят. Чеков в смене: {receipts}"
        except Exception as e:
            return False, str(e)

    def begin_receipt(self, receipt_type, cashier="Администратор", tax_system="ОСН"):
        try:
            d = self._drv
            # CashierName — устанавливаем безопасно
            self._set_prop("CashierName", cashier)
            self._set_prop("OperatorName", cashier)
            # Тип чека
            self._set_prop("ReceiptType", int(receipt_type))
            self._set_prop("CheckType", int(receipt_type))
            # Система налогообложения
            self._set_prop("TaxSystem", self._tax_system_code(tax_system))
            self._set_prop("SNOForCheck", self._tax_system_code(tax_system))
            # Открытие чека
            called = self._call("OpenReceipt", "OpenCheck", "OpenFiscalSlip")
            self._check(called)
            names = {0: "ПРИХОД", 1: "РАСХОД", 2: "ВОЗВРАТ ПРИХОДА", 3: "ВОЗВРАТ РАСХОДА"}
            return True, f"Открыт чек: {names.get(int(receipt_type), '?')}"
        except Exception as e:
            return False, str(e)

    def add_receipt_item(self, name, qty, price, vat="none", department=1):
        try:
            self._set_prop("StringForPrinting", str(name)[:128])
            self._set_prop("Quantity", float(qty))
            self._set_prop("Price", float(price))
            self._set_prop("Department", int(department))
            self._set_prop("Tax", VAT_RATE_MAP.get(vat, 0))
            self._set_prop("TaxValue", VAT_RATE_MAP.get(vat, 0))
            called = self._call("Sale", "FiscalRegistration", "Sell")
            self._check(called)
            total = round(float(qty) * float(price), 2)
            return True, f"{name} x{qty} = {total:.2f} руб."
        except Exception as e:
            return False, str(e)

    def cancel_receipt(self):
        try:
            called = self._call("CancelReceipt", "CancelCheck", "AnnulReceipt")
            self._check(called)
            return True, "Чек аннулирован"
        except Exception as e:
            return False, str(e)

    def end_receipt(self, payments=None):
        try:
            d = self._drv
            if payments is None:
                payments = {PAYMENT_CASH: 0}
            cash     = float(payments.get(PAYMENT_CASH, 0))
            elec     = float(payments.get(PAYMENT_ELECTRONIC, 0))
            credit   = float(payments.get(PAYMENT_CREDIT, 0))
            prepaid  = float(payments.get(PAYMENT_PREPAID, 0))
            self._set_prop("Summ1", cash)
            self._set_prop("Summ2", elec)
            self._set_prop("Summ3", credit)
            self._set_prop("Summ4", prepaid)
            # Некоторые версии используют отдельные поля для каждого типа
            self._set_prop("CashPayment",       cash)
            self._set_prop("ElectronicPayment", elec)
            self._set_prop("CreditPayment",     credit)
            self._set_prop("PrepaidPayment",    prepaid)
            called = self._call("CloseReceipt", "CloseCheck", "PrintCheck")
            self._check(called)
            receipt_no = int(getattr(d, "ReceiptNumber", 0) or
                             getattr(d, "CheckNumber", 0))
            doc_no = int(getattr(d, "DocumentNumber", 0))
            return True, {
                "receipt_no": receipt_no,
                "doc_no": doc_no,
                "total": round(cash + elec + credit + prepaid, 2),
                "payments": payments,
                "items": [],
            }
        except Exception as e:
            return False, str(e)

    def storno_receipt(self, original_receipt_no=None, items=None):
        try:
            d = self._drv
            self._set_prop("ReceiptType", RECEIPT_RETURN_SELL)
            self._set_prop("CheckType", RECEIPT_RETURN_SELL)
            if original_receipt_no is not None:
                self._set_prop("ReceiptNumber", int(original_receipt_no))
            called = self._call("OpenReceipt", "OpenCheck", "OpenFiscalSlip")
            self._check(f"{called}(Return)")
            if items:
                for it in items:
                    self._set_prop("StringForPrinting", str(it.get("name", ""))[:128])
                    self._set_prop("Quantity", float(it.get("qty", 1)))
                    self._set_prop("Price", float(it.get("price", 0)))
                    self._set_prop("Tax", VAT_RATE_MAP.get(it.get("vat", "none"), 0))
                    self._set_prop("Department", int(it.get("dept", 1)))
                    c = self._call("Storno", "ReturnSale", "Return")
                    self._check(c)
            return True, "Чек возврата открыт"
        except Exception as e:
            return False, str(e)

    def x_report(self):
        try:
            called = self._call(
                "PrintReportWithoutCleaning",   # классический DrvFR
                "XReport",
                "PrintXReport",
            )
            self._check(called)
            return True, "X-отчёт снят"
        except Exception as e:
            return False, str(e)

    def departments_report(self):
        try:
            called = self._call(
                "PrintDepartmentsReport",
                "PrintDepartmentReport",
                "DepartmentsReport",
            )
            self._check(called)
            return True, "Отчёт по секциям снят"
        except Exception as e:
            return False, str(e)

    def cashiers_report(self):
        try:
            called = self._call(
                "PrintCashiersReport",
                "PrintCashierReport",
                "CashiersReport",
            )
            self._check(called)
            return True, "Отчёт по кассирам снят"
        except Exception as e:
            return False, str(e)

    def cash_in(self, amount):
        try:
            self._set_prop("Summ1", float(amount))
            self._set_prop("CashPayment", float(amount))
            called = self._call("CashIncome", "CashIn", "FillMoneyToRegister")
            self._check(called)
            return True, f"Внесено {float(amount):.2f} руб."
        except Exception as e:
            return False, str(e)

    def cash_out(self, amount):
        try:
            self._set_prop("Summ1", float(amount))
            self._set_prop("CashPayment", float(amount))
            called = self._call("CashOutcome", "CashOut", "EmptyMoneyFromRegister")
            self._check(called)
            return True, f"Изъято {float(amount):.2f} руб."
        except Exception as e:
            return False, str(e)

    def feed_paper(self, lines=3):
        try:
            n = max(1, int(lines))
            # Пробуем специальный метод протяжки; если нет — печатаем пустые строки
            try:
                self._set_prop("StringQuantity", n)
                called = self._call("FeedDocument", "FeedPaper", "LineFeed")
                self._check(called)
            except Exception:
                for _ in range(n):
                    try:
                        self._drv.PrintString(" ")
                    except Exception:
                        pass
            return True, f"Протянуто {n} строк"
        except Exception as e:
            return False, str(e)

    def print_nonfiscal(self, text):
        try:
            # Пробуем нефискальный документ; если не поддерживается — просто печатаем строки
            has_nonfiscal = False
            try:
                called = self._call("BeginNonfiscalDocument",
                                    "OpenNonfiscalDocument", "StartNonfiscal")
                self._check(called)
                has_nonfiscal = True
            except Exception:
                pass
            for line in str(text).splitlines():
                self._set_prop("StringForPrinting", line)
                try:
                    c = self._call("PrintString", "PrintLine", "PrintNonfiscalString")
                    self._check(c)
                except Exception:
                    pass
            if has_nonfiscal:
                try:
                    c = self._call("EndNonfiscalDocument", "CloseNonfiscalDocument")
                    self._check(c)
                except Exception:
                    pass
            return True, "Текст напечатан"
        except Exception as e:
            return False, str(e)

    def open_drawer(self):
        try:
            called = self._call("OpenDrawer", "OpenCashDrawer", "Drawer")
            return True, "Ящик открыт"
        except Exception as e:
            return False, str(e)

    def cut_paper(self):
        try:
            called = self._call("CutPaper", "Cut", "PartialCut")
            return True, "Чек отрезан"
        except Exception as e:
            return False, str(e)

    def get_fiscal_info(self):
        try:
            d = self._drv
            for m in ("GetSerialNumber", "GetECRSerialNumber"):
                try:
                    getattr(d, m)()
                    break
                except Exception:
                    pass
            for m in ("GetKKTRegNumber", "GetRNM"):
                try:
                    getattr(d, m)()
                    break
                except Exception:
                    pass
            for m in ("GetModelName", "GetECRModelName"):
                try:
                    getattr(d, m)()
                    break
                except Exception:
                    pass
            return {
                "Модель ККТ":        str(getattr(d, "ModelName", "") or
                                         getattr(d, "ECRModelName", "") or "Shtrih-M"),
                "Серийный номер":    str(getattr(d, "SerialNumber", "") or
                                         getattr(d, "ECRSerial", "")),
                "Номер ФН":          str(getattr(d, "FNSerial", "") or
                                         getattr(d, "FiscalStorageNumber", "")),
                "Рег. номер ККТ":    str(getattr(d, "KKTRegNumber", "") or
                                         getattr(d, "RNM", "")),
                "Фискальный режим":  "Да" if bool(getattr(d, "FiscalMode", True)) else "Нет",
                "ФН действителен":   "Да" if bool(getattr(d, "FNIsValid", True)) else "Нет",
                "Срок действия ФН":  str(getattr(d, "FNExpirationDate", "—") or "—"),
                "ОФД":               str(getattr(d, "OFDName", "—") or "—"),
            }
        except Exception as e:
            return {"Ошибка": str(e)}

    def get_last_error(self):
        rc = getattr(self._drv, "ResultCode", 0)
        desc = str(getattr(self._drv, "ResultDescription", "") or "").strip()
        if rc:
            human = DRVFR_ERRORS.get(rc, f"Код {rc}")
            return f"[{rc}] {human}" + (f": {desc}" if desc else "")
        return desc or "Нет ошибок"

    def reset_error(self):
        try:
            called = self._call("ClearError", "ResetError", "ClearLastError")
            return True, "Ошибка сброшена"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def _tax_system_code(tax_system: str) -> int:
        return {"ОСН": 0, "УСН Доходы": 1, "УСН Доходы-Расходы": 2,
                "ЕНВД": 3, "ЕСХН": 4, "ПСН": 5, "АУСН": 6}.get(tax_system, 0)


# ---------------- Фасад: авто-выбор драйвера ----------------

class KKMFacade:
    """
    Единая точка работы с ККТ.
    Приоритет подключения:
      1. Прямой протокол по COM (pyserial) — если port_type == "COM"
      2. Официальный COM-драйвер DrvFR (Windows, pywin32)
    """

    def __init__(self, settings):
        self.settings = settings
        self._impl = None
        self._mode = None

    def connect(self):
        port = self.settings.get("connection", "port_type", "COM")
        com_port = self.settings.get("connection", "com_port", "COM1")
        baud = self.settings.get("connection", "baud_rate", 115200)
        timeout = self.settings.get("connection", "timeout", 3000)
        ip_addr = self.settings.get("connection", "ip_address", "192.168.1.100")
        ip_port = self.settings.get("connection", "ip_port", 7777)
        usb_path = self.settings.get("connection", "usb_path", "")

        errors = []

        logger.info(
            "Подключение к ККТ: port_type=%s, com_port=%s, baud=%s, timeout=%s мс",
            port, com_port, baud, timeout
        )

        # 1) Прямой протокол по COM
        if port == "COM":
            logger.info("Попытка прямого протокола (pyserial) на %s @ %s...", com_port, baud)
            try:
                from serial_driver import ShtrihSerialDriver
                impl = ShtrihSerialDriver()
                ok, msg = impl.connect(
                    port_type="COM", com_port=com_port,
                    baud_rate=baud, timeout=timeout
                )
                if ok:
                    self._impl = impl
                    self._mode = "serial"
                    logger.info("Подключено через прямой протокол: %s", msg)
                    return True, f"[COM-прямой] {msg}"
                errors.append(f"COM-протокол: {msg}")
                logger.warning("Прямой протокол не удался: %s", msg)
            except ImportError as e:
                errors.append(f"COM-протокол: pyserial не установлен ({e})")
                logger.warning("pyserial не установлен: %s", e)
            except Exception as e:
                errors.append(f"COM-протокол: {e}")
                logger.exception("Ошибка прямого протокола")

        # 2) Официальный COM-драйвер DrvFR
        logger.info("Попытка официального драйвера DrvFR...")
        try:
            impl = ShtrihCOMDriver()
            ok, msg = impl.connect(
                port_type=port, com_port=com_port, baud_rate=baud,
                ip_address=ip_addr, ip_port=ip_port,
                timeout=timeout, usb_path=usb_path,
            )
            if ok:
                self._impl = impl
                self._mode = "com"
                logger.info("Подключено через DrvFR: %s", msg)
                return True, f"[DrvFR] {msg}"
            errors.append(f"DrvFR: {msg}")
            logger.warning("DrvFR не удался: %s", msg)
        except Exception as e:
            errors.append(f"DrvFR: {e}")
            logger.exception("Ошибка DrvFR")

        error_text = "\n".join(f"  • {e}" for e in errors)
        logger.error("Не удалось подключиться к ККТ:\n%s", error_text)
        return False, (
            f"Не удалось подключиться к ККТ.\n\n{error_text}\n\n"
            "Проверьте: COM-порт, скорость (115200), кабель, питание ККТ."
        )

    def disconnect(self):
        if self._impl:
            result = self._impl.disconnect()
            self._impl = None
            self._mode = None
            return result
        return True, "Не подключено"

    def is_connected(self):
        return self._impl is not None and self._impl.is_connected()

    def mode(self):
        return self._mode

    def __getattr__(self, item):
        if item in ("settings", "_impl", "_mode", "connect", "disconnect",
                    "is_connected", "mode"):
            raise AttributeError(item)
        impl = object.__getattribute__(self, "_impl")
        if impl is None:
            raise RuntimeError(
                "ККТ не подключена.\n"
                "Перейдите на вкладку «Подключение» и нажмите «Подключиться»."
            )
        return getattr(impl, item)
