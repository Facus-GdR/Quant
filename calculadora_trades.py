"""
calculadora_trades.py
──────────────────────
Calculadora de trades con desglose completo de costos.
"""

import tkinter as tk
from tkinter import ttk

INTRA   = 0.00075
NORMAL  = 0.0015
DM_ACC  = 0.0002
DN_ACC  = 0.0003
IVA     = 0.21
DM_BON  = 0.000025

CLR_INPUT     = "#f0f0f0"
CLR_YELLOW    = "#fff3cd"
CLR_YELLOW_FG = "#7a6000"
CLR_GREEN     = "#1a7a4a"
CLR_RED       = "#c0392b"
CLR_NEUTRAL   = "#999999"
CLR_HDR_ACC   = "#d85a30"
CLR_HDR_BON   = "#185fa5"
CLR_SUB_BG    = "#f7f7f7"
CLR_GRID_BG   = "#ffffff"
CLR_BORDER    = "#dddddd"
CLR_HDR_ROW   = "#e8e8e8"
CLR_CALC      = "#f0f4ff"
CLR_CALC_FG   = "#334"
CLR_ROW_BUY   = "#fafffe"
CLR_ROW_SELL  = "#fffafa"


def _fmt(val: float) -> str:
    return f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def _fmtpct(val: float) -> str:
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.2f} %".replace(".", ",")


