import threading
import time
from datetime import datetime, timedelta
import yfinance as yf


class YFinancePriceFetcher:
    """
    Obtiene precios de acciones desde Yahoo Finance de forma asincrónica.
    Mantiene caché para evitar llamadas innecesarias.

    IMPORTANTE: pasar tk_root para que los callbacks siempre se ejecuten
    en el hilo principal de Tkinter (evita RuntimeError: main thread is not
    in main loop).
    """

    def __init__(self, cache_ttl_seconds: int = 60, tk_root=None):
        self.cache            = {}   # {ticker: price}
        self.cache_timestamp  = {}   # {ticker: timestamp}
        self.cache_ttl        = cache_ttl_seconds
        self._lock            = threading.Lock()
        self._tk_root         = tk_root   # ← referencia a la raíz de Tk

    # ──────────────────────────────────────────────────────────────
    # API pública
    # ──────────────────────────────────────────────────────────────

    def get_price_async(self, ticker: str, callback):
        """
        Obtiene el precio de forma asincrónica en un hilo separado.
        El callback siempre se invoca en el hilo principal de Tk cuando
        tk_root está disponible; de lo contrario se llama directamente
        (usar solo si se garantiza que callback es thread-safe).

        Args:
            ticker:   Ticker de la acción (ej: "AAPL")
            callback: función callback(ticker, price) donde price es float o None
        """
        thread = threading.Thread(
            target=self._fetch_price_thread,
            args=(ticker, callback),
            daemon=True,
        )
        thread.start()

    def get_price_sync(self, ticker: str) -> float | None:
        """Obtiene el precio de forma sincrónica (bloquea el hilo llamante)."""
        return self._get_price_sync(ticker)

    def clear_cache(self):
        with self._lock:
            self.cache.clear()
            self.cache_timestamp.clear()

    def get_cached_price(self, ticker: str) -> float | None:
        with self._lock:
            return self.cache.get(ticker.strip().upper())

    # ──────────────────────────────────────────────────────────────
    # Internos
    # ──────────────────────────────────────────────────────────────

    def _dispatch(self, callback, ticker: str, price):
        """
        Invoca el callback de forma segura para Tkinter.
        Si tenemos tk_root, usa root.after(0, ...) para ejecutar en el
        hilo principal. Si no, llama directamente (el caller es responsable).
        """
        if self._tk_root is not None:
            try:
                self._tk_root.after(0, callback, ticker, price)
            except RuntimeError:
                # La ventana fue destruida — ignorar silenciosamente
                pass
        else:
            callback(ticker, price)

    def _fetch_price_thread(self, ticker: str, callback):
        """Corre en hilo background — NO toca Tkinter directamente."""
        try:
            price = self._get_price_sync(ticker)
            if price is not None:
                with self._lock:
                    self.cache[ticker] = price
                    self.cache_timestamp[ticker] = datetime.now()
            self._dispatch(callback, ticker, price)
        except Exception:
            self._dispatch(callback, ticker, None)

    def _get_price_sync(self, ticker: str) -> float | None:
        """
        Obtiene el precio de forma sincrónica.
        Primero intenta el caché; luego consulta yfinance.
        """
        ticker_upper = ticker.strip().upper()

        # Verificar caché
        with self._lock:
            if ticker_upper in self.cache:
                ts = self.cache_timestamp.get(ticker_upper)
                if ts and (datetime.now() - ts).total_seconds() < self.cache_ttl:
                    return self.cache[ticker_upper]

        # Consultar yfinance
        try:
            ticker_obj = yf.Ticker(ticker_upper)
            info  = ticker_obj.info
            price = info.get("currentPrice") or info.get("regularMarketPrice")
            if price:
                return float(price)

            # Fallback: último cierre histórico
            hist = ticker_obj.history(period="1d")
            if not hist.empty:
                return float(hist["Close"].iloc[-1])

            return None

        except Exception:
            return None