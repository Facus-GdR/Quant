"""
MarketPanel — versión profesional estilo Matriz OMS
─────────────────────────────────────────────────────
• Columnas completas: Bid / Ask, Precio, Var %, Volumen,
  Máximo, Mínimo, Apertura, Cierre anterior, Hora
• Flash de color (verde / rojo) al actualizar precio
• Color de fila según sube / baja respecto al cierre anterior
• Columnas ordenables por clic en el header
• Resaltado automático de mejores oportunidades (|Var %| configurable)
• Pestañas por tipo de instrumento + watchlists personalizables (JSON)
"""

import json
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk, simpledialog, messagebox

from market_catalog import MarketCatalog

# ── Configuración visual ──────────────────────────────────────────────────
REDRAW_INTERVAL_MS   = 200    # flush de precios cada 200 ms
FLASH_DURATION_MS    = 450    # duración del flash al actualizar
OPP_THRESHOLD_PCT    = 3.0    # |var%| mínima para resaltar oportunidades
WATCHLISTS_FILE      = Path(__file__).resolve().parent.parent / "watchlists_custom.json"

# Colores
CLR_UP          = "#d4edda"   # verde claro — precio subió
CLR_DOWN        = "#f8d7da"   # rojo claro  — precio bajó
CLR_NEUTRAL     = ""          # color por defecto del tema
CLR_FLASH_UP    = "#28a745"   # verde brillante — flash subida
CLR_FLASH_DOWN  = "#dc3545"   # rojo brillante  — flash bajada
CLR_OPPORTUNITY = "#fff3cd"   # amarillo — oportunidad destacada
CLR_HEADER_SORT = "#e8f0fe"   # azul muy suave — columna ordenada

# Columnas: (id, label, ancho, anchor, tipo_sort)
COLUMNS = [
    ("ticker",     "Ticker",      110,  "center", "str"),
    ("bid",        "Bid",          85,  "center", "num"),
    ("ask",        "Ask",          85,  "center", "num"),
    ("precio",     "Precio",       90,  "center", "num"),
    ("variacion",  "Var %",        75,  "center", "num"),
    ("maximo",     "Máximo",       85,  "center", "num"),
    ("minimo",     "Mínimo",       85,  "center", "num"),
    ("apertura",   "Apertura",     85,  "center", "num"),
    ("cierre_ant", "Cierre ant.",  90,  "center", "num"),
    ("volumen",    "Volumen",     100,  "center", "num"),
    ("hora",       "Hora",         70,  "center", "str"),
]
COL_IDS = [c[0] for c in COLUMNS]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _fmt(value, kind="num", decimals=2):
    if value is None:
        return "--"
    if kind == "num":
        if abs(value) >= 1_000_000:
            return f"{value/1_000_000:.2f}M"
        if abs(value) >= 1_000:
            return f"{value:,.{decimals}f}"
        return f"{value:,.{decimals}f}"
    if kind == "pct":
        return f"{value:+.2f}%"
    if kind == "time":
        return value.strftime("%H:%M:%S") if isinstance(value, datetime) else str(value)
    return str(value)


def _row_values(state: dict) -> list:
    """Convierte un state dict en la lista de valores para el Treeview."""
    return [
        state.get("ticker", ""),
        _fmt(state.get("bid")),
        _fmt(state.get("ask")),
        _fmt(state.get("precio")),
        _fmt(state.get("variacion"), "pct") if state.get("variacion") is not None else "--",
        _fmt(state.get("maximo")),
        _fmt(state.get("minimo")),
        _fmt(state.get("apertura")),
        _fmt(state.get("cierre_ant")),
        _fmt(state.get("volumen"), "num", 0),
        _fmt(state.get("hora"), "time"),
    ]


def _sort_key(state: dict, col_id: str, col_type: str):
    v = state.get(col_id)
    if col_type == "num":
        return v if v is not None else float("-inf")
    return str(v or "").lower()


# ─────────────────────────────────────────────────────────────────────────────
# Leaf panel (una pestaña de instrumentos)
# ─────────────────────────────────────────────────────────────────────────────

