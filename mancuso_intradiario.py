"""
mancuso_intradiario.py
───────────────────────
Versión intradiaria de la predicción Mancuso integrada con LiveMarketHub.

Arquitectura (conexión única):
• Usa LiveMarketHub.register_consumer con on_raw_data para recibir ticks
  enriquecidos {Hora, Precio, Volumen, Bid, Ask} directamente del WS compartido.
• NO abre WebSocket propio — reutiliza la conexión ya establecida por el hub.
• agregar_velas() → OHLC real (open/close = primero/último; high/low = max/min)
  con volumen sumado y spread promedio por vela.
• Throttle de redibujado cada 1 segundo (flag _dirty).
• Embebible (standalone=False) dentro de ArbitrajesWorkspaceApp.
"""

import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk, messagebox
from datetime import datetime, date
from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import mplcursors

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# ============================================================
# CÁLCULOS MANCUSO (igual que el original, sobre velas de 1 min)
# ============================================================

def calcular_bandas(df: pd.DataFrame) -> pd.DataFrame:
    """
    Recibe un DataFrame con columnas:
      Hora, Apertura, Máximo, Mínimo, Cierre, Ticks (proxy de volumen)
    Devuelve el mismo DataFrame con las columnas de bandas agregadas.
    """
    df = df.copy()

    df["Variación %"] = df["Cierre"].pct_change() * 100

    # Ventana de 10 velas (en lugar de 10 días)
    df["10t max"] = df["Máximo"].rolling(10).mean()
    df["10t min"] = df["Mínimo"].rolling(10).mean()

    df["De max"] = df["Máximo"] - df["Mínimo"].shift(1)
    df["De min"] = df["Máximo"].shift(1) - df["Mínimo"]

    media6 = []
    for i in range(len(df)):
        if i < 2:
            media6.append(None)
        else:
            vals = pd.concat([
                df["De max"].iloc[i - 2: i + 1],
                df["De min"].iloc[i - 2: i + 1],
            ])
            media6.append(vals.mean())

    df["Media-6"]      = media6
    df["Band sup"]     = df["10t max"] + (df["Media-6"] * 2)
    df["Band inf"]     = df["10t min"] - (df["Media-6"] * 2)
    df["Media bandas"] = (df["Band sup"] + df["Band inf"]) / 2

    return df


def agregar_velas(ticks: list, freq_min: int = 1) -> pd.DataFrame:
    """
    Convierte una lista de dicts enriquecidos en velas OHLC reales.

    Cada tick tiene: {Hora, Precio, Volumen, Bid, Ask}
    - OHLC se construye con el max/min de todos los precios dentro del período
    - Volumen = suma de volúmenes operados en la vela
    - Ticks   = cantidad de mensajes recibidos (actividad)
    - Spread  = promedio del spread bid/ask en la vela
    """
    if not ticks:
        return pd.DataFrame()

    df_raw = pd.DataFrame(ticks)
    df_raw = df_raw.set_index("Hora").sort_index()

    rule = f"{freq_min}min"

    # OHLC real: open/close = primer/último precio; high/low = max/min del período
    grouped = df_raw["Precio"].resample(rule)
    velas = pd.DataFrame({
        "Apertura": grouped.first(),
        "Máximo":   grouped.max(),
        "Mínimo":   grouped.min(),
        "Cierre":   grouped.last(),
        "Ticks":    grouped.count(),
    })

    # Volumen: suma de los volúmenes operados (si vinieron con el tick)
    if "Volumen" in df_raw.columns:
        velas["Volumen"] = df_raw["Volumen"].resample(rule).sum()
    else:
        velas["Volumen"] = 0

    # Spread promedio bid/ask como indicador de liquidez
    if "Bid" in df_raw.columns and "Ask" in df_raw.columns:
        spread = (df_raw["Ask"] - df_raw["Bid"]).clip(lower=0)
        velas["Spread"] = spread.resample(rule).mean()

    velas = velas.dropna(subset=["Cierre"])
    velas.index.name = "Hora"
    velas = velas.reset_index()

    return calcular_bandas(velas)


