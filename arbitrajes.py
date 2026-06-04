import tkinter as tk
from datetime import datetime
from pathlib import Path
import sys
from tkinter import messagebox, ttk
import customtkinter as ctk

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from calculadora_trades import CalculadoraPanel
from live_market import LiveMarketHub
from market_panel import MarketPanel
from ratios_loader import RatiosLoader
from cedears_yfinance import YFinancePriceFetcher
from database import DatabaseManager
from ratio_loko_v2 import KamikazeDashboard as RatioLokoV2Dashboard
from mancuso import MancusoApp
from mancuso_usd import App as MancusoAppUSD
from mancuso_intradiario import IntradiarioApp


SOVEREIGN_BONDS = [
    "AL29",
    "AL30",
    "AL35",
    "AE38",
    "AL41",
    "GD29",
    "GD30",
    "GD35",
    "GD38",
    "GD41",
    "GD46",
]


def safe_div(numerator, denominator):
    if numerator is None or denominator in (None, 0):
        return None
    try:
        return float(numerator) / float(denominator)
    except Exception:
        return None


class CedearsPanel:
    """Panel para análisis de CEDEARs con arbitraje versus acciones reales."""

    def __init__(self, parent, market_hub, database_manager, ratios_loader, yfinance_fetcher):
         self.parent = parent
         self.root = parent.winfo_toplevel()
         self.market_hub = market_hub
         self.database_manager = database_manager
         self.ratios_loader = ratios_loader
         self.yfinance_fetcher = yfinance_fetcher
         self.consumer_name = f"cedears:{id(self)}"
         
         self.cedears = []  # Lista de CEDEARs cargados de BD
         self.prices_veta = {}  # {cedear_ticker: price}
         self.prices_yfinance = {}  # {stock_ticker: price}
         self.selected_cedear_iid = None
         self.sort_column = None
         self.sort_reverse = False
         self.yfinance_retry_pending = set()  # Tickers pendientes de reintentar
         self._ultimo_minuto_guardado = None  # Para throttle intradiario (1/min)
         self._cierre_guardado_hoy   = False  # Cierre histórico ya guardado hoy

         self.frame = ttk.Frame(parent, padding=10)
         self.frame.pack(fill=tk.BOTH, expand=True)
         self._create_ui()
         self._load_cedears_from_db()
         
         # Registrarse con market_hub DESPUÉS de cargar CEDEARs
         self.market_hub.register_consumer(
             self.consumer_name,
             on_price=self._on_veta_price,
             on_status=self._on_status,
             tickers=self._tracked_tickers(),
         )
         
         # Programar re-intentos de yfinance cada 5 segundos
         self._schedule_yfinance_retry()

    def _create_ui(self):
        """Crea la interfaz de usuario."""
        # Frame superior: entrada de CEDEARs
        controls = ttk.LabelFrame(self.frame, text="Agregar CEDEARs", padding=10)
        controls.pack(fill=tk.X, pady=(0, 10))

        ctk.CTkLabel(controls, text="Ticker:", font=ctk.CTkFont(size=11)).grid(row=0, column=0, padx=5, pady=5)
        self.cedear_entry_var = tk.StringVar()
        self.cedear_entry = ctk.CTkEntry(controls, textvariable=self.cedear_entry_var, width=110, height=28)
        self.cedear_entry.grid(row=0, column=1, padx=5, pady=5)
        self.cedear_entry.bind("<Return>", lambda e: self.add_cedear_from_ui())

        ctk.CTkButton(controls, text="Agregar", width=90, height=28,
                      fg_color="#1a7a4a", hover_color="#145a38",
                      command=self.add_cedear_from_ui).grid(
            row=0, column=2, padx=8, pady=5
        )
        ctk.CTkButton(controls, text="Borrar", width=80, height=28,
                      fg_color="#c0392b", hover_color="#922b21",
                      command=self._remove_cedear_with_confirmation).grid(
            row=0, column=3, padx=8, pady=5
        )
        ctk.CTkButton(controls, text="Reconectar", width=100, height=28,
                      command=self.market_hub.reconnect_async).grid(
            row=0, column=4, padx=8, pady=5
        )

        self.status_var = tk.StringVar(value="Esperando estado de mercado...")
        ctk.CTkLabel(controls, textvariable=self.status_var,
                     font=ctk.CTkFont(size=10),
                     text_color=("gray50","gray60")).grid(
            row=0, column=5, padx=8, pady=5, sticky="w"
        )

        # Frame intermedio: resumen de CCL
        summary_box = ttk.LabelFrame(self.frame, text="Lista de seguimiento", padding=10)
        summary_box.pack(fill=tk.X, pady=(0, 10))
        
        summary_frame = ttk.Frame(summary_box)
        summary_frame.pack(fill=tk.X, pady=(0, 10))
        self.avg_ccl_var = tk.StringVar(value="CCL actual: --")
        ctk.CTkLabel(summary_frame, textvariable=self.avg_ccl_var,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(
            side=tk.LEFT, padx=(0, 20)
        )
        """ttk.Label(summary_frame, textvariable=self.avg_ccl_var, font=("Segoe UI", 11, "bold")).pack(
            side=tk.LEFT, padx=(0, 20)
        )"""

        # Tabla de CEDEARs
        cedears_columns = ("cedear", "cedear_precio", "stock_precio", "ccl", "ratio", 
                          "valor_justo", "diferencia", "pct_arbitraje", "hora")
        cedears_frame = ctk.CTkFrame(summary_box, fg_color="transparent")
        cedears_frame.pack(fill=tk.BOTH, expand=True)
        
        self.cedears_tree = ttk.Treeview(
            cedears_frame, columns=cedears_columns, show="headings", height=15
        )
        
        cedears_headers = {
            "cedear": ("CEDEAR", 100),
            "cedear_precio": ("Precio CEDEAR", 120),
            "stock_precio": ("Precio Acción", 120),
            "ccl": ("CCL", 100),
            "ratio": ("Ratio", 80),
            "valor_justo": ("Valor Justo", 120),
            "diferencia": ("Diferencia", 120),
            "pct_arbitraje": ("% Arbitraje", 110),
            "hora": ("Hora", 100),
        }
        
        for column, (label, width) in cedears_headers.items():
            self.cedears_tree.heading(column, text=label, 
                                     command=lambda c=column: self._sort_table(c))
            self.cedears_tree.column(column, width=width, anchor=tk.CENTER)
        
        self.cedears_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        cedears_scroll = ttk.Scrollbar(
            cedears_frame, orient=tk.VERTICAL, command=self.cedears_tree.yview
        )
        self.cedears_tree.configure(yscrollcommand=cedears_scroll.set)
        cedears_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.cedears_tree.bind("<<TreeviewSelect>>", self._on_cedear_select)
        self.cedear_entry.focus_set()

        # Frame inferior: bonos soberanos (copiado del original)
        sovereign_box = ttk.LabelFrame(
            self.frame, text="MEP y CCL soberanos (AL y GD)", padding=10
        )
        sovereign_box.pack(fill=tk.BOTH, expand=True)

        summary_frame = ttk.Frame(sovereign_box)
        summary_frame.pack(fill=tk.X, pady=(0, 10))
        self.avg_mep_var = tk.StringVar(value="Promedio MEP: --")
        self.avg_ccl_for_cedears_var = tk.StringVar(value="Promedio CCL: --")
        self.live_count_var = tk.StringVar(value="Bonos con datos: 0")

        ctk.CTkLabel(summary_frame, textvariable=self.avg_mep_var,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(
            side=tk.LEFT, padx=(0, 20)
        )
        ctk.CTkLabel(summary_frame, textvariable=self.avg_ccl_for_cedears_var,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(
            side=tk.LEFT, padx=(0, 20)
        )
        ctk.CTkLabel(summary_frame, textvariable=self.live_count_var,
                     font=ctk.CTkFont(size=10)).pack(side=tk.LEFT)

        sovereign_columns = ("bono", "pesos", "dolar_mep", "dolar_ccl", "mep", "ccl", "hora")
        sovereign_frame = ctk.CTkFrame(sovereign_box, fg_color="transparent")
        sovereign_frame.pack(fill=tk.BOTH, expand=True)
        self.sovereign_tree = ttk.Treeview(
            sovereign_frame, columns=sovereign_columns, show="headings", height=14
        )
        sovereign_headers = {
            "bono": ("Bono", 100),
            "pesos": ("Bono $", 110),
            "dolar_mep": ("Bono D", 110),
            "dolar_ccl": ("Bono C", 110),
            "mep": ("MEP", 110),
            "ccl": ("CCL", 110),
            "hora": ("Hora", 110),
        }
        for column, (label, width) in sovereign_headers.items():
            self.sovereign_tree.heading(column, text=label)
            self.sovereign_tree.column(column, width=width, anchor=tk.CENTER)
        self.sovereign_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sovereign_scroll = ttk.Scrollbar(
            sovereign_frame, orient=tk.VERTICAL, command=self.sovereign_tree.yview
        )
        self.sovereign_tree.configure(yscrollcommand=sovereign_scroll.set)
        sovereign_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        for bond in SOVEREIGN_BONDS:
            self.sovereign_tree.insert(
                "", tk.END, iid=f"bond:{bond}", values=(bond, "--", "--", "--", "--", "--", "--")
            )

    def _load_cedears_from_db(self):
         """Carga los CEDEARs guardados en la base de datos."""
         try:
             self.cedears = self.database_manager.get_all_cedears()
             for cedear_data in self.cedears:
                 iid = f"cedear:{cedear_data['cedear_ticker']}"
                 self.cedears_tree.insert(
                     "", tk.END, iid=iid,
                     values=(cedear_data['cedear_ticker'], "--", "--", "--", 
                            cedear_data['conversion_ratio'], "--", "--", "--", "--")
                 )
                 # Marcar para obtención de precio de yfinance
                 stock_ticker = cedear_data['stock_ticker']
                 self.yfinance_retry_pending.add(stock_ticker)
                 # Iniciar obtención de precio de yfinance
                 self.yfinance_fetcher.get_price_async(
                     stock_ticker,
                     self._on_yfinance_price
                 )
         except Exception as e:
             messagebox.showerror("Error", f"Error cargando CEDEARs: {e}")

    def _tracked_tickers(self):
        """Retorna lista de tickers para suscribirse en VETA."""
        tickers = set()
        # Agregar CEDEARs
        for cedear_data in self.cedears:
            tickers.add(cedear_data['cedear_ticker'])
        # Agregar bonos soberanos
        for bond in SOVEREIGN_BONDS:
            tickers.add(bond)
            tickers.add(f"{bond}D")
            tickers.add(f"{bond}C")
        return sorted(tickers)

    def _on_status(self, message):
        """Callback de estado de conexión."""
        self.status_var.set(message)

    def _on_veta_price(self, ticker, price):
        """Callback cuando VETA emite un precio."""
        self.prices_veta[ticker] = price
        self._refresh_tables()

    def _on_yfinance_price(self, ticker, price):
         """Callback cuando yfinance retorna un precio."""
         self.prices_yfinance[ticker] = price
         
         # Si obtuvimos el precio, remover de reintentos
         if price is not None:
             self.yfinance_retry_pending.discard(ticker)
         else:
             # Si fallo, mantenerlo en reintentos
             self.yfinance_retry_pending.add(ticker)
         
         self._refresh_tables()

    def _on_cedear_select(self, _event):
        """Callback cuando se selecciona un CEDEAR en la tabla."""
        selected = self.cedears_tree.selection()
        self.selected_cedear_iid = selected[0] if selected else None

    def add_cedear_from_ui(self):
        """Agrega un CEDEAR desde la entrada de usuario."""
        ticker = self.cedear_entry_var.get().strip().upper()
        
        if not ticker:
            messagebox.showwarning("Faltan datos", "Ingresa un ticker.")
            return

        # Buscar en ratios.xlsx
        data = self.ratios_loader.search_by_any_ticker(ticker)
        if data is None:
            messagebox.showerror(
                "Ticker no encontrado",
                f"No encontramos '{ticker}' en ratios.xlsx\n"
                "Por favor, verifica el ticker oficial o CEDEAR."
            )
            self.cedear_entry.selection_range(0, tk.END)
            self.cedear_entry.focus_set()
            return

        cedear_ticker = data['cedear']
        stock_ticker = data['titulo_original']
        ratio = data['ratio']
        descripcion = data['descripcion']

        # Verificar que no esté duplicado
        if self.database_manager.cedear_exists(cedear_ticker):
            messagebox.showinfo("CEDEAR existente", 
                              f"El CEDEAR {cedear_ticker} ya está en la lista.")
            self.cedear_entry.selection_range(0, tk.END)
            self.cedear_entry.focus_set()
            return

        # Agregar a BD
        success = self.database_manager.add_cedear(
            cedear_ticker, stock_ticker, ratio, descripcion
        )
        
        if not success:
            messagebox.showerror("Error", "Error al guardar en base de datos.")
            return

        # Agregar a lista en memoria
        cedear_data = {
            'cedear_ticker': cedear_ticker,
            'stock_ticker': stock_ticker,
            'conversion_ratio': ratio,
            'descripcion': descripcion
        }
        self.cedears.append(cedear_data)

        # Agregar a tabla
        iid = f"cedear:{cedear_ticker}"
        self.cedears_tree.insert(
            "", tk.END, iid=iid,
            values=(cedear_ticker, "--", "--", "--", ratio, "--", "--", "--", "--")
        )

        # Actualizar suscripción a VETA
        self.market_hub.update_tickers(self.consumer_name, self._tracked_tickers())

        # Obtener precio de yfinance
        self.yfinance_fetcher.get_price_async(stock_ticker, self._on_yfinance_price)

        # Limpiar entrada
        self.cedear_entry_var.set("")
        self.cedear_entry.focus_set()
        self._refresh_tables()

    def _remove_cedear_with_confirmation(self):
        """Muestra diálogo de confirmación para eliminar CEDEAR."""
        iid = self.selected_cedear_iid
        if not iid:
            selection = self.cedears_tree.selection()
            iid = selection[0] if selection else None
        if not iid:
            messagebox.showinfo("Selección requerida", 
                              "Selecciona un CEDEAR para borrarlo.")
            return

        cedear_ticker = iid.replace("cedear:", "")
        
        # Diálogo de confirmación
        result = messagebox.askyesno(
            "Confirmar eliminación",
            f"¿Estás seguro de eliminar {cedear_ticker}?"
        )
        
        if result:
            self._remove_cedear_confirmed(iid, cedear_ticker)

    def _remove_cedear_confirmed(self, iid, cedear_ticker):
        """Elimina un CEDEAR después de confirmación."""
        # Eliminar de BD
        success = self.database_manager.remove_cedear(cedear_ticker)
        if not success:
            messagebox.showerror("Error", "Error al eliminar de base de datos.")
            return

        # Eliminar de lista en memoria
        self.cedears = [c for c in self.cedears if c['cedear_ticker'] != cedear_ticker]

        # Eliminar de tabla
        if self.cedears_tree.exists(iid):
            self.cedears_tree.delete(iid)

        self.selected_cedear_iid = None

        # Actualizar suscripción a VETA
        self.market_hub.update_tickers(self.consumer_name, self._tracked_tickers())
        self._refresh_tables()

    def _sort_table(self, col):
        """Ordena la tabla por una columna."""
        if self.sort_column == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = col
            self.sort_reverse = False

        # Obtener datos actuales de la tabla
        items = []
        for item_id in self.cedears_tree.get_children():
            values = self.cedears_tree.item(item_id, 'values')
            items.append((item_id, values))

        # Encontrar índice de columna
        col_index = list(self.cedears_tree['columns']).index(col)

        # Ordenar (intentando convertir a float si es posible)
        def sort_key(item):
            value = item[1][col_index]
            if value == "--":
                return float('inf') if not self.sort_reverse else float('-inf')
            try:
                return float(value.replace(",", "").replace("%", ""))
            except:
                return value

        items.sort(key=sort_key, reverse=self.sort_reverse)

        # Reordenar items en la tabla
        for idx, (item_id, values) in enumerate(items):
            self.cedears_tree.move(item_id, '', idx)

    def _calculate_fair_value(self, stock_price_usd, conversion_ratio, ccl):
        """Calcula el valor justo del CEDEAR en ARS."""
        if any(x is None or x == 0 for x in [stock_price_usd, conversion_ratio, ccl]):
            return None
        try:
            return (stock_price_usd / conversion_ratio) * ccl
        except:
            return None

    def _get_current_ccl(self):
        """Obtiene el CCL promedio actual de los bonos soberanos."""
        ccl_values = []
        for bond in SOVEREIGN_BONDS:
            local_price = self.market_hub.get_price(bond)
            dolar_ccl = self.market_hub.get_price(f"{bond}C")
            ccl = safe_div(local_price, dolar_ccl)
            if ccl is not None:
                ccl_values.append(ccl)
        
        if ccl_values:
            return sum(ccl_values) / len(ccl_values)
        return None
        
    def _get_current_ccl_unique(self, stock_price_usd, stock_price_ars, conversion_ratio):
        """ Calcula el CCL implicito del papel """
        if any(x is None or x == 0 for x in [stock_price_usd, stock_price_ars, conversion_ratio]):
            return None
        try:
            return (stock_price_ars * conversion_ratio) / stock_price_usd
        except:
            return None


    def _refresh_tables(self):
        """Actualiza ambas tablas con los datos más recientes."""
        now = datetime.now().strftime("%H:%M:%S")
        current_ccl = self._get_current_ccl()

        # Actualizar CCL en resumen
        self.avg_ccl_var.set(f"CCL actual: {self._fmt_ratio(current_ccl)}")

        # Actualizar tabla de CEDEARs
        for cedear_data in self.cedears:
            cedear_ticker = cedear_data['cedear_ticker']
            stock_ticker = cedear_data['stock_ticker']
            conversion_ratio = cedear_data['conversion_ratio']

            cedear_price = self.prices_veta.get(cedear_ticker)
            stock_price = self.prices_yfinance.get(stock_ticker)

            fair_value = self._calculate_fair_value(stock_price, conversion_ratio, current_ccl)

            current_ccl_unique = self._get_current_ccl_unique(stock_price, cedear_price, conversion_ratio)
            
            if cedear_price is not None and fair_value is not None:
                diferencia = cedear_price - fair_value
                pct_arbitraje = (diferencia / fair_value) * 100
            else:
                diferencia = None
                pct_arbitraje = None

            iid = f"cedear:{cedear_ticker}"
            values = (
                cedear_ticker,
                self._fmt_price(cedear_price),
                self._fmt_price(stock_price),
                self._fmt_ratio(current_ccl_unique),
                self._fmt_ratio_activo(conversion_ratio),
                self._fmt_price(fair_value),
                self._fmt_price(diferencia),
                self._fmt_pct(pct_arbitraje),
                now if (cedear_price is not None or stock_price is not None) else "--"
            )
            
            if self.cedears_tree.exists(iid):
                self.cedears_tree.item(iid, values=values)
                
                # Colorear fila según arbitraje
                if pct_arbitraje is not None:
                    if pct_arbitraje > 0:
                        self.cedears_tree.tag_configure("positive", foreground="red")
                        self.cedears_tree.item(iid, tags=("positive",))
                    elif pct_arbitraje < 0:
                        self.cedears_tree.tag_configure("negative", foreground="green")
                        self.cedears_tree.item(iid, tags=("negative",))

        # Actualizar tabla de bonos soberanos
        mep_values = []
        ccl_values = []
        live_bonds = 0
        for bond in SOVEREIGN_BONDS:
            local_price = self.market_hub.get_price(bond)
            dolar_mep = self.market_hub.get_price(f"{bond}D")
            dolar_ccl = self.market_hub.get_price(f"{bond}C")
            mep = safe_div(local_price, dolar_mep)
            ccl = safe_div(local_price, dolar_ccl)
            if mep is not None:
                mep_values.append(mep)
            if ccl is not None:
                ccl_values.append(ccl)
            if any(value is not None for value in (local_price, dolar_mep, dolar_ccl)):
                live_bonds += 1

            values = (
                bond,
                self._fmt_price(local_price),
                self._fmt_price(dolar_mep),
                self._fmt_price(dolar_ccl),
                self._fmt_ratio(mep),
                self._fmt_ratio(ccl),
                now if any(value is not None for value in (mep, ccl)) else "--",
            )
            self.sovereign_tree.item(f"bond:{bond}", values=values)

        avg_mep = sum(mep_values) / len(mep_values) if mep_values else None
        avg_ccl = sum(ccl_values) / len(ccl_values) if ccl_values else None
        self.avg_mep_var.set(f"Promedio MEP: {self._fmt_ratio(avg_mep)}")
        self.avg_ccl_for_cedears_var.set(f"Promedio CCL: {self._fmt_ratio(avg_ccl)}")
        self.live_count_var.set(f"Bonos con datos: {live_bonds}/{len(SOVEREIGN_BONDS)}")

        # ── Guardar registros MEP/CCL ─────────────────────────────────────────
        if avg_mep is not None or avg_ccl is not None:
            ahora = datetime.now()
            hora  = ahora.hour
            minuto = ahora.minute

            # Resetear flag de cierre a medianoche para el día siguiente
            if hora == 0 and minuto == 0:
                self._cierre_guardado_hoy = False

            # ── Registro intradiario: cada minuto de 10:25 a 18:00 ───────────
            horario_operativo = (hora == 10 and minuto >= 25) or (11 <= hora <= 17) or (hora == 18 and minuto == 0)

            minuto_actual = ahora.strftime("%Y-%m-%d %H:%M")
            if horario_operativo and minuto_actual != self._ultimo_minuto_guardado:
                try:
                    self.database_manager.save_mep_ccl(
                        avg_mep, avg_ccl,
                        num_bonos=live_bonds,
                        fuente="intradiario",
                    )
                    self._ultimo_minuto_guardado = minuto_actual
                except Exception:
                    pass

            # ── Registro histórico: una sola vez a las 18:00 ─────────────────
            if hora == 18 and not self._cierre_guardado_hoy:
                try:
                    self.database_manager.save_mep_ccl(
                        avg_mep, avg_ccl,
                        num_bonos=live_bonds,
                        fuente="historico",
                    )
                    self._cierre_guardado_hoy = True
                except Exception:
                    pass

    def _fmt_price(self, value):
        """Formatea precio."""
        if value is None:
            return "--"
        try:
            return f"{value:,.2f}"
        except:
            return "--"

    def _fmt_ratio(self, value):
        """Formatea ratio."""
        if value is None:
            return "--"
        try:
            return f"{value:,.2f}"
        except:
            return "--"

    def _fmt_ratio_activo(self, value):
        """Formatea ratio."""
        if value is None:
            return "--"
        try:
            return f"{value:,.1f}"
        except:
            return "--"

    def _fmt_pct(self, value):
         """Formatea porcentaje."""
         if value is None:
             return "--"
         try:
             return f"{value:,.2f}%"
         except:
             return "--"

    def _schedule_yfinance_retry(self):
         """
         Programa reintentos automáticos de yfinance cada 5 segundos.
         Esto asegura que si un ticker no se obtuvo, se reintentará.
         """
         def retry_pending():
             if self.yfinance_retry_pending:
                 for ticker in list(self.yfinance_retry_pending):
                     self.yfinance_fetcher.get_price_async(ticker, self._on_yfinance_price)
             
             # Programar el próximo reintento en 5 segundos
             try:
                 self.root.after(5000, retry_pending)
             except RuntimeError:
                 # Widget destruido
                 pass
         
         # Iniciar reintentos
         self.root.after(5000, retry_pending)

    def cleanup(self):
         """Limpia recursos."""
         self.market_hub.unregister_consumer(self.consumer_name)


class ArbitrajesWorkspaceApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Arbitrajes + Ratios + Mercado")
        self.root.geometry("1540x940")

        self.market_hub = LiveMarketHub(root)
        
        # Inicializar gestor de base de datos
        db_path = ROOT_DIR / "quant" / "cedears.db"
        self.database_manager = DatabaseManager(str(db_path))
        
        # Inicializar cargador de ratios
        ratios_path = ROOT_DIR / "quant" / "ratios.xlsx"
        self.ratios_loader = RatiosLoader(str(ratios_path))
        
        # Inicializar fetcher de yfinance
        self.yfinance_fetcher = YFinancePriceFetcher(tk_root=root)

        self.notebook = ctk.CTkTabview(root, anchor="nw")
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        for tab_name in ["Arbitrajes","Ratios","Mercado","Mancuso","Mancuso USD","Intradiario","Calculadora"]:
            self.notebook.add(tab_name)

        tab_arbitrajes  = self.notebook.tab("Arbitrajes")
        tab_ratios      = self.notebook.tab("Ratios")
        tab_mercado     = self.notebook.tab("Mercado")
        tab_mancuso     = self.notebook.tab("Mancuso")
        tab_mancuso_usd = self.notebook.tab("Mancuso USD")
        tab_intradiario = self.notebook.tab("Intradiario")
        tab_calculadora = self.notebook.tab("Calculadora")

        self.cedears_panel = CedearsPanel(
            tab_arbitrajes, 
            market_hub=self.market_hub,
            database_manager=self.database_manager,
            ratios_loader=self.ratios_loader,
            yfinance_fetcher=self.yfinance_fetcher,
        )
        self.ratios_panel = RatioLokoV2Dashboard(
            tab_ratios,
            market_hub=self.market_hub,
            standalone=False,
        )
        self.mancuso_panel = MancusoApp(
            tab_mancuso,
            market_hub=self.market_hub,
            standalone=False,
        )
        self.mancuso_panel_usd = MancusoAppUSD(
            tab_mancuso_usd,
            market_hub=self.market_hub,
            standalone=False,
        )
        self.intradiario = IntradiarioApp(tab_intradiario, market_hub=self.market_hub, standalone=False)
        self.calculadora = CalculadoraPanel(tab_calculadora)
        self.market_panel = MarketPanel(tab_mercado, self.market_hub)
        self.market_panel.set_active(False)

        self.notebook.configure(command=self._on_tab_changed)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _on_tab_changed(self, _event=None):
        current_label = self.notebook.get()
        self.market_panel.set_active(current_label == "Mercado")

    def on_close(self):
        self.cedears_panel.cleanup()
        self.ratios_panel.cleanup()
        # self.ratio_panel.cleanup()
        self.market_panel.cleanup()
        self.database_manager.close()
        self.market_hub.close()
        self.intradiario.cleanup()
        self.root.quit()
        self.root.destroy()


if __name__ == "__main__":
    root = ctk.CTk()
    app = ArbitrajesWorkspaceApp(root)
    root.mainloop()