class MarketLeafPanel:
    def __init__(self, parent, title, tickers, market_hub, description_getter,
                 on_filter_change=None):
        self.title              = title
        self.all_tickers        = list(tickers)
        self.market_hub         = market_hub
        self.description_getter = description_getter
        self.on_filter_change   = on_filter_change

        # Estado interno
        self._states: dict[str, dict]  = {}   # ticker → state snapshot
        self._prev_prices: dict[str, float] = {}
        self._pending: dict[str, dict] = {}   # pendiente de flush
        self._redraw_scheduled = False
        self._sort_col         = None
        self._sort_reverse     = False

        self.frame      = ttk.Frame(parent, padding=4)
        self.filter_var = tk.StringVar()
        self.status_var = tk.StringVar(value=f"{title}: {len(self.all_tickers)} activos")
        self.opp_var    = tk.StringVar(value=str(OPP_THRESHOLD_PCT))

        self._build_ui()
        self._populate_initial()

    # ── UI ───────────────────────────────────────────────────────────────────

    def _build_ui(self):
        # Barra de controles
        ctrl = ttk.Frame(self.frame)
        ctrl.pack(fill=tk.X, pady=(0, 4))

        ttk.Label(ctrl, text="Filtro:").pack(side=tk.LEFT)
        entry = ttk.Entry(ctrl, textvariable=self.filter_var, width=20)
        entry.pack(side=tk.LEFT, padx=(2, 10))
        entry.bind("<KeyRelease>", lambda _: self._on_filter())

        ttk.Label(ctrl, text="Oport. |Var%| ≥").pack(side=tk.LEFT)
        ttk.Entry(ctrl, textvariable=self.opp_var, width=5).pack(side=tk.LEFT, padx=(2, 10))

        ttk.Label(ctrl, textvariable=self.status_var,
                  foreground="gray").pack(side=tk.LEFT, padx=10)

        # Leyenda colores
        for text, color in [("▲ Sube", CLR_UP), ("▼ Baja", CLR_DOWN),
                             ("★ Oport.", CLR_OPPORTUNITY)]:
            lbl = tk.Label(ctrl, text=text, background=color, padx=4, pady=1,
                           relief="solid", bd=1, font=("Arial", 8))
            lbl.pack(side=tk.RIGHT, padx=3)

        # Treeview
        tree_frame = ttk.Frame(self.frame)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(
            tree_frame,
            columns=COL_IDS,
            show="headings",
            height=26,
            selectmode="extended",
        )

        # Headers con sorting
        for col_id, label, width, anchor, col_type in COLUMNS:
            self.tree.heading(
                col_id, text=label,
                command=lambda c=col_id, t=col_type: self._sort_by(c, t),
            )
            self.tree.column(col_id, width=width,
                             anchor=tk.W if anchor == "w" else tk.CENTER,
                             minwidth=40)

        # Tags de color
        self.tree.tag_configure("up",          background=CLR_UP)
        self.tree.tag_configure("down",        background=CLR_DOWN)
        self.tree.tag_configure("neutral",     background=CLR_NEUTRAL)
        self.tree.tag_configure("flash_up",    background=CLR_FLASH_UP,   foreground="white")
        self.tree.tag_configure("flash_down",  background=CLR_FLASH_DOWN, foreground="white")
        self.tree.tag_configure("opportunity", background=CLR_OPPORTUNITY)
        self.tree.tag_configure("opp_up",      background=CLR_OPPORTUNITY)
        self.tree.tag_configure("opp_down",    background=CLR_OPPORTUNITY)

        scroll_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL,   command=self.tree.yview)
        scroll_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

    def _populate_initial(self):
        """Inserta todas las filas con datos ya cacheados en el hub."""
        for ticker in self.all_tickers:
            state = self.market_hub.get_state(ticker) or {"ticker": ticker}
            self._states[ticker] = state
            desc = self.description_getter(ticker)
            iid  = f"t:{ticker}"
            tag  = self._row_tag(state)
            self.tree.insert("", tk.END, iid=iid,
                             values=_row_values(state), tags=(tag,))
        self._update_status()

    # ── Sorting ──────────────────────────────────────────────────────────────

    def _sort_by(self, col_id: str, col_type: str):
        if self._sort_col == col_id:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_col    = col_id
            self._sort_reverse = False

        # Indicador visual en header
        for c, label, *_ in COLUMNS:
            arrow = ""
            if c == col_id:
                arrow = " ▲" if not self._sort_reverse else " ▼"
            self.tree.heading(c, text=label + arrow)

        visible = self._visible_tickers()
        visible.sort(
            key=lambda t: _sort_key(self._states.get(t, {}), col_id, col_type),
            reverse=self._sort_reverse,
        )

        # Reordenar filas sin redibujar todo
        for idx, ticker in enumerate(visible):
            self.tree.move(f"t:{ticker}", "", idx)

    # ── Filtro ───────────────────────────────────────────────────────────────

    def _on_filter(self):
        text = self.filter_var.get().strip().upper()
        for ticker in self.all_tickers:
            iid  = f"t:{ticker}"
            show = not text or text in ticker
            if show and not self.tree.exists(iid):
                state = self._states.get(ticker, {"ticker": ticker})
                self.tree.insert("", tk.END, iid=iid,
                                 values=_row_values(state),
                                 tags=(self._row_tag(state),))
            elif not show and self.tree.exists(iid):
                self.tree.detach(iid)
        self._update_status()
        if self.on_filter_change:
            self.on_filter_change()

    def _visible_tickers(self) -> list[str]:
        return [iid.replace("t:", "") for iid in self.tree.get_children()]

    def _update_status(self):
        visible = len(self._visible_tickers())
        self.status_var.set(f"{self.title}: {visible} de {len(self.all_tickers)} activos")

    # ── Callbacks del hub ────────────────────────────────────────────────────

    def on_tick(self, ticker: str, state: dict):
        """
        Llamado desde MarketPanel._on_price (hilo Tk) con el state completo.
        Acumula y schedula flush.
        """
        self._pending[ticker] = state
        if not self._redraw_scheduled:
            self._redraw_scheduled = True
            try:
                self.frame.after(REDRAW_INTERVAL_MS, self._flush)
            except Exception:
                pass

    def _flush(self):
        self._redraw_scheduled = False
        pending = dict(self._pending)
        self._pending.clear()

        try:
            opp_threshold = float(self.opp_var.get())
        except ValueError:
            opp_threshold = OPP_THRESHOLD_PCT

        for ticker, state in pending.items():
            iid = f"t:{ticker}"
            if not self.tree.exists(iid):
                continue

            self._states[ticker] = state
            desc = self.description_getter(ticker)
            self.tree.item(iid, values=_row_values(state))

            # ── Flash de color ───────────────────────────────────────
            prev  = self._prev_prices.get(ticker)
            price = state.get("precio")
            if price is not None and prev is not None and price != prev:
                flash_tag = "flash_up" if price > prev else "flash_down"
                base_tag  = self._row_tag(state, opp_threshold)
                self.tree.item(iid, tags=(flash_tag,))
                self.frame.after(
                    FLASH_DURATION_MS,
                    lambda i=iid, t=base_tag: self._revert_tag(i, t),
                )
            else:
                self.tree.item(iid, tags=(self._row_tag(state, opp_threshold),))

            if price is not None:
                self._prev_prices[ticker] = price

    def _revert_tag(self, iid: str, tag: str):
        if self.tree.exists(iid):
            self.tree.item(iid, tags=(tag,))

    # ── Tag de fila ──────────────────────────────────────────────────────────

    def _row_tag(self, state: dict, opp_threshold: float = OPP_THRESHOLD_PCT) -> str:
        var = state.get("variacion")
        if var is not None and abs(var) >= opp_threshold:
            return "opportunity"
        precio     = state.get("precio")
        cierre_ant = state.get("cierre_ant")
        apertura   = state.get("apertura")
        ref = cierre_ant or apertura
        if precio is not None and ref is not None:
            if precio > ref:
                return "up"
            if precio < ref:
                return "down"
        return "neutral"

    def visible_tickers(self) -> list[str]:
        return self._visible_tickers()

    def update_tickers(self, tickers: list[str]):
        """Reemplaza el listado de tickers (para watchlists editables)."""
        # Borrar filas que ya no están
        for ticker in list(self.all_tickers):
            if ticker not in tickers:
                iid = f"t:{ticker}"
                if self.tree.exists(iid):
                    self.tree.delete(iid)
        # Agregar nuevas
        for ticker in tickers:
            if ticker not in self.all_tickers:
                state = self.market_hub.get_state(ticker) or {"ticker": ticker}
                self._states[ticker] = state
                desc = self.description_getter(ticker)
                iid  = f"t:{ticker}"
                if not self.tree.exists(iid):
                    self.tree.insert("", tk.END, iid=iid,
                                     values=_row_values(state),
                                     tags=(self._row_tag(state),))
        self.all_tickers = list(tickers)
        self._update_status()


