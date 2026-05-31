"""
PortfolioPanel — Portafolio + Órdenes de Caución
─────────────────────────────────────────────────
• Tarjetas de resumen: disponible ARS/USD, valuación total, P&L
• Tabla de posiciones con precio live del hub + P&L por activo
• Formulario de caución: colocar / tomar, plazo, monto, tasa TNA
• Preview de interés en tiempo real
• Historial de órdenes enviadas en la sesión
• Auto-refresh cada 30 s cuando el panel está activo
"""

import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import pyRofex

from config import VETA_ACCOUNT


# ── Constantes ────────────────────────────────────────────────────────────────

REFRESH_INTERVAL_MS = 30_000   # auto-refresh del portafolio en ms

# Instrumentos de caución {etiqueta UI: ticker VETA}
CAUCIONES_INSTRUMENTOS = {
    "Overnight / 1 día (CI)": "PESOS",
    "7 días":                 "PESOS7D",
    "30 días":                "PESOS30D",
}

PLAZO_DIAS = {
    "Overnight / 1 día (CI)": 1,
    "7 días":                 7,
    "30 días":                30,
}


# ── Helper de parsing numérico (formato argentino: . miles, , decimal) ────────

def _parse_ars(text: str) -> float:
    """
    Parsea un número en formato argentino.
      "1.000.000"    → 1000000.0
      "1.000.000,50" → 1000000.5
      "1000000.50"   → 1000000.5  (fallback inglés si no hay coma)
    """
    text = text.strip()
    if "," in text:
        # Formato argentino: puntos como miles, coma como decimal
        return float(text.replace(".", "").replace(",", "."))
    elif text.count(".") > 1:
        # Múltiples puntos → separadores de miles, sin decimal
        return float(text.replace(".", ""))
    else:
        # Número simple o con un solo punto (inglés)
        return float(text)


# ── Panel principal ───────────────────────────────────────────────────────────

