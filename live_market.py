"""
LiveMarketHub — versión optimizada
───────────────────────────────────
• UI dispatcher con batching: agrupa ticks del mismo ticker, descarta duplicados
• Dispatch cada 150 ms
• Suscripción en lotes de 50 tickers
• Precio actualizado en `prices` inmediatamente (hilo WS); UI notificada en batch
• `_dirty_tickers` evita encolar el mismo ticker múltiples veces por ciclo
• Throttle de status: no emite el mismo mensaje dos veces seguidas
• Soporte on_raw_data: consumers pueden recibir ticks enriquecidos
  {ticker, precio, volumen, bid, ask} para uso intradiario u otros fines.
  Único WS compartido — no hace falta abrir conexiones adicionales.
"""

import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import sys

import pyRofex
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import PLAZO, VETA_ACCOUNT, VETA_PASS, VETA_REST_URL, VETA_USER, VETA_WS_URL

# Tamaño máximo de lote de suscripción al WS
WS_BATCH_SIZE   = 50
# Intervalo del dispatcher UI en ms
UI_POLL_MS      = 150
# Máximo de callbacks por ciclo de dispatch (evita bloquear el hilo principal)
MAX_CB_PER_TICK = 80


def make_symbol(ticker: str) -> str:
    return f"MERV - XMEV - {ticker} - {PLAZO}"


def veta_base_url() -> str:
    base = VETA_REST_URL.rstrip("/")
    return base[:-5] if base.lower().endswith("/rest") else base


def extract_price(market_data: dict):
    last = market_data.get("LA") or {}
    price = last.get("price")
    if price is not None:
        return float(price)
    for side in ("BI", "OF"):
        data = market_data.get(side)
        if isinstance(data, list) and data:
            p = data[0].get("price")
            if p is not None:
                return float(p)
        if isinstance(data, dict):
            p = data.get("price")
            if p is not None:
                return float(p)
    return None