# ─────────────────────────────────────────────────────────────────────────────
# Panel de watchlist personalizable
# ─────────────────────────────────────────────────────────────────────────────

class CustomWatchlistPanel:
    """
    Permite crear / editar watchlists personalizadas guardadas en JSON.
    Cada watchlist es un MarketLeafPanel dentro de un sub-notebook.
    """

    def __init__(self, parent, market_hub, description_getter):
        self.market_hub         = market_hub
        self.description_getter = description_getter
        self._watchlists: dict[str, list[str]] = {}   # nombre → [tickers]
        self._leaves: dict[str, MarketLeafPanel] = {}

        self.frame = ttk.Frame(parent)
        self._load_from_disk()
        self._build_ui()

    def _build_ui(self):
        # Botones de gestión
        btn_bar = ttk.Frame(self.frame)
        btn_bar.pack(fill=tk.X, padx=6, pady=4)

        ttk.Button(btn_bar, text="+ Nueva lista",
                   command=self._new_list).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_bar, text="✎ Renombrar",
                   command=self._rename_list).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_bar, text="✕ Eliminar lista",
                   command=self._delete_list).pack(side=tk.LEFT, padx=2)
        ttk.Separator(btn_bar, orient=tk.VERTICAL).pack(side=tk.LEFT, padx=6, fill=tk.Y)
        ttk.Button(btn_bar, text="+ Agregar ticker",
                   command=self._add_ticker).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_bar, text="− Quitar ticker",
                   command=self._remove_ticker).pack(side=tk.LEFT, padx=2)

        # Sub-notebook con las listas
        self.notebook = ttk.Notebook(self.frame)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        for name, tickers in self._watchlists.items():
            self._add_tab(name, tickers)

    # ── Gestión de listas ────────────────────────────────────────────────────

    def _add_tab(self, name: str, tickers: list[str]):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text=name)
        leaf = MarketLeafPanel(tab, name, tickers,
                               self.market_hub, self.description_getter)
        leaf.frame.pack(fill=tk.BOTH, expand=True)
        self._leaves[name] = leaf

    def _current_name(self) -> str | None:
        sel = self.notebook.select()
        if not sel:
            return None
        return self.notebook.tab(sel, "text")

    def _new_list(self):
        name = simpledialog.askstring("Nueva lista", "Nombre de la watchlist:",
                                      parent=self.frame)
        if not name or name in self._watchlists:
            if name in self._watchlists:
                messagebox.showwarning("Atención", f'La lista "{name}" ya existe.')
            return
        self._watchlists[name] = []
        self._add_tab(name, [])
        self._save_to_disk()

    def _rename_list(self):
        name = self._current_name()
        if not name:
            return
        new_name = simpledialog.askstring("Renombrar", "Nuevo nombre:",
                                          initialvalue=name, parent=self.frame)
        if not new_name or new_name == name:
            return
        tickers = self._watchlists.pop(name)
        self._watchlists[new_name] = tickers
        # Recrear tab (no hay rename directo en ttk.Notebook)
        sel_idx = self.notebook.index(self.notebook.select())
        tab = list(self.notebook.tabs())[sel_idx]
        self.notebook.forget(tab)
        del self._leaves[name]
        self._add_tab(new_name, tickers)
        self._save_to_disk()

    def _delete_list(self):
        name = self._current_name()
        if not name:
            return
        if not messagebox.askyesno("Confirmar", f'¿Eliminar la lista "{name}"?'):
            return
        sel_idx = self.notebook.index(self.notebook.select())
        tab = list(self.notebook.tabs())[sel_idx]
        self.notebook.forget(tab)
        del self._leaves[name]
        del self._watchlists[name]
        self._save_to_disk()

    def _add_ticker(self):
        name = self._current_name()
        if not name:
            messagebox.showwarning("Atención", "Primero creá o seleccioná una lista.")
            return
        ticker = simpledialog.askstring("Agregar ticker", "Ticker (ej: GGAL):",
                                        parent=self.frame)
        if not ticker:
            return
        ticker = ticker.strip().upper()
        tickers = self._watchlists[name]
        if ticker in tickers:
            messagebox.showinfo("Info", f"{ticker} ya está en la lista.")
            return
        tickers.append(ticker)
        self._leaves[name].update_tickers(list(tickers))
        self._save_to_disk()
        # Suscribir el nuevo ticker
        self.market_hub.update_tickers(f"custom:{name}", tickers)

    def _remove_ticker(self):
        name = self._current_name()
        if not name:
            return
        leaf = self._leaves.get(name)
        if not leaf:
            return
        sel = leaf.tree.selection()
        if not sel:
            messagebox.showwarning("Atención", "Seleccioná un ticker en la tabla primero.")
            return
        for iid in sel:
            ticker = leaf.tree.set(iid, "ticker")
            if ticker and ticker in self._watchlists[name]:
                self._watchlists[name].remove(ticker)
        leaf.update_tickers(list(self._watchlists[name]))
        self._save_to_disk()
        self.market_hub.update_tickers(f"custom:{name}", self._watchlists[name])

    # ── Persistencia ─────────────────────────────────────────────────────────

    def _save_to_disk(self):
        try:
            with open(WATCHLISTS_FILE, "w", encoding="utf-8") as f:
                json.dump(self._watchlists, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _load_from_disk(self):
        try:
            if WATCHLISTS_FILE.exists():
                with open(WATCHLISTS_FILE, encoding="utf-8") as f:
                    self._watchlists = json.load(f)
        except Exception:
            self._watchlists = {}

    # ── on_tick para despacho desde MarketPanel ──────────────────────────────

    def on_tick(self, ticker: str, state: dict):
        for leaf in self._leaves.values():
            if ticker in leaf.all_tickers:
                leaf.on_tick(ticker, state)

    def all_subscribed_tickers(self) -> list[str]:
        tickers = set()
        for t in self._watchlists.values():
            tickers.update(t)
        return list(tickers)


# ─────────────────────────────────────────────────────────────────────────────
# MarketPanel principal
# ─────────────────────────────────────────────────────────────────────────────

class MarketPanel:
    def __init__(self, parent, market_hub):
        self.parent        = parent
        self.root          = parent.winfo_toplevel()
        self.market_hub    = market_hub
        self.consumer_name = f"mercado:{id(self)}"
        self.catalog       = MarketCatalog(market_hub)
        self.catalog.load()
        self.leaves: dict[str, MarketLeafPanel] = {}
        self.active        = False

        self.frame      = ttk.Frame(parent, padding=4)
        self.frame.pack(fill=tk.BOTH, expand=True)
        self.status_var = tk.StringVar(value="Mercado listo — abrí la pestaña para cargar precios")

        self._build_ui()

        # Registrar con lista vacía; se suscribe al activar la tab
        self.market_hub.register_consumer(
            self.consumer_name,
            on_price=self._on_price,
            on_raw_data=self._on_raw_data,
            on_status=self._on_status,
            tickers=[],
        )

    # ── UI ───────────────────────────────────────────────────────────────────

    def _build_ui(self):
        ttk.Label(self.frame, textvariable=self.status_var,
                  foreground="gray").pack(anchor="w", pady=(0, 4))

        self.market_notebook = ttk.Notebook(self.frame)
        self.market_notebook.pack(fill=tk.BOTH, expand=True)

        # ── Pestaña Acciones (sub-notebook) ──────────────────────────────
        acciones_tab = ttk.Frame(self.market_notebook)
        self.market_notebook.add(acciones_tab, text="Acciones")
        self.actions_notebook = ttk.Notebook(acciones_tab)
        self.actions_notebook.pack(fill=tk.BOTH, expand=True)

        lider_tab   = ttk.Frame(self.actions_notebook)
        general_tab = ttk.Frame(self.actions_notebook)
        self.actions_notebook.add(lider_tab,   text="Líder")
        self.actions_notebook.add(general_tab, text="General")

        self._make_leaf("acciones_lider",   "Acciones Líder",           lider_tab)
        self._make_leaf("acciones_general", "Acciones General",         general_tab)

        # ── Resto de pestañas ─────────────────────────────────────────────
        for key, label in [
            ("renta_fija", "Renta Fija"),
            ("letras",     "Letras"),
            ("cauciones",  "Cauciones"),
            ("cedears",    "Cedears"),
            ("ons",        "Obligaciones Negociables"),
        ]:
            tab = ttk.Frame(self.market_notebook)
            self.market_notebook.add(tab, text=label)
            self._make_leaf(key, label, tab)

        # ── Pestaña Mis Listas ────────────────────────────────────────────
        custom_tab = ttk.Frame(self.market_notebook)
        self.market_notebook.add(custom_tab, text="★ Mis Listas")
        self.custom_panel = CustomWatchlistPanel(
            custom_tab, self.market_hub, self.catalog.get_description,
        )
        self.custom_panel.frame.pack(fill=tk.BOTH, expand=True)

        self.market_notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.actions_notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _make_leaf(self, key: str, label: str, parent):
        leaf = MarketLeafPanel(
            parent, label,
            self.catalog.get_tickers(key),
            self.market_hub,
            self.catalog.get_description,
            on_filter_change=self.refresh_active_filter,
        )
        leaf.frame.pack(fill=tk.BOTH, expand=True)
        self.leaves[key] = leaf

    # ── Routing de tabs ──────────────────────────────────────────────────────

    def _active_key(self) -> str | None:
        sel = self.market_notebook.select()
        if not sel:
            return None
        label = self.market_notebook.tab(sel, "text")
        if "Acciones" in label:
            sub = self.actions_notebook.tab(self.actions_notebook.select(), "text")
            return "acciones_lider" if "Líder" in sub else "acciones_general"
        if "Mis Listas" in label:
            return "__custom__"
        mapping = {
            "Renta Fija":              "renta_fija",
            "Letras":                  "letras",
            "Cauciones":               "cauciones",
            "Cedears":                 "cedears",
            "Obligaciones Negociables":"ons",
        }
        return mapping.get(label)

    def current_tickers(self) -> list[str]:
        if not self.active:
            return []
        key = self._active_key()
        if key == "__custom__":
            return self.custom_panel.all_subscribed_tickers()
        leaf = self.leaves.get(key)
        return leaf.visible_tickers() if leaf else []

    # ── Callbacks ────────────────────────────────────────────────────────────

    def _on_tab_changed(self, _event=None):
        self.market_hub.update_tickers(self.consumer_name, self.current_tickers())

    def _on_status(self, message: str):
        self.status_var.set(message)

    def _on_price(self, ticker: str, price: float):
        """
        Callback ligero — solo activa el leaf activo con el price simple.
        El estado completo llega por _on_raw_data.
        """
        pass   # toda la lógica va por on_raw_data

    def _on_raw_data(self, ticker: str, state: dict):
        """
        Recibe state completo desde _flush_ui (hilo Tk).
        Despacha al leaf activo y al panel de listas personalizadas.
        """
        if not self.active:
            return

        key  = self._active_key()
        if key == "__custom__":
            self.custom_panel.on_tick(ticker, state)
        else:
            leaf = self.leaves.get(key)
            if leaf and ticker in leaf.all_tickers:
                leaf.on_tick(ticker, state)

    def refresh_active_filter(self):
        key = self._active_key()
        if key and key != "__custom__":
            leaf = self.leaves.get(key)
            if leaf:
                leaf._on_filter()
        self.market_hub.update_tickers(self.consumer_name, self.current_tickers())

    def set_active(self, active: bool):
        self.active = active
        if active:
            self.status_var.set("Cargando precios…")
            self.market_hub.update_tickers(self.consumer_name, self.current_tickers())
        else:
            self.status_var.set("Mercado en espera — abrí la pestaña para cargar precios")
            self.market_hub.update_tickers(self.consumer_name, [])

    def cleanup(self):
        self.market_hub.unregister_consumer(self.consumer_name)