class PortfolioPanel:
    """
    Panel de portafolio (cuenta, posiciones) y envío de órdenes de caución.
    Integrar en ArbitrajesWorkspaceApp como cualquier otro panel:

        self.portfolio_panel = PortfolioPanel(tab_portfolio, self.market_hub)
        # En _on_tab_changed:
        self.portfolio_panel.set_active(current_label == "Portafolio")
    """

    def __init__(self, parent, market_hub):
        self.parent     = parent
        self.root       = parent.winfo_toplevel()
        self.market_hub = market_hub
        self.active     = False
        self._after_id  = None
        self._loading   = False

        self.frame = ttk.Frame(parent, padding=10)
        self.frame.pack(fill=tk.BOTH, expand=True)
        self._build_ui()

    # ── Construcción de la UI ─────────────────────────────────────────────────

    def _build_ui(self):
        self._build_status_bar()
        self._build_summary_cards()
        self._build_positions_table()
        self._build_separator()
        self._build_order_form()
        self._build_order_history()

    def _build_status_bar(self):
        bar = ttk.Frame(self.frame)
        bar.pack(fill=tk.X, pady=(0, 8))

        self.status_var = tk.StringVar(value="Portafolio: abrí la pestaña para cargar")
        ttk.Label(bar, textvariable=self.status_var).pack(side=tk.LEFT)
        ttk.Button(
            bar, text="↻ Refrescar", command=self._refresh_async
        ).pack(side=tk.RIGHT)

    def _build_summary_cards(self):
        outer = ttk.LabelFrame(self.frame, text="Resumen de cuenta", padding=10)
        outer.pack(fill=tk.X, pady=(0, 10))

        # (key, título, valor por defecto)
        card_defs = [
            ("disp_ars",  "Disponible ARS",  "$ --"),
            ("disp_usd",  "Disponible USD",  "US$ --"),
            ("valuacion", "Valuación Total", "$ --"),
            ("pnl",       "P&L del día",     "--"),
        ]
        self._card_vars   = {}
        self._card_labels = {}

        for i, (key, title, default) in enumerate(card_defs):
            card = ttk.Frame(outer, relief="groove", padding=(14, 10))
            card.grid(row=0, column=i, padx=6, sticky="nsew")
            outer.columnconfigure(i, weight=1)

            ttk.Label(card, text=title, font=("Segoe UI", 9)).pack(anchor="center")
            var = tk.StringVar(value=default)
            lbl = ttk.Label(card, textvariable=var, font=("Segoe UI", 14, "bold"))
            lbl.pack(anchor="center")
            self._card_vars[key]   = var
            self._card_labels[key] = lbl

    def _build_positions_table(self):
        frame = ttk.LabelFrame(self.frame, text="Posiciones", padding=6)
        frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        cols = (
            "ticker", "descripcion", "cantidad",
            "precio_avg", "precio_actual", "variacion",
            "valor_total", "pnl", "pnl_pct",
        )
        self.pos_tree = ttk.Treeview(frame, columns=cols, show="headings", height=10)

        headers = [
            ("ticker",        "Ticker",       90,  tk.CENTER),
            ("descripcion",   "Descripción", 240,  tk.W),
            ("cantidad",      "Cantidad",     80,  tk.CENTER),
            ("precio_avg",    "P. Promedio", 110,  tk.CENTER),
            ("precio_actual", "P. Actual",   110,  tk.CENTER),
            ("variacion",     "Var. %",       80,  tk.CENTER),
            ("valor_total",   "Valor Total", 130,  tk.CENTER),
            ("pnl",           "P&L",         130,  tk.CENTER),
            ("pnl_pct",       "P&L %",        80,  tk.CENTER),
        ]
        for col, label, width, anchor in headers:
            self.pos_tree.heading(col, text=label)
            self.pos_tree.column(col, width=width, anchor=anchor)

        sb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.pos_tree.yview)
        self.pos_tree.configure(yscrollcommand=sb.set)
        self.pos_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.pos_tree.tag_configure("ganancia", foreground="#166534")
        self.pos_tree.tag_configure("perdida",  foreground="#991b1b")
        self.pos_tree.tag_configure("neutro",   foreground="gray")

    def _build_separator(self):
        ttk.Separator(self.frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    def _build_order_form(self):
        form = ttk.LabelFrame(self.frame, text="Enviar Orden de Caución", padding=10)
        form.pack(fill=tk.X, pady=(0, 6))

        # ── Fila de campos de entrada ─────────────────────────────────────────
        fields = ttk.Frame(form)
        fields.pack(fill=tk.X, pady=(0, 6))

        # Operación
        ttk.Label(fields, text="Operación:").pack(side=tk.LEFT, padx=(0, 4))
        self.side_var = tk.StringVar(value="Colocar (prestar $)")
        ttk.Combobox(
            fields, textvariable=self.side_var,
            values=["Colocar (prestar $)", "Tomar (pedir $)"],
            width=22, state="readonly",
        ).pack(side=tk.LEFT, padx=(0, 14))

        # Plazo
        ttk.Label(fields, text="Plazo:").pack(side=tk.LEFT, padx=(0, 4))
        self.plazo_var = tk.StringVar(value=list(CAUCIONES_INSTRUMENTOS.keys())[0])
        ttk.Combobox(
            fields, textvariable=self.plazo_var,
            values=list(CAUCIONES_INSTRUMENTOS.keys()),
            width=24, state="readonly",
        ).pack(side=tk.LEFT, padx=(0, 14))

        # Monto ARS
        ttk.Label(fields, text="Monto ARS:").pack(side=tk.LEFT, padx=(0, 4))
        self.monto_var = tk.StringVar()
        ttk.Entry(fields, textvariable=self.monto_var, width=14).pack(
            side=tk.LEFT, padx=(0, 14)
        )

        # Tasa TNA %
        ttk.Label(fields, text="Tasa TNA %:").pack(side=tk.LEFT, padx=(0, 4))
        self.tasa_var = tk.StringVar()
        ttk.Entry(fields, textvariable=self.tasa_var, width=10).pack(
            side=tk.LEFT, padx=(0, 14)
        )

        # ── Fila de preview + botón ────────────────────────────────────────────
        action = ttk.Frame(form)
        action.pack(fill=tk.X)

        self.preview_var = tk.StringVar(value="Completá monto y tasa para ver el interés estimado.")
        ttk.Label(
            action, textvariable=self.preview_var,
            font=("Segoe UI", 9, "italic"), foreground="#6b7280",
        ).pack(side=tk.LEFT)

        self.send_btn = ttk.Button(
            action, text="  Enviar Orden  ", command=self._confirm_and_send
        )
        self.send_btn.pack(side=tk.RIGHT)

        self.order_result_var = tk.StringVar()
        ttk.Label(action, textvariable=self.order_result_var).pack(
            side=tk.RIGHT, padx=(0, 10)
        )

        # Actualizar preview en tiempo real
        for var in (self.monto_var, self.tasa_var, self.plazo_var):
            var.trace_add("write", self._update_preview)

    def _build_order_history(self):
        hist = ttk.LabelFrame(
            self.frame, text="Historial de órdenes (sesión actual)", padding=6
        )
        hist.pack(fill=tk.X, pady=(0, 4))

        cols = ("hora", "operacion", "instrumento", "monto", "tasa", "resultado")
        self.hist_tree = ttk.Treeview(
            hist, columns=cols, show="headings", height=4
        )
        headers = [
            ("hora",        "Hora",         70,  tk.CENTER),
            ("operacion",   "Operación",   135,  tk.CENTER),
            ("instrumento", "Instrumento",  90,  tk.CENTER),
            ("monto",       "Monto",       120,  tk.CENTER),
            ("tasa",        "Tasa TNA",     80,  tk.CENTER),
            ("resultado",   "Resultado",   240,  tk.W),
        ]
        for col, label, width, anchor in headers:
            self.hist_tree.heading(col, text=label)
            self.hist_tree.column(col, width=width, anchor=anchor)

        self.hist_tree.pack(fill=tk.X)
        self.hist_tree.tag_configure("ok",    foreground="#166534")
        self.hist_tree.tag_configure("error", foreground="#991b1b")

    # ── Preview de interés ────────────────────────────────────────────────────

    def _update_preview(self, *_):
        try:
            monto = _parse_ars(self.monto_var.get())
            tasa  = float(self.tasa_var.get().replace(",", "."))
            dias  = PLAZO_DIAS[self.plazo_var.get()]
            if monto <= 0 or tasa <= 0:
                raise ValueError
            interes = monto * (tasa / 100) * (dias / 365)
            total   = monto + interes
            self.preview_var.set(
                f"Interés estimado: $ {interes:,.2f}   ·   "
                f"Total a {'cobrar' if 'Colocar' in self.side_var.get() else 'pagar'}: "
                f"$ {total:,.2f}"
            )
        except Exception:
            self.preview_var.set("Completá monto y tasa para ver el interés estimado.")

    # ── Envío de orden ────────────────────────────────────────────────────────

    def _confirm_and_send(self):
        try:
            monto = _parse_ars(self.monto_var.get())
            tasa  = float(self.tasa_var.get().replace(",", "."))
        except (ValueError, Exception):
            messagebox.showerror("Datos inválidos", "Ingresá monto y tasa como números.")
            return

        if monto <= 0:
            messagebox.showerror("Datos inválidos", "El monto debe ser mayor a cero.")
            return
        if tasa <= 0:
            messagebox.showerror("Datos inválidos", "La tasa debe ser mayor a cero.")
            return

        plazo_label = self.plazo_var.get()
        ticker      = CAUCIONES_INSTRUMENTOS[plazo_label]
        dias        = PLAZO_DIAS[plazo_label]
        operacion   = self.side_var.get()
        side        = pyRofex.Side.BUY if "Colocar" in operacion else pyRofex.Side.SELL
        interes     = monto * (tasa / 100) * (dias / 365)

        msg = (
            f"Confirmar orden:\n\n"
            f"  Operación:     {operacion}\n"
            f"  Instrumento:   {ticker}\n"
            f"  Plazo:         {plazo_label}\n"
            f"  Monto ARS:     $ {monto:,.2f}\n"
            f"  Tasa TNA:      {tasa:.2f}%\n"
            f"  Interés est.:  $ {interes:,.2f}\n\n"
            f"¿Confirmar el envío?"
        )
        if not messagebox.askyesno("Confirmar Orden", msg, icon="warning"):
            return

        self.send_btn.config(state="disabled")
        self.order_result_var.set("Enviando...")

        threading.Thread(
            target=self._send_order_thread,
            args=(ticker, side, monto, tasa, operacion, plazo_label),
            daemon=True,
        ).start()

    def _send_order_thread(self, ticker, side, monto, tasa, operacion, plazo_label):
        """Envía la orden en un thread separado para no bloquear la UI."""
        # Para cauciones en VETA el settlement siempre es CI
        symbol = f"MERV - XMEV - {ticker} - CI"
        try:
            response = pyRofex.send_order(
                ticker     = symbol,
                side       = side,
                size       = monto,               # nominal en ARS
                price      = tasa,                # TNA como precio
                order_type = pyRofex.OrderType.LIMIT,
                account    = VETA_ACCOUNT,
                environment= pyRofex.Environment.LIVE,
            )
            ok = response.get("status") == "OK"
            order_id = (
                response.get("order", {}).get("clientId")
                or response.get("order", {}).get("orderId")
                or "?"
            )
            result = (
                f"OK — orden #{order_id}"
                if ok
                else f"Error: {response.get('description', str(response))}"
            )
        except Exception as exc:
            ok     = False
            result = str(exc)

        self.root.after(
            0, self._on_order_done,
            ok, result, operacion, ticker, monto, tasa
        )

    def _on_order_done(self, ok, message, operacion, ticker, monto, tasa):
        self.send_btn.config(state="normal")
        self.order_result_var.set(message)

        # Agregar al historial (insertar al principio)
        self.hist_tree.insert(
            "", 0,
            values=(
                datetime.now().strftime("%H:%M:%S"),
                operacion[:22],
                ticker,
                f"$ {monto:,.0f}",
                f"{tasa:.2f}%",
                message,
            ),
            tags=("ok" if ok else "error",),
        )

        if not ok:
            messagebox.showerror("Error al enviar orden", message)
        else:
            # Refrescar portafolio para reflejar la operación
            self.root.after(1500, self._refresh_async)

    # ── Obtención y pintado del portafolio ────────────────────────────────────

    def _refresh_async(self):
        if self._loading:
            return
        if not self.market_hub.api_ready:
            self.status_var.set("VETA no inicializado — esperando conexión...")
            return
        self._loading = True
        self.status_var.set("Actualizando portafolio...")
        threading.Thread(target=self._fetch_account, daemon=True).start()

    def _fetch_account(self):
        try:
            report = pyRofex.get_account_report(
                account    = VETA_ACCOUNT,
                environment= pyRofex.Environment.LIVE,
            )
            self.root.after(0, self._populate_from_report, report)
        except Exception as exc:
            self.root.after(0, self._show_fetch_error, str(exc))
        finally:
            self._loading = False

    def _populate_from_report(self, report):
        """Parsea la respuesta de VETA y actualiza toda la UI."""
        if report.get("status") != "OK":
            desc = report.get("description", str(report))
            self.status_var.set(f"Error VETA: {desc}")
            return

        account_data = report.get("accountData", {})

        # ── Liquidez ──────────────────────────────────────────────────────────
        disp_ars = self._sf(
            account_data.get("availableCash")
            or account_data.get("cash")
            or account_data.get("disponiblePesos")
            or 0
        )
        disp_usd = self._sf(
            account_data.get("availableCashUSD")
            or account_data.get("cashUSD")
            or account_data.get("disponibleDolares")
            or 0
        )
        self._card_vars["disp_ars"].set(f"$ {disp_ars:,.2f}")
        self._card_vars["disp_usd"].set(f"US$ {disp_usd:,.2f}")

        # ── Posiciones ────────────────────────────────────────────────────────
        raw_positions = account_data.get("positions", [])
        # Algunos brokers devuelven dict {ticker: {...}} en lugar de lista
        if isinstance(raw_positions, dict):
            raw_positions = list(raw_positions.values())

        for iid in self.pos_tree.get_children():
            self.pos_tree.delete(iid)

        total_valor = disp_ars   # valuación total = efectivo + activos
        total_pnl   = 0.0
        n_posiciones = 0

        for pos in (raw_positions or []):
            if not isinstance(pos, dict):
                continue

            ticker      = self._ticker_from_pos(pos)
            descripcion = (
                pos.get("description") or pos.get("name")
                or pos.get("descripcion") or ticker
            )
            qty         = self._sf(pos.get("size") or pos.get("quantity") or pos.get("cantidad"))
            costo_avg   = self._sf(pos.get("avgCost") or pos.get("averagePrice") or pos.get("precioCompra"))
            market_val  = self._sf(pos.get("marketValue") or pos.get("value") or pos.get("valorMercado"))
            variation   = self._sf(pos.get("dailyVariation") or pos.get("variation") or pos.get("variacion"))

            # Precio actual: live del hub tiene prioridad sobre el campo de la API
            live_price    = self.market_hub.get_price(ticker)
            precio_actual = live_price or self._sf(
                pos.get("lastPrice") or pos.get("marketPrice") or pos.get("precio") or costo_avg
            )

            # P&L
            if qty and costo_avg and precio_actual:
                valor_actual = precio_actual * qty
                pnl          = (precio_actual - costo_avg) * qty
                pnl_pct      = ((precio_actual / costo_avg) - 1) * 100
            elif market_val:
                valor_actual = market_val
                pnl          = market_val - (costo_avg * qty) if (costo_avg and qty) else 0
                pnl_pct      = (pnl / (costo_avg * qty) * 100) if (costo_avg and qty) else 0
            else:
                valor_actual = pnl = pnl_pct = 0.0

            total_valor += valor_actual
            total_pnl   += pnl
            n_posiciones += 1

            tag = "ganancia" if pnl > 0.01 else ("perdida" if pnl < -0.01 else "neutro")
            self.pos_tree.insert("", tk.END, values=(
                ticker,
                descripcion,
                f"{qty:,.0f}"            if qty          else "--",
                f"$ {costo_avg:,.2f}"    if costo_avg    else "--",
                f"$ {precio_actual:,.2f}"if precio_actual else "--",
                f"{variation:+.2f}%"     if variation    else "--",
                f"$ {valor_actual:,.2f}" if valor_actual  else "--",
                f"$ {pnl:+,.2f}"         if pnl          else "--",
                f"{pnl_pct:+.2f}%"       if pnl_pct      else "--",
            ), tags=(tag,))

        # Actualizar tarjetas
        self._card_vars["valuacion"].set(f"$ {total_valor:,.2f}")
        pnl_txt = f"$ {total_pnl:+,.2f}"
        self._card_vars["pnl"].set(pnl_txt)
        self._card_labels["pnl"].configure(
            foreground="#166534" if total_pnl >= 0 else "#991b1b"
        )

        now = datetime.now().strftime("%H:%M:%S")
        self.status_var.set(
            f"Portafolio actualizado — {n_posiciones} posición/es — {now}"
        )

    def _show_fetch_error(self, error):
        self.status_var.set(f"Error obteniendo portafolio: {error}")

    # ── Utilidades ────────────────────────────────────────────────────────────

    def _ticker_from_pos(self, pos: dict) -> str:
        """Extrae el ticker de distintos formatos que puede devolver VETA."""
        symbol = (
            pos.get("symbol")
            or pos.get("ticker")
            or (pos.get("instrumentId") or {}).get("symbol", "")
        )
        if " - " in str(symbol):
            parts = str(symbol).split(" - ")
            return parts[2].strip().upper() if len(parts) >= 3 else str(symbol).strip().upper()
        return str(symbol).strip().upper()

    @staticmethod
    def _sf(value, default: float = 0.0) -> float:
        """safe_float: convierte value a float, retorna default si falla."""
        try:
            return float(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    # ── Ciclo de auto-refresh ─────────────────────────────────────────────────

    def _schedule_next(self):
        if self.active:
            self._after_id = self.root.after(REFRESH_INTERVAL_MS, self._auto_tick)

    def _auto_tick(self):
        if not self.active:
            return
        self._refresh_async()
        self._schedule_next()

    def set_active(self, active: bool):
        """Activar / desactivar el panel (llamar cuando el tab se muestra / oculta)."""
        self.active = active
        if active:
            if self._after_id:
                self.root.after_cancel(self._after_id)
            self._refresh_async()
            self._schedule_next()
        else:
            if self._after_id:
                self.root.after_cancel(self._after_id)
                self._after_id = None
            self.status_var.set("Portafolio en espera — abrí la pestaña para cargar")