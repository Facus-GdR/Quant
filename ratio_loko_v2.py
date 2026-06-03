import tkinter as tk
from tkinter import ttk, messagebox
import customtkinter as ctk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import matplotlib.pyplot as plt
import pandas as pd
from datetime import datetime, timedelta
import mplcursors
import os
import requests
import threading

from ppi_client.ppi import PPI
from config import PUBLIC_KEY, PRIV_KEY, VETA_USER, VETA_PASS, PLAZO

VETA_URL           = "https://api.veta.xoms.com.ar"
ACTUALIZAR_CADA_MS = 5 * 60 * 1000  # 5 minutos


# ─────────────────────────────────────────────────────────────────
# Cliente VETA — solo precio actual
# ─────────────────────────────────────────────────────────────────
class VetaClient:
    def __init__(self, user, password):
        self.session            = requests.Session()
        self._cache_instruments = None
        self._login(user, password)

    def _login(self, user, password):
        r = self.session.post(
            f"{VETA_URL}/auth/getToken",
            headers={"X-Username": user, "X-Password": password},
            data="",
            timeout=10,
        )
        r.raise_for_status()
        token = r.headers.get("X-Auth-Token")
        if not token:
            raise Exception(f"Sin token VETA. Respuesta: {r.text[:300]}")
        self.session.headers.update({"X-Auth-Token": token})
        print("Login VETA OK")

    @staticmethod
    def symbol(ticker):
        return f"MERV - XMEV - {ticker} - {PLAZO}"

    def get_instruments(self):
        if self._cache_instruments is None:
            r = self.session.get(f"{VETA_URL}/rest/instruments/details", timeout=30)
            r.raise_for_status()
            data = r.json()
            self._cache_instruments = data.get("instruments", data)
        return self._cache_instruments

    def get_last_price(self, ticker):
        sym = self.symbol(ticker)
        for inst in self.get_instruments():
            if not isinstance(inst, dict):
                continue
            inst_id = inst.get("instrumentId", {})
            if inst_id.get("symbol") == sym:
                precio = inst.get("last") or inst.get("closingPrice")
                if precio:
                    return float(precio)
        return None