class LiveMarketHub:
    def __init__(self, tk_root):
        self.root             = tk_root
        self.prices           = {}          # ticker → precio (actualizado en hilo WS)
        self.api_ready        = False
        self.ws_active        = False
        self.refresh_pending  = False
        self.refresh_dirty    = False
        self.consumers        = {}          # name → {tickers, on_price, on_status}
        self.current_tickers  = set()      # suscritos actualmente

        # Batching de precios simples para la UI
        self._dirty_tickers   = {}         # ticker → precio (pendiente de notificar)
        # Batching de ticks enriquecidos para consumers on_raw_data
        self._dirty_raw       = {}         # ticker → rich_tick dict (último gana)
        self._dirty_lock      = threading.Lock()

        # Throttle de status
        self._last_status     = None

        self._rest_session         = None
        self._instruments_cache    = None
        self._valid_tickers_cache  = None

        # Estado completo por ticker (acumulado; se actualiza en hilo WS)
        self.market_state = {}   # ticker → full state dict

        self._closed = False
        self._start_ui_dispatcher()
        threading.Thread(target=self._configure_api, daemon=True).start()

    # ── UI dispatcher ────────────────────────────────────────────
    def _start_ui_dispatcher(self):
        try:
            self.root.after(UI_POLL_MS, self._flush_ui)
        except RuntimeError:
            self._closed = True

    def _flush_ui(self):
        """
        Corre en el hilo principal de Tk cada UI_POLL_MS ms.
        Despacha precios simples (on_price) y ticks enriquecidos (on_raw_data).
        """
        if self._closed:
            return

        # Snapshot atómico de ambos dicts
        with self._dirty_lock:
            snapshot_price = dict(self._dirty_tickers)
            snapshot_raw   = dict(self._dirty_raw)
            self._dirty_tickers.clear()
            self._dirty_raw.clear()

        # ── Despachar precios simples (on_price) ──
        count = 0
        for ticker, price in snapshot_price.items():
            if count >= MAX_CB_PER_TICK:
                with self._dirty_lock:
                    for t, p in list(snapshot_price.items())[count:]:
                        self._dirty_tickers.setdefault(t, p)
                break
            for consumer in list(self.consumers.values()):
                if ticker in consumer["tickers"]:
                    try:
                        consumer["on_price"](ticker, price)
                    except Exception:
                        pass
            count += 1

        # ── Despachar ticks enriquecidos (on_raw_data) ──
        for ticker, rich_tick in snapshot_raw.items():
            for consumer in list(self.consumers.values()):
                cb = consumer.get("on_raw_data")
                if cb and ticker in consumer["tickers"]:
                    try:
                        cb(ticker, rich_tick)
                    except Exception:
                        pass

        try:
            self.root.after(UI_POLL_MS, self._flush_ui)
        except RuntimeError:
            self._closed = True

    # ── API / WS ─────────────────────────────────────────────────
    def _configure_api(self):
        try:
            pyRofex._set_environment_parameter("url", VETA_REST_URL, pyRofex.Environment.LIVE)
            pyRofex._set_environment_parameter("ws",  VETA_WS_URL,  pyRofex.Environment.LIVE)
            pyRofex._set_environment_parameter("proprietary", "ISV_VETA", pyRofex.Environment.LIVE)
            pyRofex.initialize(
                user=VETA_USER, password=VETA_PASS,
                account=VETA_ACCOUNT, environment=pyRofex.Environment.LIVE,
            )
            self.api_ready = True
            self._broadcast_status("VETA inicializado")
        except Exception as exc:
            self.api_ready = False
            self._broadcast_status(f"Error VETA: {exc}")

    def _on_market_data(self, message):
        """
        Corre en hilo del WS.
        Parsea todos los campos disponibles y actualiza market_state[ticker].
        Encola precio simple y snapshot de estado para despacho en el hilo Tk.
        """
        try:
            symbol = message["instrumentId"]["symbol"]
            parts  = symbol.split(" - ")
            ticker = parts[2].strip() if len(parts) >= 3 else symbol
            md     = message.get("marketData", {})
            price  = extract_price(md)
            if price is None:
                return

            # ── Precio simple ──
            self.prices[ticker] = price

            # ── Estado completo ──────────────────────────────────────────
            state = self.market_state.setdefault(ticker, {
                "ticker":     ticker,
                "precio":     None,
                "bid":        None,
                "bid_size":   None,
                "ask":        None,
                "ask_size":   None,
                "volumen":    0,
                "apertura":   None,
                "cierre_ant": None,
                "maximo":     None,
                "minimo":     None,
                "variacion":  None,
                "hora":       None,
            })
            state["precio"] = price
            state["hora"]   = datetime.now()

            # Bid / Ask
            bi_list = md.get("BI") or []
            of_list = md.get("OF") or []
            if isinstance(bi_list, list) and bi_list:
                state["bid"]      = float(bi_list[0].get("price") or 0) or None
                state["bid_size"] = float(bi_list[0].get("size")  or 0) or None
            if isinstance(of_list, list) and of_list:
                state["ask"]      = float(of_list[0].get("price") or 0) or None
                state["ask_size"] = float(of_list[0].get("size")  or 0) or None

            # Volumen acumulado de la sesión
            tv = md.get("TV")
            if tv is not None:
                try:
                    state["volumen"] = float(tv)
                except (TypeError, ValueError):
                    pass
            else:
                # Fallback: tamaño del último trade
                la = md.get("LA") or {}
                sz = la.get("size")
                if sz:
                    state["volumen"] = (state["volumen"] or 0) + float(sz)

            # Apertura
            op = md.get("OP")
            if op is not None:
                try:
                    state["apertura"] = float(op)
                except (TypeError, ValueError):
                    pass

            # Cierre anterior
            cl = md.get("CL")
            if cl is not None:
                try:
                    state["cierre_ant"] = float(cl)
                except (TypeError, ValueError):
                    pass

            # Máximo / Mínimo de sesión
            hi = md.get("HI")
            lo = md.get("LO")
            if hi is not None:
                try:
                    state["maximo"] = float(hi)
                except (TypeError, ValueError):
                    pass
            if lo is not None:
                try:
                    state["minimo"] = float(lo)
                except (TypeError, ValueError):
                    pass

            # Variación % respecto al cierre anterior
            if state["cierre_ant"] and state["cierre_ant"] != 0:
                state["variacion"] = (price - state["cierre_ant"]) / state["cierre_ant"] * 100
            elif state["apertura"] and state["apertura"] != 0:
                state["variacion"] = (price - state["apertura"]) / state["apertura"] * 100

            with self._dirty_lock:
                self._dirty_tickers[ticker] = price
                self._dirty_raw[ticker]     = dict(state)   # snapshot inmutable

        except Exception:
            pass

    def _on_error(self, message):
        self._broadcast_status(f"WS error: {message}")

    def _on_exception(self, exc):
        self.ws_active = False
        self._broadcast_status(f"WS reconectando: {exc}")

    # ── Suscripción ──────────────────────────────────────────────
    def register_consumer(self, name, on_price=None, on_status=None,
                           tickers=None, on_raw_data=None):
        """
        Registra un consumer.

        on_price(ticker, price)      — callback de precio simple (siempre en hilo Tk)
        on_raw_data(ticker, tick)    — callback de tick enriquecido con
                                       {Hora, Precio, Volumen, Bid, Ask}
                                       (siempre en hilo Tk, vía _flush_ui)
        """
        self.consumers[name] = {
            "tickers":      set(tickers or []),
            "on_price":     on_price  or (lambda t, p: None),
            "on_status":    on_status,
            "on_raw_data":  on_raw_data,
        }
        if tickers:
            self.refresh_subscription_async()

    def unregister_consumer(self, name):
        self.consumers.pop(name, None)
        self.refresh_subscription_async()

    def update_tickers(self, name, tickers):
        consumer = self.consumers.get(name)
        if not consumer:
            return
        new_set = set(tickers or [])
        if new_set == consumer["tickers"]:
            return                          # sin cambio → no hacer nada
        consumer["tickers"] = new_set
        self.refresh_subscription_async()

    def get_price(self, ticker):
        return self.prices.get(ticker)

    def get_state(self, ticker):
        """Retorna el estado completo del ticker o None si no hay datos."""
        return self.market_state.get(ticker)

    def reconnect_async(self):
        self.refresh_subscription_async(force=True)

    def refresh_subscription_async(self, force=False):
        if self.refresh_pending:
            self.refresh_dirty = True
            return
        self.refresh_pending = True
        threading.Thread(
            target=self._refresh_subscription, kwargs={"force": force}, daemon=True
        ).start()

    def _refresh_subscription(self, force=False):
        try:
            if not self.api_ready:
                self._broadcast_status("VETA no inicializado")
                return

            all_tickers = sorted({t for c in self.consumers.values() for t in c["tickers"]})
            all_tickers = self._filter_valid_tickers(all_tickers)
            if not all_tickers:
                self._broadcast_status("Sin tickers suscriptos")
                return

            desired = set(all_tickers)
            if not force and desired.issubset(self.current_tickers) and self.ws_active:
                return

            if force and self.ws_active:
                try:
                    pyRofex.close_websocket_connection()
                except Exception:
                    pass
                self.ws_active = False

            if not self.ws_active:
                pyRofex.init_websocket_connection(
                    market_data_handler=self._on_market_data,
                    error_handler=self._on_error,
                    exception_handler=self._on_exception,
                )
                self.ws_active = True

            additions = all_tickers if force else sorted(desired - self.current_tickers)
            if not additions:
                return

            # ── Suscribir en lotes para no abrumar el WS ──
            total = 0
            for i in range(0, len(additions), WS_BATCH_SIZE):
                batch = additions[i: i + WS_BATCH_SIZE]
                pyRofex.market_data_subscription(
                    tickers=[make_symbol(t) for t in batch],
                    entries=[
                        pyRofex.MarketDataEntry.LAST,
                        pyRofex.MarketDataEntry.BIDS,
                        pyRofex.MarketDataEntry.OFFERS,
                        pyRofex.MarketDataEntry.TRADE_VOLUME,
                        pyRofex.MarketDataEntry.OPENING_PRICE,
                        pyRofex.MarketDataEntry.CLOSING_PRICE,
                        pyRofex.MarketDataEntry.SESSION_HIGH,
                        pyRofex.MarketDataEntry.SESSION_LOW,
                    ],
                )
                self.current_tickers.update(batch)
                total += len(batch)
                time.sleep(0.05)   # pequeña pausa entre lotes

            self._broadcast_status(
                f"WS activo | +{total} nuevos | {len(self.current_tickers)} total"
            )

        except Exception as exc:
            self.ws_active = False
            self._broadcast_status(f"Error WS: {exc}")
        finally:
            self.refresh_pending = False
            if self.refresh_dirty:
                self.refresh_dirty = False
                self.refresh_subscription_async()

    def _broadcast_status(self, message):
        if message == self._last_status:
            return                           # no repetir el mismo mensaje
        self._last_status = message
        for consumer in list(self.consumers.values()):
            cb = consumer.get("on_status")
            if cb:
                try:
                    self.root.after(0, cb, message)
                except RuntimeError:
                    pass

    # ── Instrumentos / validación ────────────────────────────────
    def get_instruments(self):
        if self._instruments_cache is not None:
            return self._instruments_cache
        session  = requests.Session()
        response = session.post(
            f"{veta_base_url()}/auth/getToken",
            headers={"X-Username": VETA_USER, "X-Password": VETA_PASS},
            data="", timeout=10,
        )
        response.raise_for_status()
        token = response.headers.get("X-Auth-Token")
        if not token:
            raise RuntimeError("Sin token VETA para catálogo.")
        session.headers.update({"X-Auth-Token": token})
        response = session.get(f"{veta_base_url()}/rest/instruments/details", timeout=30)
        response.raise_for_status()
        payload = response.json()
        self._rest_session    = session
        instruments           = payload.get("instruments", payload) if isinstance(payload, dict) else payload
        self._instruments_cache = instruments
        return instruments

    def get_valid_tickers(self):
        if self._valid_tickers_cache is not None:
            return self._valid_tickers_cache
        valid = set()
        try:
            for item in (self.get_instruments() or []):
                if not isinstance(item, dict):
                    continue
                symbol = item.get("instrumentId", {}).get("symbol")
                if not symbol:
                    continue
                parts  = str(symbol).split(" - ")
                ticker = parts[2].strip().upper() if len(parts) >= 3 else str(symbol).strip().upper()
                valid.add(ticker)
        except Exception:
            pass
        self._valid_tickers_cache = valid
        return valid

    def _filter_valid_tickers(self, tickers):
        valid = self.get_valid_tickers()
        if not valid:
            return tickers
        filtered = [t for t in tickers if t in valid]
        skipped  = len(tickers) - len(filtered)
        if skipped:
            self._broadcast_status(f"Se omitieron {skipped} tickers no válidos")
        return filtered

    def close(self):
        self._closed = True
        try:
            if self.ws_active:
                pyRofex.close_websocket_connection()
        except Exception:
            pass
        self.ws_active       = False
        self.current_tickers = set()