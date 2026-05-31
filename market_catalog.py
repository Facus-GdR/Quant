"""
market_catalog.py
──────────────────
Catálogo de instrumentos usando VETA como fuente (7504 instrumentos).

Estrategia de clasificación basada en los campos reales que devuelve VETA:
  - securityDescription  → "MERV - XMEV - TICKER - CI/24hs"
  - underlying           → "Tenaris CEDEAR", "The Communication Services..."
  - maturityDate         → None para acciones/CEDEARs; fecha para bonos/letras/ONs
  - currency             → "ARS" o "USD"
  - cficode              → "EMXXXX" para equities, otros para derivados
  - settlType            → "1" = CI, "2" = A-24HS

Reglas (mutuamente excluyentes, en orden de prioridad):
  1. Opciones          → SKIP (ticker contiene "." o cficode empieza en "OC"/"OP")
  2. Deduplicar        → preferir settlType "2" (24hs); ignorar CI si ya existe 24hs
  3. Acción líder      → ticker in ACCIONES_LIDER
  4. CEDEAR            → "CEDEAR" in underlying  OR  (USD + no maturity + cficode EM)
  5. ON                → maturityDate set + ticker termina en "O"
  6. Letra             → maturityDate set + patrón S*/X*/LB*/LS*
  7. Renta fija        → maturityDate set + prefijo de bono conocido
  8. Caución           → ticker en lista predefinida (VETA no tiene campo específico)
  9. Acción general    → ARS + no maturity + cficode EM + no CEDEAR
"""

from market_watchlists import DEFAULT_MARKET_WATCHLISTS, ACCIONES_LIDER

_LIDER_SET = set(ACCIONES_LIDER)

# Prefijos de bonos soberanos (seguidos de dígitos)
_BOND_PREFIXES = (
    "AL", "GD", "AE", "BA3", "BP", "BPY", "BPJ", "BPOA",
    "BOPREAL", "TO3", "TX", "AY", "AA2",
)

# Prefijos de letras del tesoro
_LETRA_PREFIXES = ("LB", "LS", "S", "X")

# Tickers de cauciones predefinidos (VETA no tiene campo de tipo para éstos)
_CAUCIONES_SET = set(DEFAULT_MARKET_WATCHLISTS.get("cauciones", []))


def _is_option(ticker: str, cficode: str) -> bool:
    """Opciones: cficode empieza en OC/OP o ticker contiene '.'"""
    if "." in ticker:
        return True
    if cficode and cficode[:2].upper() in ("OC", "OP"):
        return True
    return False


def _classify(ticker: str, underlying: str, maturity,
              currency: str, cficode: str) -> str | None:
    u = (underlying or "").upper()
    c = (currency  or "").upper()
    cf = (cficode  or "").upper()

    # 1. Acciones líder
    if ticker in _LIDER_SET:
        return "acciones_lider"

    # 2. Cauciones (lista fija — VETA no distingue por campo)
    if ticker in _CAUCIONES_SET:
        return "cauciones"

    # 3. CEDEAR — explícito en underlying
    if "CEDEAR" in u:
        return "cedears"

    # 4. Instrumentos CON fecha de vencimiento → bonos / letras / ONs
    if maturity:
        # ON: termina en O (longitud ≥ 4 para evitar falsos positivos)
        if ticker.endswith("O") and len(ticker) >= 4:
            return "ons"
        # Letra: patrón conocido
        for pfx in _LETRA_PREFIXES:
            rest = ticker[len(pfx):]
            if ticker.startswith(pfx) and rest and rest[0].isdigit() and len(ticker) >= 5:
                return "letras"
        # Bono soberano: prefijo conocido + dígitos
        for pfx in _BOND_PREFIXES:
            rest = ticker[len(pfx):]
            if ticker.startswith(pfx) and rest and rest[0].isdigit():
                return "renta_fija"
        # Cualquier otro con vencimiento → renta fija genérica
        return "renta_fija"

    # 5. SIN vencimiento + equity
    if cf.startswith("EM"):
        # USD en MERV sin vencimiento = CEDEAR (incluye ETFs sin "CEDEAR" en underlying)
        if c == "USD":
            return "cedears"
        # ARS sin vencimiento = acción local
        if c == "ARS":
            return "acciones_general"

    return None   # derivado exótico u otro → ignorar


class MarketCatalog:
    def __init__(self, market_hub):
        self.market_hub   = market_hub
        self.watchlists   = {key: list(values)
                             for key, values in DEFAULT_MARKET_WATCHLISTS.items()}
        self.descriptions = {}
        self.sources      = {key: "watchlist" for key in self.watchlists}

    def load(self):
        try:
            instruments = self.market_hub.get_instruments()
        except Exception as e:
            print(f"[MarketCatalog] Error obteniendo instrumentos: {e}")
            return

        # ── Paso 1: indexar por ticker preferiendo 24hs sobre CI ─────────────
        # ticker → mejor item (24hs > CI)
        best: dict[str, dict] = {}

        for item in instruments or []:
            if not isinstance(item, dict):
                continue

            sec_desc = item.get("securityDescription") or ""
            parts    = sec_desc.split(" - ")
            if len(parts) < 4:
                continue

            ticker     = parts[2].strip().upper()
            settlement = parts[3].strip().lower()   # "ci" o "24hs"
            cficode    = (item.get("cficode") or "").upper()

            if not ticker:
                continue

            # Saltar opciones
            if _is_option(ticker, cficode):
                continue

            # Preferir 24hs sobre CI para el mismo ticker base
            if ticker not in best:
                best[ticker] = item
            else:
                prev_settle = (best[ticker].get("securityDescription") or "").lower()
                if "24" in settlement and "24" not in prev_settle:
                    best[ticker] = item   # reemplazar CI por 24hs

        # ── Paso 2: clasificar ────────────────────────────────────────────────
        discovered: dict[str, set] = {k: set() for k in self.watchlists}

        for ticker, item in best.items():
            underlying = item.get("underlying") or ""
            maturity   = item.get("maturityDate")
            currency   = item.get("currency") or ""
            cficode    = item.get("cficode")   or ""

            # Descripción para el panel
            desc = underlying or item.get("securityDescription") or ""
            if desc:
                self.descriptions[ticker] = desc

            category = _classify(ticker, underlying, maturity, currency, cficode)
            if category:
                discovered[category].add(ticker)

        # ── Paso 3: siempre incluir predefinidos aunque no estén en VETA ─────
        for key, values in DEFAULT_MARKET_WATCHLISTS.items():
            for t in values:
                if t not in discovered[key]:
                    discovered[key].add(t)

        # ── Paso 4: aplicar listas ordenadas ──────────────────────────────────
        for key, values in discovered.items():
            self.watchlists[key] = sorted(values)
            self.sources[key]    = "veta"

        total = sum(len(v) for v in self.watchlists.values())
        print(f"[MarketCatalog] {total} instrumentos clasificados desde VETA "
              f"({len(best)} únicos de {len(instruments or [])} totales)")
        for key, values in self.watchlists.items():
            print(f"  {key}: {len(values)}")

    def get_tickers(self, key):
        return list(self.watchlists.get(key, []))

    def get_description(self, ticker):
        return self.descriptions.get(ticker, "")