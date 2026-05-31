import sys
import tkinter as tk
from tkinter import filedialog
from tkinter import ttk, messagebox
from datetime import datetime
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import yfinance as yf
import mplcursors

# ============================================
# OBTENER DATOS
# ============================================

def obtener_datos(ticker, mercado):
    """
    mercado: "Argentina" agrega sufijo .BA al ticker (Bolsa de Buenos Aires)
             "USA / CEDEAR" usa el ticker tal cual
    """

    # Armar el símbolo para yfinance
    if mercado == "Argentina":
        simbolo = ticker + ".BA"
    else:
        simbolo = ticker

    # Descarga históricos desde yfinance.
    # Usamos Ticker.history() en lugar de yf.download() porque maneja mejor
    # el dato del día actual (que download() a veces devuelve como NaN).
    ticker_obj = yf.Ticker(simbolo)
    raw = ticker_obj.history(
        start=datetime(2025, 1, 1),
        end=datetime.today(),
        auto_adjust=True,
    )

    if raw.empty:
        raise ValueError(
            f"No se encontraron datos para '{simbolo}'.\n"
            "Verificá el ticker o el mercado seleccionado."
        )

    # Renombrar columnas al español
    df = raw[["Open", "High", "Low", "Close", "Volume"]].copy()
    df.columns = ["Apertura", "Máximo", "Mínimo", "Cierre", "Volumen"]
    df.index.name = "Fecha"
    df = df.reset_index()

    # Asegurar que Fecha sea datetime sin timezone
    df["Fecha"] = pd.to_datetime(df["Fecha"]).dt.tz_localize(None)

    # Descartar filas genuinamente vacías (feriados con datos corruptos, etc.)
    df = df.dropna(subset=["Cierre"]).reset_index(drop=True)

    # Ordenar cronológicamente
    df = df.sort_values("Fecha").reset_index(drop=True)

    # ============================================
    # CALCULOS (idénticos al original)
    # ============================================

    # Variación %
    df["Variación %"] = df["Cierre"].pct_change() * 100

    # 10d max / 10d min  (media móvil de 10 ruedas sobre máximos/mínimos)
    df["10d max"] = df["Máximo"].rolling(10).mean()
    df["10d min"] = df["Mínimo"].rolling(10).mean()

    # De max  = Máximo(t) - Mínimo(t-1)
    df["De max"] = df["Máximo"] - df["Mínimo"].shift(1)

    # De min  = Máximo(t-1) - Mínimo(t)
    df["De min"] = df["Máximo"].shift(1) - df["Mínimo"]

    # ============================================
    # MEDIA-6  =AVERAGE(J{i-2}:K{i})  sobre De max / De min
    # ============================================
    media6 = []

    for i in range(len(df)):
        if i < 2:
            media6.append(None)
        else:
            ultimos_de_max = df["De max"].iloc[i - 2 : i + 1]
            ultimos_de_min = df["De min"].iloc[i - 2 : i + 1]
            valores = pd.concat([ultimos_de_max, ultimos_de_min])
            media6.append(valores.mean())

    df["Media-6"] = media6

    # ============================================
    # BANDAS
    # ============================================
    df["Band sup"]     = df["10d max"] + (df["Media-6"] * 2)
    df["Band inf"]     = df["10d min"] - (df["Media-6"] * 2)
    df["Media bandas"] = (df["Band sup"] + df["Band inf"]) / 2

    return df


# ============================================
# APP
# ============================================