# ============================================================
# APP
# ============================================================

class IntradiarioApp:
    """
    Panel de trading intradiario con bandas Mancuso en tiempo real.

    Parámetros
    ----------
    parent      : widget tk padre
    market_hub  : instancia de LiveMarketHub (None si standalone=True)
    standalone  : True → crea su propio LiveMarketHub y ventana raíz
    freq_min    : tamaño de vela en minutos (default 1)
    """

    CONSUMER_NAME = "intradiario_mancuso"

    def __init__(self, parent, market_hub=None, standalone=True, freq_min=1):

        self.parent     = parent
        self.freq_min   = freq_min
        self.standalone = standalone

        # Datos acumulados en memoria
        self._ticks: list[dict] = []      # ticks enriquecidos
        self._ticker_activo: str | None = None

        # Thread-safety para _ticks
        # (on_raw_data se despacha desde _flush_ui en hilo Tk, pero por
        #  seguridad mantenemos el lock por si cambia el dispatcher)
        self._ticks_lock = threading.Lock()

        # Throttle de redibujado
        self._dirty    = False
        self._redraw_ms = 1000

        # Referencias a figuras activas (para cerrarlas antes de redibujar)
        self._fig1 = None
        self._fig2 = None

        # ── Market Hub (solo para status/reconexión) ─────────────
        if standalone:
            from live_market import LiveMarketHub
            root = parent if isinstance(parent, tk.Tk) else parent.winfo_toplevel()
            self.market_hub = LiveMarketHub(root)
        else:
            self.market_hub = market_hub

        # ── UI ──────────────────────────────────────────────────
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True)
        self._build_ui()

        # Arrancar loop de redibujado
        self._schedule_redraw()

    # ============================================================
    # UI
    # ============================================================

    def _build_ui(self):

        # ── Barra superior ──────────────────────────────────────
        top = ttk.Frame(self.frame)
        top.pack(fill=tk.X, padx=10, pady=8)

        ttk.Label(top, text="Ticker:").pack(side=tk.LEFT)
        self.entry = ttk.Entry(top, width=14)
        self.entry.pack(side=tk.LEFT, padx=4)
        self.entry.insert(0, "GGAL")
        self.entry.bind("<Return>", lambda _: self._suscribir())

        ttk.Label(top, text="Tipo:").pack(side=tk.LEFT, padx=(10, 2))
        self.combo_tipo = ttk.Combobox(
            top, values=["ACCIONES", "CEDEARS"], state="readonly", width=10
        )
        self.combo_tipo.set("ACCIONES")
        self.combo_tipo.pack(side=tk.LEFT, padx=4)

        ttk.Label(top, text="Vela (min):").pack(side=tk.LEFT, padx=(10, 2))
        self.spin_freq = ttk.Spinbox(top, from_=1, to=60, increment=1, width=5)
        self.spin_freq.set(self.freq_min)
        self.spin_freq.pack(side=tk.LEFT, padx=4)

        style = ttk.Style()
        style.configure("Subscribe.TButton", foreground="green",    font=("Arial", 9, "bold"))
        style.configure("Clear.TButton",     foreground="gray",     font=("Arial", 9))
        style.configure("Excel.TButton",     foreground="darkgreen",font=("Arial", 9, "bold"))

        ttk.Button(
            top, text="▶  Suscribir", style="Subscribe.TButton",
            command=self._suscribir
        ).pack(side=tk.LEFT, padx=5)

        ttk.Button(
            top, text="✕  Limpiar", style="Clear.TButton",
            command=self._limpiar
        ).pack(side=tk.LEFT, padx=3)

        ttk.Button(
            top, text="Exportar Excel", style="Excel.TButton",
            command=self._exportar_excel
        ).pack(side=tk.LEFT, padx=5)

        ttk.Button(
            top, text="⟳  Reconectar",
            command=self.market_hub.reconnect_async
        ).pack(side=tk.LEFT, padx=3)

        # Indicador en tiempo real
        self.lbl_precio = ttk.Label(
            top, text="--", font=("Consolas", 14, "bold"), foreground="#1a6fc4"
        )
        self.lbl_precio.pack(side=tk.LEFT, padx=20)

        self.lbl_estado = ttk.Label(
            top, text="Sin suscripción", foreground="gray", font=("Arial", 9)
        )
        self.lbl_estado.pack(side=tk.LEFT, padx=5)

        # ── Tabla ───────────────────────────────────────────────
        frame_table = ttk.Frame(self.frame)
        frame_table.pack(fill=tk.X, padx=10, pady=4)

        self.tree = ttk.Treeview(frame_table, height=5)
        sy = ttk.Scrollbar(frame_table, orient="vertical",   command=self.tree.yview)
        sx = ttk.Scrollbar(frame_table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sy.pack(side=tk.RIGHT,  fill=tk.Y)
        sx.pack(side=tk.BOTTOM, fill=tk.X)

        # ── Gráficos ────────────────────────────────────────────
        self.frame_graficos = ttk.Frame(self.frame)
        self.frame_graficos.pack(fill=tk.BOTH, expand=True, padx=10, pady=3)

    # ============================================================
    # SUSCRIPCIÓN
    # ============================================================

    def _suscribir(self):
        nuevo = self.entry.get().upper().strip()
        if not nuevo:
            return

        # Si cambia de ticker, limpiar acumulados
        if nuevo != self._ticker_activo:
            with self._ticks_lock:
                self._ticks.clear()
            self._limpiar_graficos()
            self._limpiar_tabla()

        self._ticker_activo = nuevo
        self.freq_min = int(float(self.spin_freq.get()))

        # Registrar (o actualizar) consumer en el hub compartido.
        # on_raw_data recibe ticks enriquecidos desde _flush_ui (hilo Tk).
        # on_price actualiza el label de precio en tiempo real.
        self.market_hub.register_consumer(
            self.CONSUMER_NAME,
            on_price=self._on_precio_simple,
            on_raw_data=self._on_raw_tick,
            on_status=self._on_status,
            tickers=[nuevo],
        )

        self.lbl_estado.config(
            text=f"Suscripto a {nuevo} vía hub compartido — esperando ticks…",
            foreground="orange",
        )

    # ── Callbacks del hub ───────────────────────────────────────

    def _on_precio_simple(self, ticker: str, precio: float):
        """Actualiza el label de precio en tiempo real (hilo Tk)."""
        if ticker == self._ticker_activo:
            self.lbl_precio.config(text=f"{ticker}  ${precio:,.2f}")

    def _on_raw_tick(self, ticker: str, tick: dict):
        """
        Recibe ticks enriquecidos desde LiveMarketHub._flush_ui (hilo Tk).
        Acumula y activa el flag de redibujado.
        tick = {Hora, Precio, Volumen, Bid, Ask}
        """
        if ticker != self._ticker_activo:
            return
        with self._ticks_lock:
            self._ticks.append(tick)
        self._dirty = True

    def _limpiar(self):
        with self._ticks_lock:
            self._ticks.clear()
        self._limpiar_graficos()
        self._limpiar_tabla()
        self.lbl_precio.config(text="--")
        self.lbl_estado.config(text="Datos limpiados", foreground="gray")

    # ============================================================
    # CALLBACKS DEL MARKET HUB
    # ============================================================

    def _on_status(self, mensaje: str):
        self.lbl_estado.config(text=mensaje, foreground="steelblue")

    # ============================================================
    # LOOP DE REDIBUJADO (throttled)
    # ============================================================

    def _schedule_redraw(self):
        try:
            self.frame.after(self._redraw_ms, self._tick_redraw)
        except RuntimeError:
            pass

    def _tick_redraw(self):
        with self._ticks_lock:
            ticks_snapshot = list(self._ticks)
        if self._dirty and len(ticks_snapshot) >= 3:
            self._dirty = False
            self.freq_min = int(float(self.spin_freq.get()))
            df = agregar_velas(ticks_snapshot, self.freq_min)
            if not df.empty:
                self._cargar_tabla(df)
                self._mostrar_graficos(df)
                ahora = datetime.now().strftime("%H:%M:%S")
                ticks_n = len(self._ticks)
                velas_n = len(df)
                self.lbl_estado.config(
                    text=(
                        f"✔  {self._ticker_activo}  |  "
                        f"{ticks_n} ticks  |  {velas_n} velas de {self.freq_min} min  |  "
                        f"últ. {ahora}"
                    ),
                    foreground="green",
                )
        self._schedule_redraw()

    # ============================================================
    # TABLA
    # ============================================================

    COLS_TABLA = [
        "Hora", "Apertura", "Máximo", "Mínimo", "Cierre",
        "Volumen", "Ticks", "Spread",
        "Variación %", "Band sup", "Band inf", "Media bandas",
    ]

    def _cargar_tabla(self, df: pd.DataFrame):
        cols = [c for c in self.COLS_TABLA if c in df.columns]
        df_show = df[cols].iloc[::-1]

        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = cols
        self.tree["show"]    = "headings"

        anchos = {"Hora": 90, "Ticks": 60}
        for col in cols:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=anchos.get(col, 90), anchor="center")

        for _, row in df_show.iterrows():
            vals = []
            for v in row:
                if isinstance(v, pd.Timestamp):
                    vals.append(v.strftime("%H:%M"))
                elif isinstance(v, float):
                    vals.append(f"{v:,.2f}")
                elif isinstance(v, int):
                    vals.append(str(v))
                else:
                    vals.append("" if v is None else str(v))
            self.tree.insert("", "end", values=vals)

    def _limpiar_tabla(self):
        self.tree.delete(*self.tree.get_children())

    # ============================================================
    # GRÁFICOS
    # ============================================================

    def _limpiar_graficos(self):
        # Cerrar figuras matplotlib para liberar memoria antes de destruir widgets
        if self._fig1 is not None:
            plt.close(self._fig1)
            self._fig1 = None
        if self._fig2 is not None:
            plt.close(self._fig2)
            self._fig2 = None
        for w in self.frame_graficos.winfo_children():
            w.destroy()

    def _mostrar_graficos(self, df: pd.DataFrame):
        self._limpiar_graficos()

        # ── Gráfico de precio ────────────────────────────────
        fig1, ax1 = plt.subplots(figsize=(15, 5))
        self._fig1 = fig1

        # Convertir columnas de bandas a float (pueden tener None en las primeras velas)
        cierre      = pd.to_numeric(df["Cierre"],       errors="coerce")
        b_sup       = pd.to_numeric(df["Band sup"],     errors="coerce")
        b_inf       = pd.to_numeric(df["Band inf"],     errors="coerce")
        media_b     = pd.to_numeric(df["Media bandas"], errors="coerce")

        ax1.plot(df["Hora"], cierre,  linewidth=1.5, label="Precio cierre")
        ax1.plot(df["Hora"], b_sup,   linewidth=1.2, linestyle="--", label="Band sup",    color="orange")
        ax1.plot(df["Hora"], b_inf,   linewidth=1.2, linestyle="--", label="Band inf",    color="green")
        ax1.plot(df["Hora"], media_b, linewidth=1.8, label="Media bandas", color="red")

        # Sombrear zona entre bandas (usa las variables ya convertidas)
        ax1.fill_between(
            df["Hora"], b_sup, b_inf,
            alpha=0.06, color="steelblue",
        )

        # Último precio
        ul = df.iloc[-1]
        ax1.scatter(ul["Hora"], ul["Cierre"], color="red", zorder=5, s=45)
        ax1.annotate(
            f'  ${ul["Cierre"]:,.2f}',
            xy=(ul["Hora"], ul["Cierre"]),
            fontsize=9, color="red", va="center",
        )

        ax1.set_title(
            f"{self._ticker_activo} — Intradiario  |  "
            f"Velas {self.freq_min} min  |  {date.today():%d/%m/%Y}",
            fontsize=12, pad=10,
        )

        # Eje X: hora HH:MM, tick cada `freq_min` minutos
        ax1.xaxis.set_major_locator(mdates.MinuteLocator(interval=max(self.freq_min, 5)))
        ax1.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        plt.setp(ax1.get_xticklabels(), rotation=45, ha="right")

        ax1.grid(True, linestyle="--", alpha=0.4)
        ax1.legend(loc="upper left", fontsize=10)
        ax1.margins(x=0.01)
        fig1.tight_layout()

        # Tooltip precio
        cursor1 = mplcursors.cursor(
            [l for l in ax1.lines if l.get_label() != "_nolegend_"],
            hover=True,
        )
        @cursor1.connect("add")
        def _tip_precio(sel):
            xv = mdates.num2date(sel.target[0])
            yv = sel.target[1]
            sel.annotation.set_text(
                f"{sel.artist.get_label()}\n{xv.strftime('%H:%M')}\n${yv:,.2f}"
            )
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.88)

        canvas1 = FigureCanvasTkAgg(fig1, master=self.frame_graficos)
        canvas1.draw()
        canvas1.get_tk_widget().pack(fill=tk.BOTH, expand=True, pady=4)

        # ── Gráfico de ticks / actividad ─────────────────────
        fig2, ax2 = plt.subplots(figsize=(15, 2))
        self._fig2 = fig2

        ax2.plot(df["Hora"], df["Ticks"], linewidth=0.8, color="#1f77b4")
        ax2.fill_between(df["Hora"], df["Ticks"], alpha=0.35, color="#1f77b4")

        ax2.set_title(
            f"{self._ticker_activo} — Actividad (ticks / vela)",
            fontsize=11, pad=8,
        )

        ax2.xaxis.set_major_locator(mdates.MinuteLocator(interval=max(self.freq_min, 5)))
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        plt.setp(ax2.get_xticklabels(), rotation=45, ha="right")

        ax2.yaxis.set_major_formatter(
            plt.FuncFormatter(lambda x, _: f"{int(x)}")
        )

        ax2.grid(True, linestyle="--", alpha=0.4)
        ax2.margins(x=0.01)
        fig2.tight_layout()

        # Tooltip actividad
        cursor2 = mplcursors.cursor(ax2.lines, hover=True)
        @cursor2.connect("add")
        def _tip_ticks(sel):
            xv = mdates.num2date(sel.target[0])
            yv = int(sel.target[1])
            sel.annotation.set_text(f"Ticks\n{xv.strftime('%H:%M')}\n{yv}")
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.88)

        canvas2 = FigureCanvasTkAgg(fig2, master=self.frame_graficos)
        canvas2.draw()
        canvas2.get_tk_widget().pack(fill=tk.BOTH, expand=True, pady=4)

    # ============================================================
    # EXPORTAR EXCEL
    # ============================================================

    def _exportar_excel(self):
        if not self._ticks:
            messagebox.showwarning("Atención", "No hay datos acumulados aún.")
            return
        try:
            df = agregar_velas(self._ticks, self.freq_min)
            archivo = filedialog.asksaveasfilename(
                defaultextension=".xlsx",
                initialfile=f"{self._ticker_activo}_intradiario_{date.today()}.xlsx",
                filetypes=[("Excel files", "*.xlsx")],
            )
            if archivo:
                df.to_excel(archivo, index=False)
                messagebox.showinfo("Exportación", "Excel exportado correctamente.")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    # ============================================================
    # CLEANUP (para uso embebido)
    # ============================================================

    def cleanup(self):
        """Desregistra del hub. El WS compartido lo cierra el hub al terminar."""
        self.market_hub.unregister_consumer(self.CONSUMER_NAME)


# ============================================================
# MAIN — uso standalone
# ============================================================

if __name__ == "__main__":
    from live_market import LiveMarketHub

    root = tk.Tk()
    root.title("Intradiario Mancuso — VETA")
    root.geometry("1700x960")

    hub = LiveMarketHub(root)
    app = IntradiarioApp(root, market_hub=hub, standalone=False)

    def on_close():
        app.cleanup()
        hub.close()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()