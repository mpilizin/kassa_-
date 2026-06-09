"""
КассаПРО — Кассовое приложение Штрих-М
Сенсорный интерфейс для работы кассиров.
"""
import logging
import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Optional, Union

# ── Настройка логирования ────────────────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/kkm.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("main")

from database import Database
from settings_manager import SettingsManager
from shtrih_driver import KKMFacade, PAYMENT_CASH, PAYMENT_ELECTRONIC

# ── Константы дизайна ─────────────────────────────────────────────────────────
C = {
    "bg":        "#F0F2F5",
    "card":      "#FFFFFF",
    "primary":   "#1565C0",
    "primary2":  "#1E88E5",
    "accent":    "#E65100",
    "success":   "#2E7D32",
    "error":     "#C62828",
    "warn":      "#F57F17",
    "text":      "#1A1A2E",
    "subtext":   "#546E7A",
    "border":    "#CFD8DC",
    "row_odd":   "#F5F7FA",
    "header_bg": "#1565C0",
}
FONT = "Segoe UI"
VAT_OPTIONS = ["none", "0", "10", "20", "110", "120"]
VAT_LABELS  = {"none": "Без НДС", "0": "0%", "10": "10%",
               "20": "20%", "110": "10/110%", "120": "20/120%"}


# ═══════════════════════════════════════════════════════════════════════════════
# Вспомогательные функции и виджеты
# ═══════════════════════════════════════════════════════════════════════════════

def _darken(hex_color: str, factor: float = 0.82) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i+2], 16) for i in (0, 2, 4))
    return "#{:02x}{:02x}{:02x}".format(
        int(r * factor), int(g * factor), int(b * factor))


def _btn(parent: tk.Misc, text: str, command: Optional[Callable[[], None]] = None, 
         bg: Optional[str] = None, fg: str = "#FFFFFF",
         font_size: int = 13, padx: int = 16, pady: int = 10, 
         width: Optional[int] = None, **kw: Any) -> tk.Button:
    bg = bg or C["primary"]
    kw.setdefault("relief", tk.FLAT)
    kw.setdefault("bd", 0)
    kw.setdefault("cursor", "hand2")
    b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                  font=(FONT, font_size, "bold"), padx=padx, pady=pady,
                  activebackground=_darken(bg), activeforeground=fg, **kw)
    if width:
        b.config(width=width)
    return b


def _sep(parent: tk.Misc, orient: str = "horizontal") -> ttk.Separator:
    return ttk.Separator(parent, orient=orient)