class CalculadoraPanel:

    PAD = 10

    # Columnas: (id, encabezado, ancho_chars, tipo)
    # tipo: "input" | "calc" | "total"
    COLS_ACC = [
        ("qty",    "Cantidad",   8,  "input"),
        ("side",   "",           6,  "label"),
        ("precio", "Precio",    11,  "input"),
        ("neto",   "Neto",      13,  "calc"),
        ("aran",   "Arancel",   12,  "calc"),
        ("dm",     "D. Mercado",12,  "calc"),
        ("dn",     "D. Neg.",   12,  "calc"),
        ("iva",    "IVA",       12,  "calc"),
        ("total",  "Total",     15,  "total"),
    ]
    COLS_BON = [
        ("qty",    "Cantidad",   8,  "input"),
        ("side",   "",           6,  "label"),
        ("precio", "Precio",    11,  "input"),
        ("neto",   "Neto",      13,  "calc"),
        ("aran",   "Arancel",   12,  "calc"),
        ("dm",     "D. Mercado",14,  "calc"),
        ("dn",     "—",         10,  "calc"),
        ("iva",    "—",         10,  "calc"),
        ("total",  "Total",     15,  "total"),
    ]

    def __init__(self, parent):
        self.parent = parent
        self._vars = {}
        self._res  = {}

        # Canvas centrado: el contenido se centra al redimensionar la ventana
        canvas = tk.Canvas(parent, bg="#ebebeb", highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)
        outer = tk.Frame(canvas, bg="#ebebeb")
        win_id = canvas.create_window((0, 0), window=outer, anchor="nw")

        def _center(e=None):
            canvas.update_idletasks()
            cw = canvas.winfo_width()
            ch = canvas.winfo_height()
            fw = outer.winfo_reqwidth()
            fh = outer.winfo_reqheight()
            x  = max(0, (cw - fw) // 2)
            y  = max(0, (ch - fh) // 2)
            canvas.coords(win_id, x, y)
            canvas.configure(scrollregion=canvas.bbox("all"))

        outer.bind("<Configure>", _center)
        canvas.bind("<Configure>", _center)

        self._build_section(outer, "ACCIONES", CLR_HDR_ACC,
                            [("Intradiario", "ai"), ("Normal", "an")],
                            self.COLS_ACC, is_bond=False)

        tk.Frame(outer, height=8, bg="#ebebeb").pack(anchor="w")

        self._build_section(outer, "BONOS", CLR_HDR_BON,
                            [("Intradiario", "bi"), ("Normal", "bn")],
                            self.COLS_BON, is_bond=True)

        self._recalcular()

    # ── Sección ───────────────────────────────────────────────────────────────

    def _build_section(self, parent, title, color, subtypes, cols, is_bond):
        wrap = tk.Frame(parent, bg=CLR_GRID_BG,
                        highlightbackground=CLR_BORDER,
                        highlightthickness=1)
        wrap.pack(anchor="w")

        tk.Label(wrap, text=title, bg=color, fg="white",
                 font=("Arial", 11, "bold"), pady=7,
                 anchor="center").pack(fill="x")

        body = tk.Frame(wrap, bg=CLR_GRID_BG)
        body.pack(anchor="w")

        table_frame = tk.Frame(body, bg=CLR_GRID_BG)
        table_frame.pack(side="left", padx=10, pady=6)

        for lbl, prefix in subtypes:
            self._build_subtype(table_frame, lbl, prefix, cols, is_bond)

        tk.Frame(body, width=1, bg=CLR_BORDER).pack(side="left", fill="y")

        res_frame = tk.Frame(body, bg=CLR_GRID_BG, width=240)
        res_frame.pack(side="left", fill="y", padx=10, pady=6)
        res_frame.pack_propagate(False)

        for i, (lbl, prefix) in enumerate(subtypes):
            if i > 0:
                tk.Frame(res_frame, height=1, bg=CLR_BORDER).pack(fill="x", pady=4)
            self._build_result_block(res_frame, lbl, prefix)

    # ── Sub-tabla ─────────────────────────────────────────────────────────────

    def _build_subtype(self, parent, label, prefix, cols, is_bond):
        # Sub-título
        sub = tk.Frame(parent, bg=CLR_SUB_BG,
                       highlightbackground=CLR_BORDER,
                       highlightthickness=1)
        sub.pack(anchor="w", pady=(5, 0))
        tk.Label(sub, text=label, bg=CLR_SUB_BG,
                 font=("Arial", 9, "bold"), fg="#555",
                 anchor="center", pady=3).pack(fill="x", expand=True)

        grid = tk.Frame(parent, bg=CLR_GRID_BG,
                        highlightbackground=CLR_BORDER,
                        highlightthickness=1)
        grid.pack(anchor="w")

        # Encabezados
        for c, (cid, hdr, w, typ) in enumerate(cols):
            bg = CLR_HDR_ROW
            tk.Label(grid, text=hdr, bg=bg, fg="#555",
                     font=("Arial", 8, "bold"), width=w,
                     anchor="center", pady=3,
                     relief="flat").grid(row=0, column=c,
                                        padx=1, pady=(0,0), sticky="ew")

        # Fila COMPRA (row=1)
        self._build_data_row(grid, prefix, "buy", "Compra", cols, is_bond,
                             row=1, row_bg=CLR_ROW_BUY, side_label="▲ Compra")
        # Fila VENTA (row=2)
        self._build_data_row(grid, prefix, "sell", "Venta", cols, is_bond,
                             row=2, row_bg=CLR_ROW_SELL, side_label="▼ Venta")

    def _build_data_row(self, grid, prefix, side, side_lbl,
                        cols, is_bond, row, row_bg, side_label):
        for c, (cid, hdr, w, typ) in enumerate(cols):

            # Cantidad: solo en fila compra, span=2 filas lo simulamos con merge visual
            if cid == "qty":
                if side == "buy":
                    var = tk.StringVar(value="100")
                    var.trace_add("write", lambda *_, p=prefix: self._recalcular())
                    self._vars[f"{prefix}_qty"] = var
                    e = tk.Entry(grid, textvariable=var, width=w,
                                 bg=CLR_INPUT, justify="center",
                                 font=("Consolas", 10), relief="flat",
                                 highlightthickness=1,
                                 highlightbackground=CLR_BORDER)
                    e.grid(row=row, column=c, rowspan=2 if side=="buy" else 0,
                           padx=1, pady=1, sticky="nsew")
                continue

            if cid == "side":
                fg = "#1a7a4a" if side == "buy" else "#c0392b"
                tk.Label(grid, text=side_label, bg=row_bg, fg=fg,
                         font=("Arial", 8, "bold"), width=w,
                         anchor="center").grid(row=row, column=c,
                                               padx=1, pady=0, sticky="ew")
                continue

            if cid == "precio":
                default = "1.000,00" if side == "buy" else "1.010,00"
                key = f"{prefix}_{side}"
                var = tk.StringVar(value=default)
                var.trace_add("write", lambda *_, p=prefix: self._recalcular())
                self._vars[key] = var
                e = tk.Entry(grid, textvariable=var, width=w,
                             bg=CLR_INPUT, justify="center",
                             font=("Consolas", 10), relief="flat",
                             highlightthickness=1,
                             highlightbackground=CLR_BORDER)
                e.grid(row=row, column=c, padx=1, pady=0, sticky="ew")
                continue

            if cid == "total":
                res_key = f"{prefix}_ic" if side == "buy" else f"{prefix}_in"
                var = self._res.get(res_key)
                if var is None:
                    var = tk.StringVar(value="--")
                    self._res[res_key] = var
                tk.Label(grid, textvariable=var, width=w,
                         bg=CLR_YELLOW, fg=CLR_YELLOW_FG,
                         font=("Consolas", 10, "bold"),
                         anchor="center", pady=4,
                         relief="flat").grid(row=row, column=c,
                                             padx=1, pady=0, sticky="ew")
                continue

            # Columnas de cálculo (dn e iva vacías en bonos)
            is_empty = is_bond and cid in ("dn", "iva")
            res_key = f"{prefix}_{side}_{cid}"
            var = tk.StringVar(value="--" if not is_empty else "—")
            if not is_empty:
                self._res[res_key] = var
            tk.Label(grid, textvariable=var, width=w,
                     bg="#f5f5f5" if is_empty else CLR_CALC,
                     fg="#aaa" if is_empty else CLR_CALC_FG,
                     font=("Consolas", 9),
                     anchor="center", pady=4,
                     relief="flat").grid(row=row, column=c,
                                         padx=1, pady=0, sticky="ew")

    # ── Resultados ────────────────────────────────────────────────────────────

    def _build_result_block(self, parent, label, prefix):
        tk.Label(parent, text=label, bg=CLR_GRID_BG,
                 font=("Arial", 8, "bold"), fg="#777",
                 anchor="center").pack(fill="x", pady=(2, 2))

        row = tk.Frame(parent, bg=CLR_GRID_BG)
        row.pack(fill="x")

        for key, title in [("rs", "Rendimiento $"), ("rp", "Rendimiento %")]:
            col = tk.Frame(row, bg=CLR_GRID_BG)
            col.pack(side="left", expand=True, fill="x", padx=3)
            tk.Label(col, text=title, bg=CLR_GRID_BG,
                     font=("Arial", 8), fg="#888",
                     anchor="center").pack(fill="x")
            var = tk.StringVar(value="--")
            self._res[f"{prefix}_{key}"] = var
            lbl = tk.Label(col, textvariable=var,
                           font=("Arial", 13, "bold"),
                           fg="white", bg=CLR_NEUTRAL,
                           anchor="center", padx=6, pady=8,
                           relief="flat")
            lbl.pack(fill="x")
            self._res[f"{prefix}_{key}_lbl"] = lbl

    # ── Cálculo ───────────────────────────────────────────────────────────────

    def _get(self, key: str) -> float:
        raw = (self._vars.get(key, tk.StringVar()).get()
               .replace(".", "").replace(",", ".")
               .replace("$", "").strip())
        try:
            return float(raw)
        except ValueError:
            return 0.0

    def _recalcular(self):
        self._calc_acciones("ai", INTRA)
        self._calc_acciones("an", NORMAL)
        self._calc_bonos("bi", INTRA)
        self._calc_bonos("bn", NORMAL)

    def _set_calc(self, key, val):
        if key in self._res:
            self._res[key].set(_fmt(val))

    def _calc_acciones(self, prefix, arancel):
        qty  = self._get(f"{prefix}_qty")
        buy  = self._get(f"{prefix}_buy")
        sell = self._get(f"{prefix}_sell")

        nc   = qty * buy
        ar_c = nc * arancel;  dm_c = nc * DM_ACC;  dn_c = nc * DN_ACC
        iva_c = (ar_c + dm_c + dn_c) * IVA
        ic   = nc + ar_c + dm_c + dn_c + iva_c

        nv   = qty * sell
        ar_v = nv * arancel;  dm_v = nv * DM_ACC;  dn_v = nv * DN_ACC
        iva_v = (ar_v + dm_v + dn_v) * IVA
        ineto = nv - ar_v - dm_v - dn_v - iva_v

        for k, v in [("neto", nc), ("aran", ar_c), ("dm", dm_c),
                     ("dn", dn_c), ("iva", iva_c)]:
            self._set_calc(f"{prefix}_buy_{k}", v)
        for k, v in [("neto", nv), ("aran", ar_v), ("dm", dm_v),
                     ("dn", dn_v), ("iva", iva_v)]:
            self._set_calc(f"{prefix}_sell_{k}", v)

        self._set_results(prefix, ic, ineto)

    def _calc_bonos(self, prefix, arancel):
        qty  = self._get(f"{prefix}_qty")
        buy  = self._get(f"{prefix}_buy")
        sell = self._get(f"{prefix}_sell")

        nc   = qty * buy
        ar_c = nc * arancel;  dm_c = nc * DM_BON
        ic   = nc + ar_c + dm_c

        nv   = qty * sell
        ar_v = nv * arancel;  dm_v = nv * DM_BON
        ineto = nv - ar_v - dm_v

        for k, v in [("neto", nc), ("aran", ar_c), ("dm", dm_c)]:
            self._set_calc(f"{prefix}_buy_{k}", v)
        for k, v in [("neto", nv), ("aran", ar_v), ("dm", dm_v)]:
            self._set_calc(f"{prefix}_sell_{k}", v)

        self._set_results(prefix, ic, ineto)

    def _set_results(self, prefix, ic, ineto):
        rs = ineto - ic
        rp = (rs / ic * 100) if ic else 0.0
        self._res[f"{prefix}_ic"].set("$ " + _fmt(ic))
        self._res[f"{prefix}_in"].set("$ " + _fmt(ineto))
        self._res[f"{prefix}_rs"].set("$ " + _fmt(abs(rs)))
        self._res[f"{prefix}_rp"].set(_fmtpct(rp))
        color = CLR_GREEN if rs > 0 else CLR_RED if rs < 0 else CLR_NEUTRAL
        for key in ("rs", "rp"):
            lbl = self._res.get(f"{prefix}_{key}_lbl")
            if lbl:
                lbl.config(bg=color)


if __name__ == "__main__":
    root = tk.Tk()
    root.title("Calculadora de Trades")
    root.geometry("1100x560")
    root.configure(bg="#ebebeb")
    CalculadoraPanel(root)
    root.mainloop()