class App:

    def __init__(self, parent, market_hub=None, standalone=True):
        self.parent = parent
        self.market_hub = market_hub
        self.standalone = standalone
        self.root = parent if standalone else parent.winfo_toplevel()
        self.consumer_name = f"mancuso:{id(self)}"
        # ── Market Hub (solo para status/reconexión) ─────────────
        if standalone:
            from live_market import LiveMarketHub
            root = parent if isinstance(parent, tk.Tk) else parent.winfo_toplevel()
            self.market_hub = LiveMarketHub(root)
        else:
            self.market_hub = market_hub

        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True)
        self._build_ui()


    def _build_ui(self):
        # ====================================
        # TOP
        # ====================================

        frame_top = ttk.Frame(self.frame)
        frame_top.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(frame_top, text="Ticker:").pack(side="left")

        self.entry = ttk.Entry(frame_top, width=20)
        self.entry.pack(side="left", padx=5)
        self.entry.insert(0, "GGAL")
        self.entry.bind("<Return>", lambda event: self.buscar())

        # Selector de mercado
        ttk.Label(frame_top, text="Mercado:", font=("Arial", 11)).pack(side="left", padx=5)
        self.combo_tipo = ttk.Combobox(
            frame_top,
            values=["Argentina", "USA / CEDEAR"],
            state="readonly",
            width=14,
            font=("Arial", 10),
        )
        self.combo_tipo.set("Argentina")
        self.combo_tipo.pack(side="left", padx=5)
        self.combo_tipo.bind("<Return>", lambda event: self.buscar())

        ttk.Button(frame_top, text="Buscar", command=self.buscar).pack(side="left", padx=5)

        ttk.Style().configure("Excel.TButton", foreground="green", font=("Arial", 9, "bold"))
        ttk.Button(
            frame_top,
            text="Exportar Excel",
            command=self.exportar_excel,
            style="Excel.TButton",
        ).pack(side="left", padx=5)

        # Nota informativa
        ttk.Label(
            frame_top,
            text="(Argentina en pesos |  USA / CEDEAR usa en dolares)",
            font=("Arial", 9),
            foreground="gray",
        ).pack(side="left", padx=10)

        # ====================================
        # TABLA
        # ====================================

        frame_table = ttk.Frame(self.frame)
        frame_table.pack(fill=tk.X, padx=10, pady=5)

        self.tree = ttk.Treeview(frame_table, height=8)
        scroll_y = ttk.Scrollbar(frame_table, orient="vertical",   command=self.tree.yview)
        scroll_x = ttk.Scrollbar(frame_table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self.tree.pack(side="left", fill=tk.BOTH, expand=True)
        scroll_y.pack(side="right",  fill=tk.Y)
        scroll_x.pack(side="bottom", fill=tk.X)

        # ====================================
        # GRAFICOS
        # ====================================

        self.frame_graficos = ttk.Frame(self.frame)
        self.frame_graficos.pack(fill=tk.BOTH, expand=True, padx=10, pady=3)

    # ========================================
    # BUSCAR
    # ========================================

    def buscar(self):
        ticker = self.entry.get().upper().strip()
        mercado = self.combo_tipo.get()
        try:
            df = obtener_datos(ticker, mercado)
            self.df_actual    = df
            self.ticker_actual = ticker
            self.cargar_tabla(df)
            self.mostrar_graficos(df, ticker)
        except Exception as e:
            messagebox.showerror("Error", str(e))

    # ========================================
    # TABLA
    # ========================================

    def cargar_tabla(self, df):
        df_mostrar = df.iloc[::-1]
        self.tree.delete(*self.tree.get_children())
        columnas = list(df.columns)
        self.tree["columns"] = columnas
        self.tree["show"] = "headings"

        for col in columnas:
            self.tree.heading(col, text=col)
            if col == "Fecha":
                self.tree.column(col, width=100, anchor="center")
            elif col == "Volumen":
                self.tree.column(col, width=130, anchor="center")
            else:
                self.tree.column(col, width=95, anchor="center")

        for _, row in df_mostrar.iterrows():
            valores = []
            for val in row:
                if isinstance(val, pd.Timestamp):
                    valores.append(val.strftime("%d-%m-%Y"))
                elif isinstance(val, float):
                    valores.append(f"{val:,.2f}")
                elif isinstance(val, int):
                    valores.append(f"{val:,}")
                else:
                    valores.append(val)
            self.tree.insert("", "end", values=valores)

    # ========================================
    # EXPORTAR EXCEL
    # ========================================

    def exportar_excel(self):
        try:
            if not hasattr(self, "df_actual"):
                messagebox.showwarning("Atención", "Primero debes buscar un activo.")
                return

            archivo = filedialog.asksaveasfilename(
                defaultextension=".xlsx",
                initialfile=f"{self.ticker_actual}_prediccion.xlsx",
                filetypes=[("Excel files", "*.xlsx")],
            )

            if archivo:
                df_exportar = self.df_actual.copy()
                df_exportar["Fecha"] = df_exportar["Fecha"].dt.tz_localize(None)
                df_exportar.to_excel(archivo, index=False)
                messagebox.showinfo("Exportación", "Excel exportado correctamente.")

        except Exception as e:
            messagebox.showerror("Error", str(e))

    # ========================================
    # GRAFICOS
    # ========================================

    def mostrar_graficos(self, df, ticker):

        for widget in self.frame_graficos.winfo_children():
            widget.destroy()

        # ====================================
        # GRAFICO PRECIO
        # ====================================
        fig1, ax1 = plt.subplots(figsize=(15, 5))

        ax1.plot(df["Fecha"], df["Cierre"],       linewidth=1.5, label="Cierre")
        ax1.plot(df["Fecha"], df["Band sup"],      linewidth=1.5, label="Band sup")
        ax1.plot(df["Fecha"], df["Band inf"],      linewidth=1.5, label="Band inf")
        ax1.plot(df["Fecha"], df["Media bandas"],  linewidth=1.8, label="Media bandas")

        ax1.set_title(f"{ticker} - Tendencia Precio", fontsize=12, pad=10)

        ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
        ax1.xaxis.set_major_formatter(mdates.DateFormatter('%m-%Y'))
        plt.setp(ax1.get_xticklabels(), rotation=45, ha='right')

        ax1.grid(True, linestyle="--", alpha=0.4)
        ax1.legend(loc="upper left", fontsize=10)
        ax1.margins(x=0.01)
        fig1.tight_layout()

        # Tooltip al pasar el cursor: muestra fecha y valor de cada línea
        cursor1 = mplcursors.cursor(ax1.lines, hover=2)

        @cursor1.connect("add")
        def on_add_precio(sel):
            x_val = mdates.num2date(sel.target[0])
            y_val = sel.target[1]
            label = sel.artist.get_label()
            sel.annotation.set_text(
                f"{label}\n{x_val.strftime('%d-%m-%Y')}\n${y_val:,.2f}"
            )
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.85)

        canvas1 = FigureCanvasTkAgg(fig1, master=self.frame_graficos)
        canvas1.draw()
        canvas1.get_tk_widget().pack(fill="both", expand=True, pady=5)

        # ====================================
        # GRAFICO VOLUMEN
        # ====================================
        fig2, ax2 = plt.subplots(figsize=(15, 3))

        # Área de volumen: línea fina encima + relleno semitransparente debajo
        ax2.plot(df["Fecha"], df["Volumen"], linewidth=0.8, color="#1f77b4")
        ax2.fill_between(df["Fecha"], df["Volumen"], alpha=0.35, color="#1f77b4")

        ax2.set_title(f"{ticker} - Volumen", fontsize=13, pad=12)

        ax2.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
        ax2.xaxis.set_major_formatter(mdates.DateFormatter('%m-%Y'))
        plt.setp(ax2.get_xticklabels(), rotation=45, ha='right')

        # Formato del eje Y: valores abreviados (ej: 1.5M, 200K)
        ax2.yaxis.set_major_formatter(
            plt.FuncFormatter(lambda x, _: f"{x/1_000_000:.1f}M" if x >= 1_000_000 else f"{x/1_000:.0f}K")
        )

        ax2.grid(True, linestyle="--", alpha=0.4)
        ax2.margins(x=0.01)
        fig2.tight_layout()

        # Tooltip al pasar el cursor: muestra fecha y volumen formateado
        cursor2 = mplcursors.cursor(ax2.lines, hover=2)

        @cursor2.connect("add")
        def on_add_volumen(sel):
            x_val = mdates.num2date(sel.target[0])
            y_val = sel.target[1]
            if y_val >= 1_000_000:
                vol_fmt = f"{y_val/1_000_000:.2f}M"
            elif y_val >= 1_000:
                vol_fmt = f"{y_val/1_000:.1f}K"
            else:
                vol_fmt = f"{y_val:,.0f}"
            sel.annotation.set_text(
                f"Volumen\n{x_val.strftime('%d-%m-%Y')}\n{vol_fmt}"
            )
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.85)

        canvas2 = FigureCanvasTkAgg(fig2, master=self.frame_graficos)
        canvas2.draw()
        canvas2.get_tk_widget().pack(fill="both", expand=True, pady=5)

    # ========================================
    # CERRAR APP
    # ========================================

    def cleanup(self):
        """Desregistra del hub. El WS compartido lo cierra el hub al terminar."""
        self.market_hub.unregister_consumer(self.CONSUMER_NAME)



# ============================================
# MAIN
# ============================================

if __name__ == "__main__":
    from live_market import LiveMarketHub

    root = tk.Tk()
    root.title("Mancuso — USD")
    root.geometry("1700x960")

    hub = LiveMarketHub(root)
    app = App(root, market_hub=hub, standalone=False)

    def on_close():
        app.cleanup()
        hub.close()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()