class NumpadDialog(tk.Toplevel):
    """Цифровой numpad для ввода количества / суммы."""

    def __init__(self, parent: tk.Misc, title: str = "Введите значение",
                 initial: Union[str, int, float] = "1", allow_float: bool = True):
        super().__init__(parent)
        self.title(title)
        self.result = None
        self.allow_float = allow_float
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=C["bg"])
        self._var = tk.StringVar(value=str(initial))
        self._build(title)
        self.geometry("+%d+%d" % (
            parent.winfo_rootx() + parent.winfo_width()  // 2 - 160,
            parent.winfo_rooty() + parent.winfo_height() // 2 - 220))
        self.wait_window()

    def _build(self, title):
        tk.Label(self, text=title, font=(FONT, 13, "bold"),
                 bg=C["bg"], fg=C["text"]).pack(pady=(14, 6), padx=14)
        disp = tk.Entry(self, textvariable=self._var,
                        font=(FONT, 22, "bold"), justify="right",
                        relief=tk.FLAT, bd=2,
                        highlightbackground=C["border"],
                        highlightthickness=2, width=10)
        disp.pack(padx=20, pady=(0, 10))
        grid = tk.Frame(self, bg=C["bg"])
        grid.pack(padx=20, pady=(0, 8))
        keys = [["7","8","9"],["4","5","6"],["1","2","3"],[".","0","⌫"]]
        for r, row in enumerate(keys):
            for c, k in enumerate(row):
                if k == "." and not self.allow_float:
                    continue
                _btn(grid, k, lambda x=k: self._press(x),
                     bg=C["card"], fg=C["text"], font_size=16,
                     padx=20, pady=14, width=3).grid(
                    row=r, column=c, padx=3, pady=3)
        bot = tk.Frame(self, bg=C["bg"])
        bot.pack(pady=(0, 14))
        _btn(bot, "Отмена", self._cancel,
             bg=C["error"], font_size=12).pack(side=tk.LEFT, padx=5)
        _btn(bot, "  ОК  ", self._ok,
             bg=C["success"], font_size=13).pack(side=tk.LEFT, padx=5)

    def _press(self, k):
        cur = self._var.get()
        if k == "⌫":
            self._var.set(cur[:-1] or "0")
        elif k == "." and "." in cur:
            pass
        else:
            self._var.set((k if cur == "0" else cur + k))

    def _ok(self):
        try:
            v = float(self._var.get())
            if v <= 0:
                raise ValueError
            self.result = v
            self.destroy()
        except Exception:
            messagebox.showerror("Ошибка", "Введите число больше 0", parent=self)

    def _cancel(self):
        self.result = None
        self.destroy()


class PinDialog(tk.Toplevel):
    """Ввод PIN-кода кассира."""

    def __init__(self, parent, cashier_name):
        super().__init__(parent)
        self.title(f"PIN: {cashier_name}")
        self.result = None
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=C["bg"])
        self._var = tk.StringVar()
        self._build(cashier_name)
        self.geometry("+%d+%d" % (
            parent.winfo_rootx() + parent.winfo_width()  // 2 - 150,
            parent.winfo_rooty() + parent.winfo_height() // 2 - 200))
        self.wait_window()

    def _build(self, name):
        tk.Label(self, text=f"Введите PIN\n{name}",
                 font=(FONT, 14, "bold"), bg=C["bg"],
                 fg=C["text"]).pack(pady=14)
        self._disp = tk.Label(self, text="",
                              font=(FONT, 28, "bold"), bg=C["card"],
                              width=8, relief=tk.FLAT,
                              highlightbackground=C["border"],
                              highlightthickness=2)
        self._disp.pack(padx=20, pady=(0, 10))
        grid = tk.Frame(self, bg=C["bg"])
        grid.pack(padx=20)
        keys = [["1","2","3"],["4","5","6"],["7","8","9"],["⌫","0","OK"]]
        for r, row in enumerate(keys):
            for c, k in enumerate(row):
                bg = (C["success"] if k == "OK" else
                      C["error"]   if k == "⌫"  else C["card"])
                fg = "#FFF" if k in ("OK","⌫") else C["text"]
                _btn(grid, k, lambda x=k: self._press(x),
                     bg=bg, fg=fg, font_size=16, padx=18, pady=12, width=3
                     ).grid(row=r, column=c, padx=4, pady=4)
        _btn(self, "Отмена", self._cancel,
             bg=C["subtext"], font_size=12).pack(pady=10)

    def _press(self, k):
        cur = self._var.get()
        if k == "⌫":
            self._var.set(cur[:-1])
        elif k == "OK":
            self.result = cur
            self.destroy()
        elif len(cur) < 6:
            self._var.set(cur + k)
        self._disp.config(text="●" * len(self._var.get()))

    def _cancel(self):
        self.result = None
        self.destroy()


def _make_tree(parent, cols, widths, height=12):
    frame = tk.Frame(parent, bg=C["bg"])
    sb = ttk.Scrollbar(frame, orient=tk.VERTICAL)
    tree = ttk.Treeview(frame, columns=cols, show="headings",
                        yscrollcommand=sb.set, height=height)
    sb.configure(command=tree.yview)
    sb.pack(side=tk.RIGHT, fill=tk.Y)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    for col, w in zip(cols, widths):
        tree.heading(col, text=col)
        tree.column(col, width=w, anchor="center", minwidth=40)
    return frame, tree


# ═══════════════════════════════════════════════════════════════════════════════
# Экран выбора кассира
# ═══════════════════════════════════════════════════════════════════════════════

class LoginFrame(tk.Frame):

    def __init__(self, master, app):
        super().__init__(master, bg=C["bg"])
        self.app = app
        self._build()

    def _build(self):
        hdr = tk.Frame(self, bg=C["primary"], pady=24)
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="КассаПРО",
                 font=(FONT, 30, "bold"),
                 bg=C["primary"], fg="#FFF").pack()
        tk.Label(hdr, text="Выберите кассира для входа",
                 font=(FONT, 14),
                 bg=C["primary"], fg="#90CAF9").pack(pady=(4, 0))

        self._status_lbl = tk.Label(
            self, text="⏳ Подключение к ККТ...",
            font=(FONT, 12), bg=C["bg"], fg=C["warn"])
        self._status_lbl.pack(pady=10)

        self._grid = tk.Frame(self, bg=C["bg"])
        self._grid.pack(fill=tk.BOTH, expand=True, padx=40, pady=10)

        bot = tk.Frame(self, bg=C["bg"], pady=10)
        bot.pack(fill=tk.X)
        _btn(bot, "⚙  Настройки", self.app.open_settings,
             bg=C["subtext"], font_size=12).pack()

        self.refresh()

    def set_kkt_status(self, ok, text):
        icon = "✅" if ok else "❌"
        self._status_lbl.config(
            text=f"{icon} {text}",
            fg=C["success"] if ok else C["error"])

    def refresh(self):
        for w in self._grid.winfo_children():
            w.destroy()
        cashiers = self.app.db.get_cashiers()
        cols = 4
        for i, c in enumerate(cashiers):
            r, col = divmod(i, cols)
            self._make_card(c, r, col)
        for c in range(min(cols, len(cashiers))):
            self._grid.columnconfigure(c, weight=1)

    def _make_card(self, cashier, row, col):
        card = tk.Frame(self._grid, bg=C["card"],
                        highlightbackground=C["border"],
                        highlightthickness=1, cursor="hand2")
        card.grid(row=row, column=col, padx=10, pady=10, sticky="nsew")
        icon = "🔑" if cashier.get("role") == "admin" else "👤"
        tk.Label(card, text=icon, font=(FONT, 34),
                 bg=C["card"]).pack(pady=(18, 4))
        tk.Label(card, text=cashier["name"],
                 font=(FONT, 14, "bold"),
                 bg=C["card"], fg=C["text"],
                 wraplength=150).pack(pady=(0, 18))
        for w in [card] + card.winfo_children():
            w.bind("<Button-1>", lambda e, cx=cashier: self._select(cx))

    def _select(self, cashier):
        pin = cashier.get("pin", "")
        if pin:
            dlg = PinDialog(self, cashier["name"])
            if dlg.result != pin:
                messagebox.showerror("Ошибка", "Неверный PIN-код")
                return
        self.app.on_cashier_selected(cashier)


# ═══════════════════════════════════════════════════════════════════════════════
# Панель товаров (левая)
# ═══════════════════════════════════════════════════════════════════════════════

class GoodsPanel(tk.Frame):

    def __init__(self, master, app, on_add_item):
        super().__init__(master, bg=C["bg"])
        self.app = app
        self.on_add_item = on_add_item
        self._all_goods = []
        self._build()
        self.load()

    def _build(self):
        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill=tk.X, padx=8, pady=(8, 4))

        self._sv = tk.StringVar()
        self._sv.trace_add("write", lambda *_: self._filter())
        e = tk.Entry(top, textvariable=self._sv,
                     font=(FONT, 13), relief=tk.FLAT, bd=0,
                     highlightbackground=C["border"],
                     highlightthickness=2)
        e.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=8, padx=(0, 5))
        e.bind("<Return>", lambda _: self._barcode_lookup())
        tk.Label(top, text="🔍", font=(FONT, 16),
                 bg=C["bg"]).pack(side=tk.LEFT, padx=(0, 5))
        _btn(top, "+ Вручную", self._manual,
             bg=C["accent"], font_size=11,
             padx=10, pady=7).pack(side=tk.LEFT)

        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

        self._canvas = tk.Canvas(wrap, bg=C["bg"], highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient=tk.VERTICAL,
                           command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._inner = tk.Frame(self._canvas, bg=C["bg"])
        self._win = self._canvas.create_window(
            (0, 0), window=self._inner, anchor="nw")
        self._inner.bind(
            "<Configure>",
            lambda _: self._canvas.configure(
                scrollregion=self._canvas.bbox("all")))
        self._canvas.bind(
            "<Configure>",
            lambda e: self._canvas.itemconfig(self._win, width=e.width))
        self._canvas.bind(
            "<MouseWheel>",
            lambda e: self._canvas.yview_scroll(
                -1 if e.delta > 0 else 1, "units"))

    def load(self):
        self._all_goods = self.app.db.get_goods()
        self._render(self._all_goods)

    def _filter(self):
        q = self._sv.get().strip().lower()
        goods = ([g for g in self._all_goods
                  if q in g["name"].lower()
                  or q in (g.get("barcode") or "")]
                 if q else self._all_goods)
        self._render(goods)

    def _barcode_lookup(self):
        code = self._sv.get().strip()
        g = self.app.db.get_good_by_barcode(code)
        if g:
            self._sv.set("")
            self.on_add_item(g["name"], 1.0, g["price"],
                             g.get("vat","none"), g.get("department",1))
        else:
            self._filter()

    def _render(self, goods):
        for w in self._inner.winfo_children():
            w.destroy()
        cols = 3
        for i, g in enumerate(goods):
            r, c = divmod(i, cols)
            self._make_card(g, r, c)
        for c in range(cols):
            self._inner.columnconfigure(c, weight=1)

    def _make_card(self, g, row, col):
        card = tk.Frame(self._inner, bg=C["card"],
                        highlightbackground=C["border"],
                        highlightthickness=1, cursor="hand2")
        card.grid(row=row, column=col, padx=4, pady=4, sticky="nsew")
        tk.Label(card, text=g["name"],
                 font=(FONT, 11, "bold"), bg=C["card"],
                 fg=C["text"], wraplength=120,
                 justify="center").pack(fill=tk.X, padx=6, pady=(10, 2))
        tk.Label(card, text=f"{g['price']:.2f} ₽",
                 font=(FONT, 13, "bold"), bg=C["card"],
                 fg=C["primary"]).pack(pady=(0, 2))
        tk.Label(card, text=VAT_LABELS.get(g.get("vat","none"),""),
                 font=(FONT, 9), bg=C["card"],
                 fg=C["subtext"]).pack(pady=(0, 8))

        def add(event=None, _g=g):
            dlg = NumpadDialog(
                self.winfo_toplevel(),
                f"Количество: {_g['name']}", "1")
            if dlg.result:
                self.on_add_item(_g["name"], dlg.result, _g["price"],
                                 _g.get("vat","none"), _g.get("department",1))
        card.bind("<Button-1>", add)
        for ch in card.winfo_children():
            ch.bind("<Button-1>", add)

    def _manual(self):
        ManualItemDialog(self.winfo_toplevel(), self.on_add_item)


# ═══════════════════════════════════════════════════════════════════════════════
# Панель чека (правая)
# ═══════════════════════════════════════════════════════════════════════════════

class ReceiptPanel(tk.Frame):

    def __init__(self, master, app, cashier):
        super().__init__(master, bg=C["card"])
        self.app = app
        self.cashier = cashier
        self.items = []
        self._build()

    def _build(self):
        hdr = tk.Frame(self, bg=C["primary"], pady=10)
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="ЧЕК", font=(FONT, 15, "bold"),
                 bg=C["primary"], fg="#FFF").pack(side=tk.LEFT, padx=14)
        self._rtype_var = tk.StringVar(value="Приход")
        cb = ttk.Combobox(hdr, textvariable=self._rtype_var,
                          values=["Приход", "Возврат прихода"],
                          state="readonly", width=16, font=(FONT, 11))
        cb.pack(side=tk.RIGHT, padx=8)
        tk.Label(hdr, text="Тип:", font=(FONT, 11),
                 bg=C["primary"], fg="#FFF").pack(side=tk.RIGHT)

        # Список позиций
        list_wrap = tk.Frame(self, bg=C["card"])
        list_wrap.pack(fill=tk.BOTH, expand=True)
        self._ic = tk.Canvas(list_wrap, bg=C["card"], highlightthickness=0)
        sb = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL,
                           command=self._ic.yview)
        self._ic.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._ic.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._ii = tk.Frame(self._ic, bg=C["card"])
        self._ic_win = self._ic.create_window((0, 0), window=self._ii, anchor="nw")
        self._ii.bind(
            "<Configure>",
            lambda _: self._ic.configure(
                scrollregion=self._ic.bbox("all")))
        self._ic.bind(
            "<Configure>",
            lambda e: self._ic.itemconfig(self._ic_win, width=e.width))
        self._ic.bind(
            "<MouseWheel>",
            lambda e: self._ic.yview_scroll(
                -1 if e.delta > 0 else 1, "units"))

        # Итог и кнопки
        bot = tk.Frame(self, bg=C["bg"], pady=8)
        bot.pack(fill=tk.X, side=tk.BOTTOM)
        tot_row = tk.Frame(bot, bg=C["bg"])
        tot_row.pack(fill=tk.X, padx=12, pady=(4, 6))
        tk.Label(tot_row, text="ИТОГО:",
                 font=(FONT, 14, "bold"),
                 bg=C["bg"], fg=C["text"]).pack(side=tk.LEFT)
        self._total_lbl = tk.Label(tot_row, text="0.00 ₽",
                                    font=(FONT, 20, "bold"),
                                    bg=C["bg"], fg=C["primary"])
        self._total_lbl.pack(side=tk.RIGHT)

        btn_row = tk.Frame(bot, bg=C["bg"])
        btn_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        _btn(btn_row, "🗑  Очистить", self.clear,
             bg=C["error"], font_size=12, pady=12).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        _btn(btn_row, "💳  ОПЛАТИТЬ", self._pay,
             bg=C["accent"], font_size=15, pady=12).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

    def add_item(self, name, qty, price, vat="none", dept=1):
        for it in self.items:
            if (it["name"] == name and
                    abs(it["price"] - price) < 0.001 and
                    it["vat"] == vat):
                it["qty"] = round(it["qty"] + qty, 3)
                self._render()
                return
        self.items.append({"name": name, "qty": qty, "price": price,
                           "vat": vat, "dept": dept})
        self._render()

    def _render(self):
        for w in self._ii.winfo_children():
            w.destroy()
        for i, it in enumerate(self.items):
            bg = C["card"] if i % 2 == 0 else C["row_odd"]
            row = tk.Frame(self._ii, bg=bg)
            row.pack(fill=tk.X)

            # Название
            tk.Label(row, text=it["name"],
                     font=(FONT, 11), bg=bg, fg=C["text"],
                     anchor="w", width=14,
                     wraplength=140).pack(side=tk.LEFT, padx=(8, 2), pady=7)

            # − qty +
            ctrl = tk.Frame(row, bg=bg)
            ctrl.pack(side=tk.LEFT, padx=2)

            def dec(idx=i):
                self.items[idx]["qty"] = round(self.items[idx]["qty"] - 1, 3)
                if self.items[idx]["qty"] <= 0:
                    self.items.pop(idx)
                self._render()

            def inc(idx=i):
                self.items[idx]["qty"] = round(self.items[idx]["qty"] + 1, 3)
                self._render()

            def edit_qty(idx=i):
                dlg = NumpadDialog(self.winfo_toplevel(), "Количество",
                                   str(self.items[idx]["qty"]))
                if dlg.result:
                    self.items[idx]["qty"] = dlg.result
                    self._render()

            _btn(ctrl, "−", dec, bg=C["border"], fg=C["text"],
                 font_size=12, padx=8, pady=3).pack(side=tk.LEFT)
            qty_lbl = tk.Label(ctrl, text=f"{it['qty']:g}",
                               font=(FONT, 12, "bold"), bg=bg,
                               fg=C["text"], width=5, anchor="center",
                               cursor="hand2")
            qty_lbl.pack(side=tk.LEFT)
            qty_lbl.bind("<Button-1>", lambda e, idx=i: edit_qty(idx))
            _btn(ctrl, "+", inc, bg=C["border"], fg=C["text"],
                 font_size=12, padx=8, pady=3).pack(side=tk.LEFT)

            # Сумма
            total = round(it["qty"] * it["price"], 2)
            tk.Label(row, text=f"{total:.2f}₽",
                     font=(FONT, 11, "bold"), bg=bg,
                     fg=C["primary"], width=8, anchor="e").pack(
                side=tk.RIGHT, padx=(2, 2))

            def remove(idx=i):
                self.items.pop(idx)
                self._render()

            _btn(row, "✕", remove, bg=bg, fg=C["error"],
                 font_size=12, padx=5, pady=2,
                 relief=tk.FLAT).pack(side=tk.RIGHT)

        self._update_total()

    def _update_total(self):
        t = sum(round(it["qty"] * it["price"], 2) for it in self.items)
        self._total_lbl.config(text=f"{t:.2f} ₽")

    def clear(self):
        if self.items and not messagebox.askyesno(
                "Очистить чек", "Удалить все позиции?"):
            return
        self.items.clear()
        self._render()

    def _pay(self):
        if not self.items:
            messagebox.showwarning("Пустой чек", "Добавьте товары в чек")
            return
        if not self.app.kkm or not self.app.kkm.is_connected():
            messagebox.showerror("Нет связи", "ККТ не подключена.\n"
                                 "Проверьте подключение в Настройках → Соединение")
            return
        total = sum(round(it["qty"] * it["price"], 2) for it in self.items)
        rtype = 0 if self._rtype_var.get() == "Приход" else 2
        dlg = PaymentDialog(self.winfo_toplevel(), total)
        if dlg.result is None:
            return
        self._do_receipt(rtype, dlg.result, total)

    def _do_receipt(self, rtype, payments, total):
        kkm = self.app.kkm
        tax = self.app.settings.get("fiscal", "tax_system", "ОСН")
        cashier_name = self.cashier["name"]

        ok, msg = kkm.begin_receipt(rtype, cashier_name, tax)
        if not ok:
            messagebox.showerror("Ошибка открытия чека", msg)
            return

        for it in self.items:
            ok2, msg2 = kkm.add_receipt_item(
                it["name"], it["qty"], it["price"],
                it.get("vat","none"), it.get("dept",1))
            if not ok2:
                kkm.cancel_receipt()
                messagebox.showerror("Ошибка позиции",
                                     f"{it['name']}:\n{msg2}")
                return

        ok3, info = kkm.end_receipt(payments)
        if not ok3:
            messagebox.showerror("Ошибка закрытия чека", str(info))
            return

        rno = info.get("receipt_no", 0) if isinstance(info, dict) else 0
        dno = info.get("doc_no", 0)     if isinstance(info, dict) else 0
        sno = self.app.kkt_status.get("shift_no", 0)

        self.app.db.save_receipt(
            cashier=cashier_name, shift_no=sno,
            receipt_no=rno, doc_no=dno, receipt_type=rtype,
            total=total,
            payment_cash=float(payments.get(PAYMENT_CASH, 0)),
            payment_elec=float(payments.get(PAYMENT_ELECTRONIC, 0)),
            items=list(self.items))
        self.app.db.add_operation(
            "receipt", "sell" if rtype == 0 else "return",
            amount=total, cashier=cashier_name,
            receipt_no=rno, doc_no=dno, result="OK")

        logger.info("Чек №%s закрыт, итого %.2f", rno, total)
        self.items.clear()
        self._render()
        self.app.update_kkt_status()

        change = payments.get(PAYMENT_CASH, 0) - total
        txt = (f"Чек №{rno} пробит\n"
               f"Итого: {total:.2f} ₽")
        if payments.get(PAYMENT_CASH, 0):
            txt += f"\nНаличные: {payments[PAYMENT_CASH]:.2f} ₽"
        if payments.get(PAYMENT_ELECTRONIC, 0):
            txt += f"\nБезналичные: {payments[PAYMENT_ELECTRONIC]:.2f} ₽"
        if change > 0.005:
            txt += f"\n\n💵 Сдача: {change:.2f} ₽"
        messagebox.showinfo("✅ Чек пробит", txt)


