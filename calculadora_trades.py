"""
calculadora_trades.py — CustomTkinter
"""
import tkinter as tk
import customtkinter as ctk

ctk.set_appearance_mode("Light")      # "Light" / "Dark" / "System"
ctk.set_default_color_theme("blue")

INTRA  = 0.00075;  NORMAL = 0.0015
DM_ACC = 0.0002;   DN_ACC = 0.0003;  IVA = 0.21
DM_BON = 0.000025

# Colores sección
CLR_ACC   = "#d85a30"
CLR_BON   = "#185fa5"
CLR_GREEN = "#1a7a4a"
CLR_RED   = "#c0392b"
CLR_NEU   = "#666666"
CLR_YEL   = "#b8860b"    # texto amarillo oscuro (legible en tema claro y oscuro)

# Ancho fijo de columnas en px
COL_W = {
    "qty":  55, "side": 75, "px": 105,
    "neto": 105, "aran": 85, "dm": 95,
    "dn":   80, "iva":  80, "tot": 125,
}
HEADERS = {
    "qty":"Cant.", "side":"", "px":"Precio",
    "neto":"Neto", "aran":"Arancel", "dm":"D.Mercado",
    "dn":"D.Neg.", "iva":"IVA", "tot":"Total",
}
COLS_ORDER = ["qty","side","px","neto","aran","dm","dn","iva","tot"]


def _fmt(v):
    return f"{v:,.2f}".replace(",","X").replace(".",",").replace("X",".")

def _fmtp(v):
    return f"{'+'if v>=0 else''}{v:.2f} %".replace(".",",")