# ─────────────────────────────────────────────────────────────────
# Dashboard
# ─────────────────────────────────────────────────────────────────
class KamikazeDashboard:
    def __init__(self, parent, market_hub=None, standalone=True):
        self.parent = parent
        self.market_hub = market_hub
        self.standalone = standalone
        self.root = parent if standalone else parent.winfo_toplevel()
        self.container = ctk.CTkFrame(parent, corner_radius=0, fg_color="transparent")
        self.container.pack(fill=tk.BOTH, expand=True)
        self.consumer_name = f"ratio_loko_v2:{id(self)}"

        if self.standalone:
            self.root.title("Dashboard Kamikaze Pro - Arbitraje de Ratios (PPI + VETA)")
            self.root.geometry("1450x900")
            self.root.protocol("WM_DELETE_WINDOW", self.al_cerrar)

        self.df_market    = pd.DataFrame()
        self.df_procesado = pd.DataFrame()
        self.is_running   = False
        self._after_id    = None
        self.ticker1      = "GD30"
        self.ticker2      = "AL30"
        self._precios     = {}

        # Login PPI (histórico)
        self.ppi = PPI(sandbox=False)
        try:
            self.ppi.account.login_api(PUBLIC_KEY, PRIV_KEY)
            print("Login PPI OK")
        except Exception as e:
            messagebox.showerror("Error PPI", f"Error al loguear en PPI:\n{e}")

        # Login VETA (tiempo real)
        if self.market_hub is None:
            try:
                self.veta = VetaClient(VETA_USER, VETA_PASS)
            except Exception as e:
                messagebox.showerror("Error VETA", f"Error al loguear en VETA:\n{e}")
                self.veta = None
        else:
            self.veta = None

        self.crear_interfaz()
        if self.market_hub is not None:
            self.market_hub.register_consumer(
                self.consumer_name,
                on_price=self._on_shared_price,
                on_status=self._on_shared_status,
                tickers=[],
            )

    # ── UI ──────────────────────────────────────────────────────
    def crear_interfaz(self):
        frame_controles = ttk.Frame(self.container, padding=10)
        frame_controles.pack(fill=tk.X, side=tk.TOP)

        ctk.CTkLabel(frame_controles, text="Base:", font=ctk.CTkFont(size=11)).grid(row=0, column=0, padx=5)
        self.entry_ticker1 = ctk.CTkEntry(frame_controles, width=80, height=28)
        self.entry_ticker1.insert(0, "GD30")
        self.entry_ticker1.grid(row=0, column=1, padx=5)

        ctk.CTkLabel(frame_controles, text="Secundario:", font=ctk.CTkFont(size=11)).grid(row=0, column=2, padx=5)
        self.entry_ticker2 = ctk.CTkEntry(frame_controles, width=80, height=28)
        self.entry_ticker2.insert(0, "AL30")
        self.entry_ticker2.grid(row=0, column=3, padx=5)

        ctk.CTkLabel(frame_controles, text="Factor:", font=ctk.CTkFont(size=11)).grid(row=0, column=4, padx=5)
        self.entry_factor = ctk.CTkEntry(frame_controles, width=70, height=28)
        self.entry_factor.insert(0, "1")
        self.entry_factor.grid(row=0, column=5, padx=5)

        ctk.CTkLabel(frame_controles, text="Nominales:", font=ctk.CTkFont(size=11)).grid(row=0, column=6, padx=5)
        self.entry_nominales = ctk.CTkEntry(frame_controles, width=80, height=28)
        self.entry_nominales.insert(0, "100")
        self.entry_nominales.grid(row=0, column=7, padx=5)

        self.btn_iniciar = ctk.CTkButton(frame_controles, text="Cargar y Seguir", width=130, height=28,
                                      command=self.iniciar_tracking)
        self.btn_iniciar.grid(row=0, column=8, padx=10)

        ctk.CTkButton(frame_controles, text="📊 Exportar Excel", width=130, height=28,
                      fg_color="#1a7a4a", hover_color="#145a38",
                      command=self.exportar_excel).grid(row=0, column=9, padx=10)

        self.lbl_estado = ctk.CTkLabel(frame_controles, text="Estado: Esperando...",
                                    font=("Arial", 10, "bold"))
        self.lbl_estado.grid(row=0, column=10, padx=15)

        # Cartel sugerencia
        self.frame_sugerencia = ctk.CTkFrame(self.container, corner_radius=8)
        self.frame_sugerencia.pack(fill=tk.X, padx=10, pady=5)
        self.lbl_sugerencia = tk.Label(
            self.frame_sugerencia,
            text="Esperando datos para calcular operación...",
            font=("Arial", 14, "bold"), bg="#f0f0f0"
        )
        self.lbl_sugerencia.pack(pady=5)

        # Panel principal
        paned_window = ttk.PanedWindow(self.container, orient=tk.HORIZONTAL)
        paned_window.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Gráficos
        frame_graficos = ttk.Frame(paned_window)
        paned_window.add(frame_graficos, weight=3)
        self.fig, (self.ax1, self.ax2) = plt.subplots(
            2, 1, figsize=(10, 8), gridspec_kw={"height_ratios": [3, 1]}
        )
        self.fig.patch.set_facecolor("white")
        self.ax1.set_facecolor("white")
        self.ax2.set_facecolor("white")
        self.fig.tight_layout(pad=4.0)
        self.canvas = FigureCanvasTkAgg(self.fig, master=frame_graficos)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.canvas.get_tk_widget().configure(bg="white", highlightthickness=0)
        NavigationToolbar2Tk(self.canvas, frame_graficos).update()

        # Tabla
        frame_tabla = ctk.CTkFrame(paned_window, corner_radius=8)
        paned_window.add(frame_tabla, weight=2)
        self.columnas = ("Fecha", "Precio 1", "Precio 2", "Ratio", "Delta", "Señal")
        self.tree = ttk.Treeview(frame_tabla, columns=self.columnas,
                                  show="headings", height=30)
        anchos = {"Fecha": 90, "Precio 1": 80, "Precio 2": 80,
                  "Ratio": 60, "Delta": 60, "Señal": 220}
        for col in self.columnas:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=anchos[col],
                             anchor=tk.W if col == "Señal" else tk.CENTER)
        sb = ttk.Scrollbar(frame_tabla, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscroll=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    # ── PPI: histórico ──────────────────────────────────────────
    def _buscar_market_data(self, ticker, fecha_inicio, fecha_fin):
        for tipo in ["CEDEARS", "ACCIONES", "BONOS"]:
            try:
                data = self.ppi.marketdata.search(
                    ticker, tipo, "A-24HS", fecha_inicio, fecha_fin
                )
                if data:
                    return data
            except Exception:
                continue
        return []

    def obtener_datos_historicos(self, ticker):
        fecha_inicio = datetime.today() - timedelta(days=365)
        fecha_fin    = datetime.today()
        try:
            market_data = self._buscar_market_data(ticker, fecha_inicio, fecha_fin)
            if not market_data:
                print(f"Sin datos PPI para {ticker}")
                return pd.DataFrame()
            datos = [
                {"Fecha": pd.to_datetime(i["date"].split("T")[0]), ticker: i["price"]}
                for i in market_data
            ]
            df = pd.DataFrame(datos).groupby("Fecha").last()
            return df
        except Exception as e:
            print(f"Error histórico {ticker}: {e}")
            return pd.DataFrame()

    # ── Carga inicial en hilo separado ──────────────────────────
    def iniciar_tracking(self):
        self.ticker1 = self.entry_ticker1.get().upper()
        self.ticker2 = self.entry_ticker2.get().upper()
        self.tree.heading("Precio 1", text=f"Precio {self.ticker1}")
        self.tree.heading("Precio 2", text=f"Precio {self.ticker2}")

        self.is_running = False
        if self._after_id:
            self.root.after_cancel(self._after_id)

        self.lbl_estado.configure(text="Descargando histórico PPI...", text_color="steelblue")
        self.btn_iniciar.configure(state="disabled")
        threading.Thread(target=self._hilo_historico, daemon=True).start()

    def _hilo_historico(self):
        try:
            self.root.after(0, lambda: self.lbl_estado.configure(
                text=f"Descargando {self.ticker1} (PPI)...", text_color="steelblue"))
            df1 = self.obtener_datos_historicos(self.ticker1)

            self.root.after(0, lambda: self.lbl_estado.configure(
                text=f"Descargando {self.ticker2} (PPI)...", text_color="steelblue"))
            df2 = self.obtener_datos_historicos(self.ticker2)

            if df1.empty or df2.empty:
                self.root.after(0, lambda: messagebox.showerror(
                    "Error", "No se pudieron obtener datos de PPI.\nVerificá los tickers."))
                self.root.after(0, lambda: self.btn_iniciar.configure(state="normal"))
                return

            self.df_market = df1.join(df2, how="inner")
            self.root.after(0, self._historico_listo)

        except Exception as e:
            self.root.after(0, lambda: messagebox.showerror("Error", str(e)))
            self.root.after(0, lambda: self.btn_iniciar.configure(state="normal"))

    def _historico_listo(self):
        self.procesar_y_graficar()
        self.btn_iniciar.configure(state="normal")
        self.is_running = True
        if self.market_hub is not None:
            self.market_hub.update_tickers(self.consumer_name, [self.ticker1, self.ticker2])
        else:
            self.actualizar_tiempo_real()  # primera actualizacion inmediata

    # ── VETA: actualización cada 5 min ──────────────────────────
    def _on_shared_status(self, message):
        self.lbl_estado.configure(text=message, text_color="steelblue")

    def _on_shared_price(self, ticker, price):
        self._precios[ticker] = float(price)
        if not self.is_running:
            return
        p1 = self._precios.get(self.ticker1)
        p2 = self._precios.get(self.ticker2)
        if p1 and p2:
            hoy = pd.Timestamp(datetime.today().strftime("%Y-%m-%d"))
            self.df_market.loc[hoy, self.ticker1] = p1
            self.df_market.loc[hoy, self.ticker2] = p2
            self.df_market.sort_index(inplace=True)
            self.procesar_y_graficar()
            self.lbl_estado.configure(
                text=(f"Actualizado: {datetime.now().strftime('%H:%M:%S')}  |  "
                      f"{self.ticker1}: ${p1:,.2f}  |  {self.ticker2}: ${p2:,.2f}"),
                text_color="#1a7a4a",
            )

    def actualizar_tiempo_real(self):
        if not self.is_running:
            return

        try:
            if self.veta:
                p1 = self.veta.get_last_price(self.ticker1)
                p2 = self.veta.get_last_price(self.ticker2)
            else:
                # Fallback a PPI si VETA no está disponible
                hoy = datetime.today()
                d1 = self._buscar_market_data(self.ticker1, hoy, hoy)
                d2 = self._buscar_market_data(self.ticker2, hoy, hoy)
                p1 = d1[-1]["price"] if d1 else None
                p2 = d2[-1]["price"] if d2 else None

            if p1 and p2:
                hoy = pd.Timestamp(datetime.today().strftime("%Y-%m-%d"))
                self.df_market.loc[hoy, self.ticker1] = p1
                self.df_market.loc[hoy, self.ticker2] = p2
                self.df_market.sort_index(inplace=True)
                self.procesar_y_graficar()
                self.lbl_estado.configure(
                    text=(f"Actualizado: {datetime.now().strftime('%H:%M:%S')}  |  "
                          f"{self.ticker1}: ${p1:,.2f}  |  {self.ticker2}: ${p2:,.2f}"),
                    text_color="#1a7a4a",
                )
            else:
                self.lbl_estado.configure(
                    text="Sin precio actual (mercado cerrado?)", text_color="#e67e22")

        except Exception as e:
            self.lbl_estado.configure(text=f"Error actualizando: {e}", text_color="#c0392b")
            print(f"Error actualizar_tiempo_real: {e}")

        self._after_id = self.root.after(ACTUALIZAR_CADA_MS, self.actualizar_tiempo_real)

    # ── Gráfico y tabla ─────────────────────────────────────────
    def procesar_y_graficar(self):
        if self.df_market.empty or len(self.df_market) < 2:
            return

        df = self.df_market.copy()
        try:
            factor = float(self.entry_factor.get())
        except ValueError:
            factor = 1.0

        df["Ratio"]      = (df[self.ticker1] / df[self.ticker2]) * factor
        df["SMA"]        = df["Ratio"].rolling(20).mean()
        df["STD"]        = df["Ratio"].rolling(20).std()
        df["Upper"]      = df["SMA"] + df["STD"] * 2
        df["Lower"]      = df["SMA"] - df["STD"] * 2
        df["Delta"]      = (df["Ratio"] / df["SMA"]) - 1
        df["Delta_Ayer"] = df["Delta"].shift(1)
        df = df.dropna()
        if df.empty:
            return
        self.df_procesado = df.copy()

        # Gráficos
        self.ax1.clear()
        self.ax2.clear()

        (linea,) = self.ax1.plot(df.index, df["Ratio"],
                                  label=f"Ratio {self.ticker1}/{self.ticker2}",
                                  color="blue", linewidth=2)
        self.ax1.plot(df.index, df["SMA"],   label="Media (20)",
                      color="orange", linestyle="--")
        self.ax1.plot(df.index, df["Upper"], color="red",   alpha=0.5)
        self.ax1.plot(df.index, df["Lower"], color="green", alpha=0.5)
        self.ax1.fill_between(df.index, df["Lower"], df["Upper"],
                               color="gray", alpha=0.1)
        self.ax1.set_title(f"{self.ticker1} vs {self.ticker2}")
        self.ax1.legend(loc="upper left")
        self.ax1.grid(True, alpha=0.3)

        colores = ["red" if v > 0 else "green" for v in df["Delta"]]
        barras  = self.ax2.bar(df.index, df["Delta"], color=colores, width=0.8)
        self.ax2.axhline(0,     color="black", linewidth=1)
        self.ax2.axhline(0.02,  color="red",   linestyle="--", alpha=0.5)
        self.ax2.axhline(-0.02, color="green", linestyle="--", alpha=0.5)
        self.ax2.grid(True, alpha=0.2)
        self.fig.autofmt_xdate()

        cr = mplcursors.cursor(linea, hover=2)
        @cr.connect("add")
        def _tip_ratio(sel):
            sel.annotation.set_text(
                f"{df.index[int(sel.index)].strftime('%d/%m/%Y')}\n"
                f"Ratio: {sel.target[1]:.4f}")
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.9)

        cd = mplcursors.cursor(barras, hover=2)
        @cd.connect("add")
        def _tip_delta(sel):
            sel.annotation.set_text(
                f"{df.index[int(sel.index)].strftime('%d/%m/%Y')}\n"
                f"Delta: {sel.target[1]:.2%}")
            sel.annotation.get_bbox_patch().set(fc="white", alpha=0.9)

        self.canvas.draw()

        # Tabla
        for item in self.tree.get_children():
            self.tree.delete(item)

        for fecha, row in df.tail(270).sort_index(ascending=False).iterrows():
            d, da = row["Delta"], row["Delta_Ayer"]
            senal, tags = "Mantener / Neutral", ()
            if d > 0.02:
                if d < da:
                    senal, tags = f">> V: {self.ticker1} -> C: {self.ticker2}", ("gatillo_rojo",)
                else:
                    senal, tags = f"M1: {self.ticker1} caro.", ("alerta_roja",)
            elif d < -0.02:
                if d > da:
                    senal, tags = f">> V: {self.ticker2} -> C: {self.ticker1}", ("gatillo_verde",)
                else:
                    senal, tags = f"M2: {self.ticker1} barato.", ("alerta_verde",)

            self.tree.insert("", "end", tags=tags, values=(
                fecha.strftime("%d-%m-%Y"),
                f"${row[self.ticker1]:,.2f}",
                f"${row[self.ticker2]:,.2f}",
                f"{row['Ratio']:.4f}",
                f"{d:.2%}",
                senal,
            ))

        self.tree.tag_configure("alerta_roja",   background="#ffe6e6", foreground="#cc0000")
        self.tree.tag_configure("gatillo_rojo",  background="#ff4d4d", foreground="white",
                                font=("Arial", 9, "bold"))
        self.tree.tag_configure("alerta_verde",  background="#e6ffe6", foreground="#008000")
        self.tree.tag_configure("gatillo_verde", background="#00b300", foreground="white",
                                font=("Arial", 9, "bold"))

        # Cartel operación
        try:
            nominales = int(self.entry_nominales.get())
        except ValueError:
            nominales = 0

        hoy = df.iloc[-1]
        d, da  = hoy["Delta"], hoy["Delta_Ayer"]
        p1, p2 = hoy[self.ticker1], hoy[self.ticker2]

        if d > 0.02 and d < da:
            pesos = nominales * p1
            self.lbl_sugerencia.configure(
                text=(f"ORDEN DE MERCADO: VENDER {nominales} {self.ticker1}  ➔  "
                      f"COMPRAR {int(pesos/p2)} {self.ticker2}  (${pesos:,.2f})"),
                fg="white", bg="#ff4d4d")
        elif d < -0.02 and d > da:
            pesos = nominales * p2
            self.lbl_sugerencia.configure(
                text=(f"ORDEN DE MERCADO: VENDER {nominales} {self.ticker2}  ➔  "
                      f"COMPRAR {int(pesos/p1)} {self.ticker1}  (${pesos:,.2f})"),
                fg="white", bg="#00b300")
        else:
            self.lbl_sugerencia.configure(
                text="Estado Actual: Neutral. Esperando desarbitraje...",
                fg="black", bg="#f0f0f0")

    # ── Exportar Excel ──────────────────────────────────────────
    def exportar_excel(self):
        if self.df_procesado.empty:
            messagebox.showwarning("Atención", "No hay datos para exportar.")
            return
        self.lbl_estado.configure(text="Generando Excel...", text_color="steelblue")
        self.root.update()
        try:
            df_e = self.df_procesado.copy()
            df_e.index    = df_e.index.strftime("%Y-%m-%d")
            df_e          = df_e.round(4).sort_index(ascending=False)
            df_e["Delta"] = df_e["Delta"].apply(lambda x: f"{x:.2%}")

            img   = "grafico_reporte.png"
            self.fig.savefig(img, bbox_inches="tight", dpi=100)
            fname = (f"Reporte_Kamikaze_{self.ticker1}_{self.ticker2}_"
                     f"{datetime.now().strftime('%Y-%m-%d_%H-%M')}.xlsx")

            with pd.ExcelWriter(fname, engine="xlsxwriter") as w:
                df_e.to_excel(w, sheet_name="Reporte")
                ws = w.sheets["Reporte"]
                ws.insert_image("J2", img)
                ws.set_column("A:A", 12)
                ws.set_column("B:I", 11)

            if os.path.exists(img):
                os.remove(img)
            self.lbl_estado.configure(text="Exportación exitosa", text_color="#1a7a4a")
            messagebox.showinfo("Éxito", f"Guardado como:\n{fname}")
        except Exception as e:
            messagebox.showerror("Error", str(e))
            self.lbl_estado.configure(text="Error exportando", text_color="#c0392b")

    def cleanup(self):
        self.is_running = False
        if self._after_id:
            self.root.after_cancel(self._after_id)
            self._after_id = None
        if self.market_hub is not None:
            self.market_hub.unregister_consumer(self.consumer_name)

    def al_cerrar(self):
        self.cleanup()
        if self.standalone:
            self.root.quit()
            self.root.destroy()
            import sys; sys.exit()


if __name__ == "__main__":
    root = tk.Tk()
    KamikazeDashboard(root)
    root.mainloop()