# ═══════════════════════════════════════════════════════════════════════════════
# Диалог оплаты
# ═══════════════════════════════════════════════════════════════════════════════

class PaymentDialog(tk.Toplevel):

    def __init__(self, parent, total):
        super().__init__(parent)
        self.title("Оплата")
        self.result = None
        self.total = total
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=C["bg"])
        self._build()
        self.geometry("+%d+%d" % (
            parent.winfo_rootx() + parent.winfo_width()  // 2 - 210,
            parent.winfo_rooty() + parent.winfo_height() // 2 - 230))
        self.wait_window()

    def _build(self):
        tk.Label(self, text="Итого к оплате",
                 font=(FONT, 12), bg=C["bg"],
                 fg=C["subtext"]).pack(pady=(18, 0))
        tk.Label(self, text=f"{self.total:.2f} ₽",
                 font=(FONT, 30, "bold"), bg=C["bg"],
                 fg=C["primary"]).pack(pady=(0, 14))
        _sep(self).pack(fill=tk.X, padx=20)

        form = tk.Frame(self, bg=C["bg"])
        form.pack(padx=20, pady=14)

        tk.Label(form, text="Наличные (₽):",
                 font=(FONT, 13), bg=C["bg"],
                 fg=C["text"]).grid(row=0, column=0, sticky="w", pady=7, padx=(0,10))
        self._cv = tk.StringVar(value=f"{self.total:.2f}")
        e1 = ttk.Entry(form, textvariable=self._cv,
                       font=(FONT, 14), width=14)
        e1.grid(row=0, column=1, pady=7)
        e1.bind("<FocusIn>", lambda _: e1.select_range(0, tk.END))

        tk.Label(form, text="Безналичные (₽):",
                 font=(FONT, 13), bg=C["bg"],
                 fg=C["text"]).grid(row=1, column=0, sticky="w", pady=7, padx=(0,10))
        self._ev = tk.StringVar(value="0.00")
        e2 = ttk.Entry(form, textvariable=self._ev,
                       font=(FONT, 14), width=14)
        e2.grid(row=1, column=1, pady=7)
        e2.bind("<FocusIn>", lambda _: e2.select_range(0, tk.END))

        quick = tk.Frame(self, bg=C["bg"])
        quick.pack(pady=(0, 6))
        _btn(quick, "💵 Только наличные", self._cash_only,
             bg=C["primary2"], font_size=12, pady=9).pack(
            side=tk.LEFT, padx=4)
        _btn(quick, "💳 Только карта", self._card_only,
             bg=C["success"], font_size=12, pady=9).pack(
            side=tk.LEFT, padx=4)

        self._change_lbl = tk.Label(self, text="",
                                     font=(FONT, 13, "bold"),
                                     bg=C["bg"], fg=C["success"])
        self._change_lbl.pack(pady=4)
        self._cv.trace_add("write", lambda *_: self._upd())
        self._ev.trace_add("write", lambda *_: self._upd())
        self._upd()

        bots = tk.Frame(self, bg=C["bg"])
        bots.pack(pady=12)
        _btn(bots, "Отмена", self.destroy,
             bg=C["error"], font_size=13, pady=12).pack(
            side=tk.LEFT, padx=5)
        _btn(bots, "  ПРОВЕСТИ  ", self._confirm,
             bg=C["accent"], font_size=15, pady=12).pack(
            side=tk.LEFT, padx=5)

    def _upd(self):
        try:
            cash = float(self._cv.get() or 0)
            elec = float(self._ev.get() or 0)
            paid = cash + elec
            if paid >= self.total - 0.005:
                ch = paid - self.total
                self._change_lbl.config(
                    text=f"Сдача: {ch:.2f} ₽" if ch > 0.005 else "✅ Сумма принята",
                    fg=C["success"])
            else:
                self._change_lbl.config(
                    text=f"Не хватает: {self.total - paid:.2f} ₽",
                    fg=C["error"])
        except Exception:
            self._change_lbl.config(text="")

    def _cash_only(self):
        self._cv.set(f"{self.total:.2f}")
        self._ev.set("0.00")

    def _card_only(self):
        self._cv.set("0.00")
        self._ev.set(f"{self.total:.2f}")

    def _confirm(self):
        try:
            cash = float(self._cv.get() or 0)
            elec = float(self._ev.get() or 0)
        except ValueError:
            messagebox.showerror("Ошибка", "Введите суммы", parent=self)
            return
        if cash + elec < self.total - 0.005:
            messagebox.showerror("Ошибка",
                                 "Сумма оплаты меньше итога", parent=self)
            return
        self.result = {PAYMENT_CASH: cash, PAYMENT_ELECTRONIC: elec}
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
# Диалог ввода позиции вручную
# ═══════════════════════════════════════════════════════════════════════════════

class ManualItemDialog(tk.Toplevel):

    def __init__(self, parent, on_add):
        super().__init__(parent)
        self.title("Добавить вручную")
        self.on_add = on_add
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=C["bg"])
        self._build()
        self.geometry("+%d+%d" % (
            parent.winfo_rootx() + parent.winfo_width()  // 2 - 200,
            parent.winfo_rooty() + parent.winfo_height() // 2 - 200))

    def _build(self):
        tk.Label(self, text="Ручной ввод позиции",
                 font=(FONT, 14, "bold"), bg=C["bg"],
                 fg=C["text"]).pack(pady=(14, 10))

        form = tk.Frame(self, bg=C["bg"])
        form.pack(padx=20, pady=4)
        field_defs = [
            ("Наименование:", "name",  "Товар"),
            ("Количество:",   "qty",   "1"),
            ("Цена (₽):",     "price", "0.00"),
        ]
        self._vars = {}
        for r, (lbl, key, default) in enumerate(field_defs):
            tk.Label(form, text=lbl, font=(FONT, 12), bg=C["bg"],
                     anchor="e", width=16).grid(
                row=r, column=0, pady=8, padx=(0, 8))
            v = tk.StringVar(value=default)
            self._vars[key] = v
            e = ttk.Entry(form, textvariable=v,
                          font=(FONT, 13), width=20)
            e.grid(row=r, column=1, pady=8)
            if r == 0:
                e.focus_set()

        tk.Label(form, text="НДС:", font=(FONT, 12), bg=C["bg"],
                 anchor="e", width=16).grid(
            row=3, column=0, pady=8, padx=(0, 8))
        self._vat = tk.StringVar(value="none")
        ttk.Combobox(form, textvariable=self._vat,
                     values=VAT_OPTIONS, state="readonly",
                     font=(FONT, 12), width=18).grid(
            row=3, column=1, pady=8)

        bots = tk.Frame(self, bg=C["bg"])
        bots.pack(pady=14)
        _btn(bots, "Отмена", self.destroy,
             bg=C["error"], font_size=13).pack(side=tk.LEFT, padx=6)
        _btn(bots, "Добавить", self._add,
             bg=C["success"], font_size=13).pack(side=tk.LEFT, padx=6)

    def _add(self):
        name = self._vars["name"].get().strip()
        if not name:
            messagebox.showerror("Ошибка", "Введите наименование", parent=self)
            return
        try:
            qty   = float(self._vars["qty"].get())
            price = float(self._vars["price"].get())
            assert qty > 0 and price >= 0
        except Exception:
            messagebox.showerror("Ошибка",
                                 "Некорректные количество/цена", parent=self)
            return
        self.on_add(name, qty, price, self._vat.get(), 1)
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
# ПОС-экран
# ═══════════════════════════════════════════════════════════════════════════════

class POSFrame(tk.Frame):

    def __init__(self, master, app, cashier):
        super().__init__(master, bg=C["bg"])
        self.app = app
        self.cashier = cashier
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(0, weight=1)
        self._receipt = ReceiptPanel(self, app, cashier)
        self._goods   = GoodsPanel(self, app, self._receipt.add_item)
        self._goods.grid(row=0, column=0, sticky="nsew", padx=(0, 2))
        self._receipt.grid(row=0, column=1, sticky="nsew")

    def refresh_goods(self):
        self._goods.load()


# ═══════════════════════════════════════════════════════════════════════════════
# Диалоги редактирования
# ═══════════════════════════════════════════════════════════════════════════════

class CashierEditDialog(tk.Toplevel):

    def __init__(self, parent, db, cashier, on_save):
        super().__init__(parent)
        self.db = db
        self.cashier = cashier
        self.on_save = on_save
        self.title("Кассир" if cashier else "Новый кассир")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self._build()
        self.wait_window()

    def _build(self):
        form = tk.Frame(self, bg=C["bg"])
        form.pack(padx=24, pady=18)
        g = self.cashier or {}
        self._vars = {}
        for r, (lbl, key, val, show) in enumerate([
            ("Имя:",  "name", g.get("name",""), ""),
            ("PIN:",  "pin",  g.get("pin",""),  "*"),
        ]):
            tk.Label(form, text=lbl, font=(FONT, 12), bg=C["bg"],
                     anchor="e", width=8).grid(row=r, column=0, pady=8, padx=(0,8))
            v = tk.StringVar(value=val)
            self._vars[key] = v
            ttk.Entry(form, textvariable=v, font=(FONT, 12),
                      width=22, show=show).grid(row=r, column=1)
        tk.Label(form, text="Роль:", font=(FONT, 12), bg=C["bg"],
                 anchor="e", width=8).grid(row=2, column=0, pady=8, padx=(0,8))
        self._role = tk.StringVar(value=g.get("role","cashier"))
        ttk.Combobox(form, textvariable=self._role,
                     values=["cashier","admin"], state="readonly",
                     font=(FONT, 12), width=20).grid(row=2, column=1)
        bots = tk.Frame(self, bg=C["bg"])
        bots.pack(pady=(0, 16))
        _btn(bots, "Отмена", self.destroy,
             bg=C["error"], font_size=12).pack(side=tk.LEFT, padx=6)
        _btn(bots, "Сохранить", self._save,
             bg=C["success"], font_size=12).pack(side=tk.LEFT, padx=6)

    def _save(self):
        name = self._vars["name"].get().strip()
        if not name:
            messagebox.showerror("Ошибка", "Введите имя кассира"); return
        pin  = self._vars["pin"].get().strip()
        role = self._role.get()
        if self.cashier:
            self.db.update_cashier(self.cashier["id"], name, pin, role)
        else:
            self.db.add_cashier(name, pin, role)
        self.on_save()
        self.destroy()


class GoodEditDialog(tk.Toplevel):

    def __init__(self, parent, db, good, on_save):
        super().__init__(parent)
        self.db = db
        self.good = good
        self.on_save = on_save
        self.title("Товар" if good else "Новый товар")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self._build()
        self.wait_window()

    def _build(self):
        form = tk.Frame(self, bg=C["bg"])
        form.pack(padx=24, pady=18)
        g = self.good or {}
        self._vars = {}
        for r, (lbl, key, val) in enumerate([
            ("Наименование:", "name",    str(g.get("name",""))),
            ("Цена (₽):",     "price",   str(g.get("price","0"))),
            ("Штрихкод:",     "barcode", str(g.get("barcode",""))),
            ("Ед. изм.:",     "unit",    str(g.get("unit","шт"))),
        ]):
            tk.Label(form, text=lbl, font=(FONT, 12), bg=C["bg"],
                     anchor="e", width=16).grid(
                row=r, column=0, pady=8, padx=(0,8))
            v = tk.StringVar(value=val)
            self._vars[key] = v
            ttk.Entry(form, textvariable=v, font=(FONT, 12),
                      width=24).grid(row=r, column=1, sticky="w")
        # НДС
        tk.Label(form, text="НДС:", font=(FONT, 12), bg=C["bg"],
                 anchor="e", width=16).grid(
            row=4, column=0, pady=8, padx=(0,8))
        self._vat = tk.StringVar(value=str(g.get("vat","none")))
        ttk.Combobox(form, textvariable=self._vat,
                     values=VAT_OPTIONS, state="readonly",
                     font=(FONT, 12), width=22).grid(
            row=4, column=1, sticky="w")
        # Отдел
        tk.Label(form, text="Отдел (1-16):", font=(FONT, 12), bg=C["bg"],
                 anchor="e", width=16).grid(
            row=5, column=0, pady=8, padx=(0,8))
        self._dept = tk.StringVar(value=str(g.get("department",1)))
        ttk.Spinbox(form, textvariable=self._dept,
                    from_=1, to=16, width=5,
                    font=(FONT, 12)).grid(row=5, column=1, sticky="w")
        bots = tk.Frame(self, bg=C["bg"])
        bots.pack(pady=(0,16))
        _btn(bots, "Отмена", self.destroy,
             bg=C["error"], font_size=12).pack(side=tk.LEFT, padx=6)
        _btn(bots, "Сохранить", self._save,
             bg=C["success"], font_size=12).pack(side=tk.LEFT, padx=6)

    def _save(self):
        name = self._vars["name"].get().strip()
        if not name:
            messagebox.showerror("Ошибка", "Введите наименование"); return
        try:
            price = float(self._vars["price"].get())
            dept  = int(self._dept.get())
            assert price >= 0 and 1 <= dept <= 16
        except Exception:
            messagebox.showerror("Ошибка", "Некорректная цена или отдел"); return
        if self.good:
            self.db.update_good(self.good["id"], name, price,
                                self._vat.get(), dept,
                                self._vars["barcode"].get().strip(),
                                self._vars["unit"].get().strip() or "шт")
        else:
            self.db.add_good(name, price, self._vat.get(), dept,
                             self._vars["barcode"].get().strip(),
                             self._vars["unit"].get().strip() or "шт")
        self.on_save()
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
# Окно настроек (единое)
# ═══════════════════════════════════════════════════════════════════════════════

class SettingsWindow(tk.Toplevel):

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title("Настройки и управление")
        self.configure(bg=C["bg"])
        self.geometry("940x660")
        self.minsize(820, 560)
        self.transient(parent)
        self._build()

    def _build(self):
        nb = ttk.Notebook(self)
        nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        self._tab_kassa(nb)
        self._tab_conn(nb)
        self._tab_cashiers(nb)
        self._tab_goods(nb)
        self._tab_history(nb)
        self._tab_diag(nb)

    # ── Касса ─────────────────────────────────────────────────────────────────
    def _tab_kassa(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  Касса  ")

        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill=tk.X, padx=20, pady=14)
        self._kkt_lbl = tk.Label(top, text="ККТ: проверка...",
                                  font=(FONT, 13), bg=C["bg"], fg=C["warn"])
        self._kkt_lbl.pack(side=tk.LEFT)
        rf = tk.Frame(top, bg=C["bg"])
        rf.pack(side=tk.RIGHT)
        _btn(rf, "Подключить", self._kkt_connect,
             bg=C["primary"], font_size=12, pady=8).pack(side=tk.LEFT, padx=3)
        _btn(rf, "Отключить", self._kkt_disconnect,
             bg=C["subtext"], font_size=12, pady=8).pack(side=tk.LEFT, padx=3)

        _sep(f).pack(fill=tk.X, padx=20)

        ops = [
            ("📂  Открыть смену",   C["primary"],  self._open_shift),
            ("📁  Z-отчёт / Закрыть смену", C["error"], self._close_shift),
            ("📊  X-Отчёт",         C["primary2"], self._x_report),
            ("💸  Внесение",        C["success"],  self._cash_in),
            ("💰  Изъятие",         C["warn"],     self._cash_out),
            ("🖨  Протяжка ленты",  C["subtext"],  self._feed),
        ]
        grid = tk.Frame(f, bg=C["bg"])
        grid.pack(padx=20, pady=14, anchor="w")
        cols = 3
        for i, (text, bg, cmd) in enumerate(ops):
            r, c = divmod(i, cols)
            _btn(grid, text, cmd, bg=bg,
                 font_size=12, padx=16, pady=16, width=22).grid(
                row=r, column=c, padx=5, pady=5)

        self._kassa_msg = tk.Label(f, text="", font=(FONT, 12),
                                    bg=C["bg"], fg=C["success"],
                                    wraplength=700, justify="left")
        self._kassa_msg.pack(padx=20, pady=4, anchor="w")
        self._kkt_lbl_update()

    def _kkt_lbl_update(self):
        if self.app.kkm and self.app.kkm.is_connected():
            st = self.app.kkt_status
            shift = "Открыта" if st.get("shift_open") else "Закрыта"
            sno = st.get("shift_no","")
            self._kkt_lbl.config(
                text=f"✅ ККТ подключена  |  Смена {sno}: {shift}  |  Чеков: {st.get('receipt_no',0)}",
                fg=C["success"])
        else:
            self._kkt_lbl.config(text="❌ ККТ не подключена", fg=C["error"])

    def _msg_ok(self, txt):
        self._kassa_msg.config(text=f"✅ {txt}", fg=C["success"])
        self._kkt_lbl_update()
        self.app.header_update()

    def _msg_err(self, txt):
        self._kassa_msg.config(text=f"❌ {txt}", fg=C["error"])

    def _kkt_connect(self):
        self._kassa_msg.config(text="⏳ Подключение...", fg=C["warn"])
        self.update()
        ok, msg = self.app.connect_kkm()
        (self._msg_ok if ok else self._msg_err)(msg)

    def _kkt_disconnect(self):
        if self.app.kkm:
            self.app.kkm.disconnect()
        self._msg_err("ККТ отключена")

    def _need_kkt(self):
        if not self.app.kkm or not self.app.kkm.is_connected():
            self._msg_err("ККТ не подключена")
            return False
        return True

    def _open_shift(self):
        if not self._need_kkt(): return
        cashier = (self.app.cashier["name"]
                   if self.app.cashier else "Администратор")
        ok, msg = self.app.kkm.open_shift(cashier)
        if ok:
            self.app.update_kkt_status()
            self.app.db.open_shift_record(
                self.app.kkt_status.get("shift_no", 0), cashier)
            self._msg_ok(msg)
        else:
            self._msg_err(msg)

    def _close_shift(self):
        if not self._need_kkt(): return
        if not messagebox.askyesno(
                "Z-отчёт", "Снять Z-отчёт и закрыть смену?"):
            return
        ok, msg = self.app.kkm.close_shift()
        if ok:
            self.app.update_kkt_status()
            self._msg_ok(msg)
        else:
            self._msg_err(msg)

    def _x_report(self):
        if not self._need_kkt(): return
        ok, msg = self.app.kkm.x_report()
        (self._msg_ok if ok else self._msg_err)(msg)

    def _cash_in(self):
        if not self._need_kkt(): return
        dlg = NumpadDialog(self, "Сумма внесения (₽)", "0")
        if dlg.result:
            ok, msg = self.app.kkm.cash_in(dlg.result)
            if ok:
                self.app.db.add_operation(
                    "cash_in", amount=dlg.result,
                    cashier=(self.app.cashier["name"]
                             if self.app.cashier else ""))
            (self._msg_ok if ok else self._msg_err)(msg)

    def _cash_out(self):
        if not self._need_kkt(): return
        dlg = NumpadDialog(self, "Сумма изъятия (₽)", "0")
        if dlg.result:
            ok, msg = self.app.kkm.cash_out(dlg.result)
            if ok:
                self.app.db.add_operation(
                    "cash_out", amount=dlg.result,
                    cashier=(self.app.cashier["name"]
                             if self.app.cashier else ""))
            (self._msg_ok if ok else self._msg_err)(msg)

    def _feed(self):
        if not self._need_kkt(): return
        ok, msg = self.app.kkm.feed_paper(3)
        (self._msg_ok if ok else self._msg_err)(msg)

    # ── Соединение ────────────────────────────────────────────────────────────
    def _tab_conn(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  Соединение  ")
        s = self.app.settings.get("connection") or {}
        form = tk.Frame(f, bg=C["bg"])
        form.pack(padx=30, pady=20, anchor="w")

        tk.Label(form, text="Тип подключения:", font=(FONT, 12),
                 bg=C["bg"], fg=C["text"]).grid(
            row=0, column=0, sticky="w", pady=8, padx=(0,12))
        self._port_type = tk.StringVar(value=s.get("port_type","COM"))
        for j, t in enumerate(["COM","USB","TCP/IP"]):
            ttk.Radiobutton(form, text=t, variable=self._port_type,
                            value=t).grid(row=0, column=j+1, padx=6)

        flds = [
            ("COM-порт:",      "com_port",   s.get("com_port","COM3")),
            ("Скорость (baud):","baud_rate", str(s.get("baud_rate",115200))),
            ("IP-адрес:",      "ip_address", s.get("ip_address","192.168.1.100")),
            ("IP-порт:",       "ip_port",    str(s.get("ip_port",7777))),
            ("Таймаут (мс):",  "timeout",    str(s.get("timeout",3000))),
        ]
        self._conn_vars = {}
        for r, (lbl, key, val) in enumerate(flds, 1):
            tk.Label(form, text=lbl, font=(FONT, 12), bg=C["bg"],
                     fg=C["text"]).grid(row=r, column=0, sticky="w",
                                        pady=8, padx=(0,12))
            v = tk.StringVar(value=val)
            self._conn_vars[key] = v
            ttk.Entry(form, textvariable=v, font=(FONT, 12),
                      width=26).grid(row=r, column=1, columnspan=3,
                                     sticky="w", pady=8)

        br = tk.Frame(f, bg=C["bg"])
        br.pack(padx=30, pady=6, anchor="w")
        _btn(br, "Сохранить", self._save_conn,
             bg=C["primary"], font_size=12, pady=10).pack(side=tk.LEFT, padx=(0,8))
        _btn(br, "Сохранить и подключить", self._save_connect,
             bg=C["success"], font_size=12, pady=10).pack(side=tk.LEFT)
        self._conn_msg = tk.Label(f, text="", font=(FONT, 12),
                                   bg=C["bg"], fg=C["success"])
        self._conn_msg.pack(padx=30, pady=4, anchor="w")

    def _save_conn(self):
        vals = {k: v.get() for k, v in self._conn_vars.items()}
        vals["port_type"] = self._port_type.get()
        try:
            vals["baud_rate"] = int(vals["baud_rate"])
            vals["ip_port"]   = int(vals["ip_port"])
            vals["timeout"]   = int(vals["timeout"])
        except ValueError:
            self._conn_msg.config(
                text="❌ Некорректные числовые значения", fg=C["error"])
            return
        self.app.settings.update_section("connection", vals)
        self._conn_msg.config(text="✅ Настройки сохранены", fg=C["success"])

    def _save_connect(self):
        self._save_conn()
        ok, msg = self.app.connect_kkm()
        self._conn_msg.config(
            text=f"{'✅' if ok else '❌'} {msg}",
            fg=C["success"] if ok else C["error"])
        self.app.header_update()

    # ── Кассиры ───────────────────────────────────────────────────────────────
    def _tab_cashiers(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  Кассиры  ")
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill=tk.X, padx=16, pady=10)
        _btn(top, "+ Добавить", self._add_cashier,
             bg=C["success"], font_size=12, pady=8).pack(side=tk.LEFT)

        tf, self._ct = _make_tree(
            f, ("Имя","PIN","Роль"), [180, 80, 100])
        tf.pack(fill=tk.BOTH, expand=True, padx=16, pady=4)

        br = tk.Frame(f, bg=C["bg"])
        br.pack(fill=tk.X, padx=16, pady=6)
        _btn(br, "✏ Изменить", self._edit_cashier,
             bg=C["primary2"], font_size=12, pady=8).pack(side=tk.LEFT, padx=(0,6))
        _btn(br, "🗑 Удалить", self._del_cashier,
             bg=C["error"], font_size=12, pady=8).pack(side=tk.LEFT)
        self._load_cashiers()

    def _load_cashiers(self):
        self._ct.delete(*self._ct.get_children())
        for c in self.app.db.get_cashiers():
            self._ct.insert("", tk.END, iid=str(c["id"]),
                            values=(c["name"],
                                    "●●●●" if c.get("pin") else "—",
                                    c["role"]))

    def _add_cashier(self):
        CashierEditDialog(self, self.app.db, None, self._on_cashiers_saved)

    def _edit_cashier(self):
        sel = self._ct.selection()
        if not sel: return
        cs = {c["id"]: c for c in self.app.db.get_cashiers()}
        CashierEditDialog(self, self.app.db,
                          cs.get(int(sel[0])), self._on_cashiers_saved)

    def _del_cashier(self):
        sel = self._ct.selection()
        if not sel: return
        if messagebox.askyesno("Удалить", "Удалить кассира?"):
            self.app.db.delete_cashier(int(sel[0]))
            self._on_cashiers_saved()

    def _on_cashiers_saved(self):
        self._load_cashiers()
        if hasattr(self.app, "_login_frame"):
            self.app._login_frame.refresh()

    # ── Товары ────────────────────────────────────────────────────────────────
    def _tab_goods(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  Товары  ")
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill=tk.X, padx=16, pady=10)
        _btn(top, "+ Добавить", self._add_good,
             bg=C["success"], font_size=12, pady=8).pack(side=tk.LEFT, padx=(0,8))
        self._gs = tk.StringVar()
        self._gs.trace_add("write", lambda *_: self._load_goods())
        ttk.Entry(top, textvariable=self._gs,
                  font=(FONT, 12), width=20).pack(side=tk.LEFT)
        tk.Label(top, text=" 🔍 поиск", font=(FONT, 11),
                 bg=C["bg"], fg=C["subtext"]).pack(side=tk.LEFT)

        tf, self._gt = _make_tree(
            f, ("Наименование","Цена","НДС","Отдел","Штрихкод","Ед."),
            [200, 90, 90, 60, 140, 60])
        tf.pack(fill=tk.BOTH, expand=True, padx=16, pady=4)

        br = tk.Frame(f, bg=C["bg"])
        br.pack(fill=tk.X, padx=16, pady=6)
        _btn(br, "✏ Изменить", self._edit_good,
             bg=C["primary2"], font_size=12, pady=8).pack(side=tk.LEFT, padx=(0,6))
        _btn(br, "🗑 Удалить", self._del_good,
             bg=C["error"], font_size=12, pady=8).pack(side=tk.LEFT)
        self._load_goods()

    def _load_goods(self):
        self._gt.delete(*self._gt.get_children())
        q = self._gs.get() if hasattr(self, "_gs") else ""
        for g in self.app.db.get_goods(search=q):
            self._gt.insert("", tk.END, iid=str(g["id"]),
                            values=(g["name"], f"{g['price']:.2f}",
                                    VAT_LABELS.get(g["vat"], g["vat"]),
                                    g["department"],
                                    g.get("barcode",""),
                                    g.get("unit","шт")))

    def _add_good(self):
        GoodEditDialog(self, self.app.db, None, self._on_goods_saved)

    def _edit_good(self):
        sel = self._gt.selection()
        if not sel: return
        gs = {g["id"]: g for g in self.app.db.get_goods()}
        GoodEditDialog(self, self.app.db,
                       gs.get(int(sel[0])), self._on_goods_saved)

    def _del_good(self):
        sel = self._gt.selection()
        if not sel: return
        if messagebox.askyesno("Удалить", "Удалить товар?"):
            self.app.db.delete_good(int(sel[0]))
            self._on_goods_saved()

    def _on_goods_saved(self):
        self._load_goods()
        self.app.refresh_goods_panel()

    # ── История чеков ─────────────────────────────────────────────────────────
    def _tab_history(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  История  ")
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill=tk.X, padx=16, pady=10)
        _btn(top, "🔄 Обновить", self._load_hist,
             bg=C["primary2"], font_size=12, pady=8).pack(side=tk.LEFT, padx=(0,8))
        _btn(top, "↩ Возврат по чеку", self._do_return,
             bg=C["accent"], font_size=12, pady=8).pack(side=tk.LEFT)

        tf, self._ht = _make_tree(
            f, ("ID","Дата/Время","Кассир","Чек №","Итого","Нал","Безнал","Статус"),
            [40, 140, 120, 60, 90, 90, 90, 90])
        tf.pack(fill=tk.BOTH, expand=True, padx=16, pady=4)
        self._load_hist()

    def _load_hist(self):
        self._ht.delete(*self._ht.get_children())
        for r in self.app.db.get_receipts(limit=300):
            rtype_lbl = ("↩ Возврат" if r["receipt_type"] in (2,3)
                         else "Продажа")
            status = "Возврат сделан" if r["is_returned"] else rtype_lbl
            self._ht.insert("", tk.END, iid=str(r["id"]),
                            values=(r["id"], r["created_at"],
                                    r.get("cashier",""),
                                    r.get("receipt_no",""),
                                    f"{r['total']:.2f}₽",
                                    f"{r.get('payment_cash',0):.2f}",
                                    f"{r.get('payment_elec',0):.2f}",
                                    status))

    def _do_return(self):
        sel = self._ht.selection()
        if not sel:
            messagebox.showinfo("Возврат", "Выберите чек в списке")
            return
        r = self.app.db.get_receipt(int(sel[0]))
        if not r: return
        if r.get("is_returned"):
            messagebox.showwarning("Возврат",
                                   "По этому чеку уже был оформлен возврат")
            return
        if r.get("receipt_type") in (2, 3):
            messagebox.showwarning("Возврат",
                                   "Нельзя сделать возврат на чек-возврат")
            return
        if not self.app.kkm or not self.app.kkm.is_connected():
            messagebox.showerror("Ошибка", "ККТ не подключена")
            return
        if not messagebox.askyesno(
                "Возврат",
                f"Возврат чека №{r.get('receipt_no','?')}\n"
                f"Итого: {r['total']:.2f} ₽, позиций: {len(r.get('items',[]))}"):
            return
        items = r.get("items", [])
        total = r["total"]
        kkm = self.app.kkm
        cashier = (self.app.cashier["name"]
                   if self.app.cashier else "Администратор")
        tax = self.app.settings.get("fiscal","tax_system","ОСН")

        ok, msg = kkm.begin_receipt(2, cashier, tax)
        if not ok:
            messagebox.showerror("Ошибка", f"Не удалось открыть чек возврата:\n{msg}")
            return
        for it in items:
            ok2, msg2 = kkm.add_receipt_item(
                it["name"], it["qty"], it["price"],
                it.get("vat","none"), it.get("dept",1))
            if not ok2:
                kkm.cancel_receipt()
                messagebox.showerror("Ошибка", f"{it['name']}:\n{msg2}")
                return
        ok3, info = kkm.end_receipt({PAYMENT_CASH: total})
        if not ok3:
            messagebox.showerror("Ошибка закрытия", str(info))
            return
        ret_id = self.app.db.save_receipt(
            cashier=cashier,
            shift_no=self.app.kkt_status.get("shift_no",0),
            receipt_no=info.get("receipt_no",0) if isinstance(info,dict) else 0,
            doc_no=info.get("doc_no",0) if isinstance(info,dict) else 0,
            receipt_type=2, total=total,
            payment_cash=total, payment_elec=0, items=items)
        self.app.db.mark_receipt_returned(r["id"], ret_id)
        self.app.update_kkt_status()
        self._load_hist()
        messagebox.showinfo("✅ Возврат выполнен",
                            f"Возврат по чеку №{r.get('receipt_no','?')} оформлен")

    # ── Диагностика ───────────────────────────────────────────────────────────
    def _tab_diag(self, nb):
        f = tk.Frame(nb, bg=C["bg"])
        nb.add(f, text="  Диагностика  ")
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill=tk.X, padx=16, pady=10)
        _btn(top, "🔄 Обновить", self._refresh_diag,
             bg=C["primary"], font_size=12, pady=8).pack(side=tk.LEFT, padx=(0,8))
        _btn(top, "📋 Журнал", self._show_log,
             bg=C["subtext"], font_size=12, pady=8).pack(side=tk.LEFT)

        self._diag_txt = tk.Text(
            f, font=("Consolas", 11), relief=tk.FLAT, bd=0,
            bg=C["card"], fg=C["text"],
            highlightbackground=C["border"], highlightthickness=1,
            wrap=tk.WORD, state=tk.DISABLED)
        self._diag_txt.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0,10))
        self._refresh_diag()

    def _refresh_diag(self):
        lines = []
        if self.app.kkm and self.app.kkm.is_connected():
            st = self.app.kkm.get_status()
            lines += [
                "=== Статус ККТ ===",
                f"Модель:          {st.get('model','—')}",
                f"Серийный №:      {st.get('serial','—')}",
                f"Рег. № ККТ:      {st.get('kkt_reg','—')}",
                f"Номер ФН:        {st.get('fn','—')}",
                f"Смена:           {'Открыта' if st.get('shift_open') else 'Закрыта'} (№{st.get('shift_no','—')})",
                f"Чеков в смене:   {st.get('receipt_no','—')}",
                f"Дата/Время ККТ:  {st.get('date_time','—')}",
                f"Наличные в ящ.:  {st.get('cash_in_drawer',0):.2f} ₽",
            ]
            if st.get("error"):
                lines.append(f"\n⚠ Ошибка ККТ: {st['error']}")
            lines.append("\n=== Фискальная информация ===")
            for k, v in self.app.kkm.get_fiscal_info().items():
                lines.append(f"{k:<24} {v}")
        else:
            lines.append("ККТ не подключена.\n\n"
                         "Перейдите на вкладку «Соединение» "
                         "и нажмите «Сохранить и подключить».")
        self._set_txt(self._diag_txt, "\n".join(lines))

    def _show_log(self):
        w = tk.Toplevel(self)
        w.title("Журнал событий")
        w.geometry("720x420")
        w.configure(bg=C["bg"])
        t = tk.Text(w, font=("Consolas", 10), wrap=tk.WORD,
                    relief=tk.FLAT, bd=0, bg=C["card"])
        t.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        for e in self.app.db.get_events(300):
            t.insert(tk.END,
                     f"[{e['timestamp']}] [{e['level']}] {e['message']}\n")
        t.config(state=tk.DISABLED)

    @staticmethod
    def _set_txt(w, txt):
        w.config(state=tk.NORMAL)
        w.delete("1.0", tk.END)
        w.insert(tk.END, txt)
        w.config(state=tk.DISABLED)


# ═══════════════════════════════════════════════════════════════════════════════
# Главный класс приложения
# ═══════════════════════════════════════════════════════════════════════════════

class App(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("КассаПРО — Штрих-М")
        self.geometry("1280x800")
        self.minsize(1024, 640)
        self.configure(bg=C["bg"])
        try:
            self.state("zoomed")     # Windows: развернуть
        except Exception:
            pass

        self.db       = Database()
        self.settings = SettingsManager()
        self.kkm      = None
        self.cashier  = None
        self.kkt_status = {}

        self._setup_styles()
        self._build_header()
        self._content = tk.Frame(self, bg=C["bg"])
        self._content.pack(fill=tk.BOTH, expand=True)
        self._show_login()

        # Автоподключение в фоне
        self.after(400, self._auto_connect)

    def _setup_styles(self):
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure("TNotebook", background=C["bg"], borderwidth=0)
        s.configure("TNotebook.Tab", font=(FONT, 12),
                    padding=[14, 8],
                    background=C["border"], foreground=C["text"])
        s.map("TNotebook.Tab",
              background=[("selected", C["primary"])],
              foreground=[("selected","#FFF")])
        s.configure("Treeview", font=(FONT, 11), rowheight=32,
                    background=C["card"], fieldbackground=C["card"],
                    foreground=C["text"])
        s.configure("Treeview.Heading", font=(FONT, 11, "bold"),
                    background=C["primary"], foreground="#FFF")
        s.map("Treeview", background=[("selected", C["primary2"])])
        s.configure("TEntry", padding=5)
        s.configure("TCombobox", padding=4)

    def _build_header(self):
        self._hdr = tk.Frame(self, bg=C["header_bg"], height=52)
        self._hdr.pack(fill=tk.X)
        self._hdr.pack_propagate(False)

        tk.Label(self._hdr, text="КассаПРО",
                 font=(FONT, 16, "bold"),
                 bg=C["header_bg"], fg="#FFF").pack(side=tk.LEFT, padx=16)

        self._h_kkt = tk.Label(self._hdr, text="○ ККТ откл.",
                                font=(FONT, 11),
                                bg=C["header_bg"], fg="#EF9A9A")
        self._h_kkt.pack(side=tk.LEFT, padx=20)

        self._h_cashier = tk.Label(self._hdr, text="",
                                    font=(FONT, 12, "bold"),
                                    bg=C["header_bg"], fg="#FFF")
        self._h_cashier.pack(side=tk.LEFT, padx=6)

        self._h_shift = tk.Label(self._hdr, text="",
                                  font=(FONT, 11),
                                  bg=C["header_bg"], fg="#B0BEC5")
        self._h_shift.pack(side=tk.LEFT, padx=6)

        _btn(self._hdr, "⚙", self.open_settings,
             bg=C["header_bg"], fg="#FFF", font_size=18,
             padx=12, pady=6, relief=tk.FLAT).pack(side=tk.RIGHT, padx=6)
        _btn(self._hdr, "Сменить кассира", self.logout,
             bg="#0D47A1", fg="#FFF", font_size=11,
             padx=10, pady=6).pack(side=tk.RIGHT, padx=6)

    # ── Навигация ──────────────────────────────────────────────────────────────
    def _show_login(self):
        for w in self._content.winfo_children():
            w.destroy()
        self._login_frame = LoginFrame(self._content, self)
        self._login_frame.pack(fill=tk.BOTH, expand=True)

    def _show_pos(self):
        for w in self._content.winfo_children():
            w.destroy()
        self._pos_frame = POSFrame(self._content, self, self.cashier)
        self._pos_frame.pack(fill=tk.BOTH, expand=True)

    def on_cashier_selected(self, cashier):
        self.cashier = cashier
        self.header_update()
        self._show_pos()
        logger.info("Вход кассира: %s", cashier["name"])

    def logout(self):
        self.cashier = None
        self.header_update()
        self._show_login()

    def open_settings(self):
        SettingsWindow(self, self)

    def refresh_goods_panel(self):
        if hasattr(self, "_pos_frame"):
            self._pos_frame.refresh_goods()

    # ── ККТ ────────────────────────────────────────────────────────────────────
    def _auto_connect(self):
        def _run():
            ok, msg = self.connect_kkm()
            def _upd():
                self.header_update()
                if hasattr(self, "_login_frame"):
                    self._login_frame.set_kkt_status(ok, msg)
            self.after(0, _upd)
        threading.Thread(target=_run, daemon=True).start()

    def connect_kkm(self):
        if self.kkm:
            try:
                self.kkm.disconnect()
            except Exception:
                pass
        self.kkm = KKMFacade(self.settings)
        ok, msg = self.kkm.connect()
        if ok:
            self.update_kkt_status()
            self.db.add_event("INFO", f"ККТ подключена: {msg}")
        else:
            self.db.add_event("WARN", f"ККТ: {msg}")
        return ok, msg

    def update_kkt_status(self):
        if self.kkm and self.kkm.is_connected():
            self.kkt_status = self.kkm.get_status()
        else:
            self.kkt_status = {}
        self.header_update()

    def header_update(self):
        if self.kkm and self.kkm.is_connected():
            self._h_kkt.config(text="● ККТ", fg="#A5D6A7")
            shift = self.kkt_status.get("shift_open")
            sno = self.kkt_status.get("shift_no","")
            self._h_shift.config(
                text=(f"Смена №{sno} открыта"
                      if shift else "Смена закрыта"))
        else:
            self._h_kkt.config(text="○ ККТ откл.", fg="#EF9A9A")
            self._h_shift.config(text="")
        self._h_cashier.config(
            text=f"👤 {self.cashier['name']}" if self.cashier else "")


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()