class CalculadoraPanel:
    def __init__(self, parent):
        self._vars = {}
        self._res  = {}

        # Canvas para centrado
        self._cv = tk.Canvas(parent, highlightthickness=0)
        self._cv.configure(bg=self._cv.winfo_toplevel().cget("bg")
                           if hasattr(parent, "winfo_toplevel") else "#ebebeb")
        self._cv.pack(fill=tk.BOTH, expand=True)

        wrap = ctk.CTkFrame(self._cv, fg_color="transparent")
        wid  = self._cv.create_window((0,0), window=wrap, anchor="nw")

        def _center(e=None):
            self._cv.update_idletasks()
            x = max(0, (self._cv.winfo_width()  - wrap.winfo_reqwidth())  // 2)
            y = max(0, (self._cv.winfo_height() - wrap.winfo_reqheight()) // 2)
            self._cv.coords(wid, x, y)
        wrap.bind("<Configure>", _center)
        self._cv.bind("<Configure>", _center)

        # Fondo del canvas dinámico según tema
        def _sync_bg(e=None):
            bg = ctk.ThemeManager.theme["CTkFrame"]["fg_color"]
            color = bg[1] if ctk.get_appearance_mode()=="Dark" else bg[0]
            self._cv.configure(bg=color)
        wrap.bind("<Map>", _sync_bg)

        # Grid de 2 columnas compartido
        wrap.grid_columnconfigure(0, weight=0)
        wrap.grid_columnconfigure(1, weight=0)

        self._section_header(wrap, "ACCIONES", CLR_ACC, row=0)
        tbl_a = ctk.CTkFrame(wrap, corner_radius=8)
        tbl_a.grid(row=1, column=0, sticky="nsew", pady=(0,0))
        res_a = ctk.CTkFrame(wrap, corner_radius=8)
        res_a.grid(row=1, column=1, sticky="nsew", padx=(6,0))
        self._build_table(tbl_a, [("Intradiario","ai"),("Normal","an")], False)
        self._build_results(res_a, [("Intradiario","ai"),("Normal","an")])

        ctk.CTkFrame(wrap, height=8, fg_color="transparent"
                     ).grid(row=2, column=0, columnspan=2)

        self._section_header(wrap, "BONOS", CLR_BON, row=3)
        tbl_b = ctk.CTkFrame(wrap, corner_radius=8)
        tbl_b.grid(row=4, column=0, sticky="nsew")
        res_b = ctk.CTkFrame(wrap, corner_radius=8)
        res_b.grid(row=4, column=1, sticky="nsew", padx=(6,0))
        self._build_table(tbl_b, [("Intradiario","bi"),("Normal","bn")], True)
        self._build_results(res_b, [("Intradiario","bi"),("Normal","bn")])

        self._recalcular()

    # ── Header ────────────────────────────────────────────────────────────────
    def _section_header(self, parent, text, color, row):
        ctk.CTkLabel(parent, text=text, fg_color=color, text_color="white",
                     font=ctk.CTkFont(size=13, weight="bold"),
                     corner_radius=6, height=34
                     ).grid(row=row, column=0, columnspan=2,
                            sticky="ew", pady=(0, 2))

    # ── Tabla ─────────────────────────────────────────────────────────────────
    def _build_table(self, parent, subtypes, is_bond):
        for label, prefix in subtypes:
            # Sub-header
            ctk.CTkLabel(parent, text=label,
                         font=ctk.CTkFont(size=11, weight="bold"),
                         height=24
                         ).pack(fill="x", padx=6, pady=(6,0))

            g = ctk.CTkFrame(parent, fg_color="transparent")
            g.pack(padx=6, pady=(2,6))

            # Headers
            for c, cid in enumerate(COLS_ORDER):
                w = COL_W[cid]
                ctk.CTkLabel(g, text=HEADERS[cid], width=w,
                             font=ctk.CTkFont(size=10, weight="bold"),
                             anchor="center", height=24,
                             fg_color=("gray85","gray25"),
                             corner_radius=4
                             ).grid(row=0, column=c, padx=1, pady=(0,2), sticky="ew")

            # Filas compra / venta
            for ri, (side, slbl, fg_s, def_px) in enumerate([
                ("buy",  "▲ Comp.", CLR_GREEN, "1.000,00"),
                ("sell", "▼ Venta", CLR_RED,   "1.010,00"),
            ], start=1):
                for c, cid in enumerate(COLS_ORDER):
                    w = COL_W[cid]

                    if cid == "qty":
                        if side == "buy":
                            var = tk.StringVar(value="100")
                            var.trace_add("write", lambda *_, p=prefix: self._recalcular())
                            self._vars[f"{prefix}_qty"] = var
                            ctk.CTkEntry(g, textvariable=var, width=w,
                                         justify="center",
                                         font=ctk.CTkFont(family="Consolas", size=11)
                                         ).grid(row=1, column=c, rowspan=2,
                                                padx=1, pady=1, sticky="nsew")
                        continue

                    if cid == "side":
                        ctk.CTkLabel(g, text=slbl, width=w,
                                     text_color=fg_s,
                                     font=ctk.CTkFont(size=10, weight="bold"),
                                     anchor="center", height=28,
                                     ).grid(row=ri, column=c, padx=1, pady=1)
                        continue

                    if cid == "px":
                        var = tk.StringVar(value=def_px)
                        var.trace_add("write", lambda *_, p=prefix: self._recalcular())
                        self._vars[f"{prefix}_{side}"] = var
                        ctk.CTkEntry(g, textvariable=var, width=w,
                                     justify="center",
                                     font=ctk.CTkFont(family="Consolas", size=11)
                                     ).grid(row=ri, column=c, padx=1, pady=1)
                        continue

                    if cid == "tot":
                        rk = f"{prefix}_ic" if side=="buy" else f"{prefix}_in"
                        if rk not in self._res:
                            self._res[rk] = tk.StringVar(value="--")
                        ctk.CTkLabel(g, textvariable=self._res[rk], width=w,
                                     font=ctk.CTkFont(family="Consolas", size=11, weight="bold"),
                                     text_color=CLR_YEL,
                                     fg_color=("gray90","gray20"),
                                     corner_radius=4,
                                     anchor="center", height=28,
                                     ).grid(row=ri, column=c, padx=1, pady=1)
                        continue

                    # Columnas de cálculo
                    empty = is_bond and cid in ("dn","iva")
                    rk    = f"{prefix}_{side}_{cid}"
                    var   = tk.StringVar(value="—" if empty else "--")
                    if not empty:
                        self._res[rk] = var
                    ctk.CTkLabel(g, textvariable=var, width=w,
                                 font=ctk.CTkFont(family="Consolas", size=10),
                                 text_color=("gray50","gray60") if empty else ("gray20","gray80"),
                                 fg_color=("gray92","gray22") if empty else ("gray95","gray18"),
                                 corner_radius=4,
                                 anchor="center", height=28,
                                 ).grid(row=ri, column=c, padx=1, pady=1)

    # ── Resultados ────────────────────────────────────────────────────────────
    def _build_results(self, parent, subtypes):
        for i, (label, prefix) in enumerate(subtypes):
            if i > 0:
                ctk.CTkFrame(parent, height=1, fg_color=("gray75","gray35")
                             ).pack(fill="x", padx=10, pady=4)

            ctk.CTkLabel(parent, text=label,
                         font=ctk.CTkFont(size=11, weight="bold"),
                         ).pack(pady=(8,2))

            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(padx=10, pady=(0,4))

            for key, title in [("rs","Rendimiento $"),("rp","Rendimiento %")]:
                col = ctk.CTkFrame(row, fg_color="transparent")
                col.pack(side="left", padx=5)

                ctk.CTkLabel(col, text=title,
                             font=ctk.CTkFont(size=10),
                             text_color=("gray50","gray60")
                             ).pack()

                var = tk.StringVar(value="--")
                self._res[f"{prefix}_{key}"] = var

                lbl = ctk.CTkLabel(col, textvariable=var,
                                   font=ctk.CTkFont(size=14, weight="bold"),
                                   text_color="white",
                                   fg_color=CLR_NEU,
                                   corner_radius=8,
                                   width=115, height=40,
                                   anchor="center")
                lbl.pack()
                self._res[f"{prefix}_{key}_lbl"] = lbl

    # ── Cálculo ───────────────────────────────────────────────────────────────
    def _get(self, k):
        raw = self._vars.get(k, tk.StringVar()).get()
        try:
            return float(raw.replace(".","").replace(",",".").replace("$","").strip())
        except:
            return 0.0

    def _sc(self, k, v):
        if k in self._res:
            self._res[k].set(_fmt(v))

    def _recalcular(self):
        self._acc("ai", INTRA);  self._acc("an", NORMAL)
        self._bon("bi", INTRA);  self._bon("bn", NORMAL)

    def _acc(self, p, ar):
        q=self._get(f"{p}_qty"); b=self._get(f"{p}_buy"); s=self._get(f"{p}_sell")
        nc=q*b; ac=nc*ar; dc=nc*DM_ACC; dn=nc*DN_ACC; iv=(ac+dc+dn)*IVA
        ic=nc+ac+dc+dn+iv
        nv=q*s; av=nv*ar; dv=nv*DM_ACC; dnv=nv*DN_ACC; ivv=(av+dv+dnv)*IVA
        ine=nv-av-dv-dnv-ivv
        for k,v in [("neto",nc),("aran",ac),("dm",dc),("dn",dn),("iva",iv)]:
            self._sc(f"{p}_buy_{k}", v)
        for k,v in [("neto",nv),("aran",av),("dm",dv),("dn",dnv),("iva",ivv)]:
            self._sc(f"{p}_sell_{k}", v)
        self._res_set(p, ic, ine)

    def _bon(self, p, ar):
        q=self._get(f"{p}_qty"); b=self._get(f"{p}_buy"); s=self._get(f"{p}_sell")
        nc=q*b; ac=nc*ar; dc=nc*DM_BON; ic=nc+ac+dc
        nv=q*s; av=nv*ar; dv=nv*DM_BON; ine=nv-av-dv
        for k,v in [("neto",nc),("aran",ac),("dm",dc)]:
            self._sc(f"{p}_buy_{k}", v)
        for k,v in [("neto",nv),("aran",av),("dm",dv)]:
            self._sc(f"{p}_sell_{k}", v)
        self._res_set(p, ic, ine)

    def _res_set(self, p, ic, ine):
        rs=ine-ic; rp=(rs/ic*100) if ic else 0
        self._res[f"{p}_ic"].set("$ "+_fmt(ic))
        self._res[f"{p}_in"].set("$ "+_fmt(ine))
        self._res[f"{p}_rs"].set("$ "+_fmt(abs(rs)))
        self._res[f"{p}_rp"].set(_fmtp(rp))
        color = CLR_GREEN if rs>0 else CLR_RED if rs<0 else CLR_NEU
        for k in ("rs","rp"):
            lbl = self._res.get(f"{p}_{k}_lbl")
            if lbl:
                lbl.configure(fg_color=color)


if __name__ == "__main__":
    root = ctk.CTk()
    root.title("Calculadora de Trades")
    root.geometry("1020x540")
    CalculadoraPanel(root)
    root.mainloop()