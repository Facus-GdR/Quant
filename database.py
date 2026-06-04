import sqlite3
from pathlib import Path
from datetime import datetime, timedelta


class DatabaseManager:
    """
    Gestor de base de datos SQLite.
    Tablas:
      - cedears          : tickers de CEDEARs seguidos
      - mep_ccl_history  : registro histórico de promedios MEP y CCL
    """

    def __init__(self, db_path: str = "cedears.db"):
        self.db_path   = Path(db_path)
        self.connection = None
        self._initialize_db()

    def _initialize_db(self):
        try:
            self.connection = sqlite3.connect(
                str(self.db_path), check_same_thread=False
            )
            self.connection.row_factory = sqlite3.Row
            cursor = self.connection.cursor()

            # ── Tabla CEDEARs (sin cambios) ──────────────────────────────────
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS cedears (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    cedear_ticker    TEXT    UNIQUE NOT NULL,
                    stock_ticker     TEXT    NOT NULL,
                    conversion_ratio REAL    NOT NULL,
                    descripcion      TEXT,
                    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # ── Tabla histórico MEP / CCL ─────────────────────────────────────
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS mep_ccl_history (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    avg_mep     REAL,
                    avg_ccl     REAL,
                    num_bonos   INTEGER,
                    fuente      TEXT DEFAULT "soberanos"
                )
            ''')

            # Índice para consultas por fecha
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_mep_ccl_ts
                ON mep_ccl_history (timestamp DESC)
            ''')

            self.connection.commit()
        except Exception as e:
            raise RuntimeError(f"Error inicializando base de datos: {e}")

    # ── CEDEARs (sin cambios) ─────────────────────────────────────────────────

    def add_cedear(self, cedear_ticker: str, stock_ticker: str,
                   conversion_ratio: float, descripcion: str = "") -> bool:
        try:
            cursor = self.connection.cursor()
            cursor.execute('''
                INSERT INTO cedears (cedear_ticker, stock_ticker, conversion_ratio, descripcion)
                VALUES (?, ?, ?, ?)
            ''', (cedear_ticker.upper(), stock_ticker.upper(), conversion_ratio, descripcion))
            self.connection.commit()
            return True
        except sqlite3.IntegrityError:
            return False
        except Exception as e:
            raise RuntimeError(f"Error agregando CEDEAR: {e}")

    def remove_cedear(self, cedear_ticker: str) -> bool:
        try:
            cursor = self.connection.cursor()
            cursor.execute('DELETE FROM cedears WHERE cedear_ticker = ?',
                           (cedear_ticker.upper(),))
            self.connection.commit()
            return cursor.rowcount > 0
        except Exception as e:
            raise RuntimeError(f"Error eliminando CEDEAR: {e}")

    def get_all_cedears(self) -> list:
        try:
            cursor = self.connection.cursor()
            cursor.execute('SELECT * FROM cedears ORDER BY created_at DESC')
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            raise RuntimeError(f"Error obteniendo CEDEARs: {e}")

    def cedear_exists(self, cedear_ticker: str) -> bool:
        try:
            cursor = self.connection.cursor()
            cursor.execute('SELECT 1 FROM cedears WHERE cedear_ticker = ? LIMIT 1',
                           (cedear_ticker.upper(),))
            return cursor.fetchone() is not None
        except Exception as e:
            raise RuntimeError(f"Error verificando CEDEAR: {e}")

    # ── MEP / CCL history ─────────────────────────────────────────────────────

    def save_mep_ccl(self, avg_mep: float | None, avg_ccl: float | None,
                     num_bonos: int = 0, fuente: str = "soberanos") -> bool:
        """
        Guarda un registro de promedios MEP y CCL.
        Solo persiste si al menos uno de los dos valores es válido.

        Args:
            avg_mep   : promedio MEP calculado (puede ser None)
            avg_ccl   : promedio CCL calculado (puede ser None)
            num_bonos : cantidad de bonos con datos en ese momento
            fuente    : etiqueta de origen ("soberanos", "cedears", etc.)

        Returns:
            True si se guardó, False si ambos valores son None.
        """
        if avg_mep is None and avg_ccl is None:
            return False
        try:
            cursor = self.connection.cursor()
            cursor.execute('''
                INSERT INTO mep_ccl_history (timestamp, avg_mep, avg_ccl, num_bonos, fuente)
                VALUES (?, ?, ?, ?, ?)
            ''', (datetime.now().isoformat(), avg_mep, avg_ccl, num_bonos, fuente))
            self.connection.commit()
            return True
        except Exception as e:
            raise RuntimeError(f"Error guardando MEP/CCL: {e}")

    def get_mep_ccl_history(self,
                             days: int | None = None,
                             limit: int | None = None,
                             fuente: str | None = None) -> list[dict]:
        """
        Obtiene el historial de MEP/CCL ordenado por fecha descendente.

        Args:
            days   : si se indica, filtra los últimos N días
            limit  : máximo de registros a retornar
            fuente : filtrar por fuente ("soberanos", etc.)

        Returns:
            Lista de dicts con claves: id, timestamp, avg_mep, avg_ccl,
            num_bonos, fuente
        """
        try:
            cursor = self.connection.cursor()
            conditions = []
            params     = []

            if days is not None:
                since = (datetime.now() - timedelta(days=days)).isoformat()
                conditions.append("timestamp >= ?")
                params.append(since)

            if fuente is not None:
                conditions.append("fuente = ?")
                params.append(fuente)

            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            lim   = f"LIMIT {int(limit)}" if limit else ""

            cursor.execute(
                f"SELECT * FROM mep_ccl_history {where} ORDER BY timestamp DESC {lim}",
                params,
            )
            rows = cursor.fetchall()
            result = []
            for row in rows:
                d = dict(row)
                # Convertir string ISO → datetime
                try:
                    d["timestamp"] = datetime.fromisoformat(d["timestamp"])
                except Exception:
                    pass
                result.append(d)
            return result
        except Exception as e:
            raise RuntimeError(f"Error obteniendo historial MEP/CCL: {e}")

    def get_last_mep_ccl(self, fuente: str | None = None) -> dict | None:
        """Retorna el registro más reciente de MEP/CCL."""
        rows = self.get_mep_ccl_history(limit=1, fuente=fuente)
        return rows[0] if rows else None

    def purge_mep_ccl_history(self, older_than_days: int = 90) -> int:
        """
        Elimina registros de MEP/CCL anteriores a N días (todas las fuentes).
        """
        try:
            cursor = self.connection.cursor()
            since  = (datetime.now() - timedelta(days=older_than_days)).isoformat()
            cursor.execute(
                "DELETE FROM mep_ccl_history WHERE timestamp < ?", (since,)
            )
            self.connection.commit()
            return cursor.rowcount
        except Exception as e:
            raise RuntimeError(f"Error purgando historial: {e}")

    def purge_intradiario(self, older_than_days: int = 7) -> int:
        """
        Elimina registros intradiarios anteriores a N días.
        Los históricos (fuente='historico') nunca se purgan aquí.
        Default: conservar solo los últimos 7 días de intradiario.

        Returns:
            Cantidad de registros eliminados.
        """
        try:
            cursor = self.connection.cursor()
            since  = (datetime.now() - timedelta(days=older_than_days)).isoformat()
            cursor.execute(
                "DELETE FROM mep_ccl_history WHERE fuente = 'intradiario' AND timestamp < ?",
                (since,)
            )
            self.connection.commit()
            return cursor.rowcount
        except Exception as e:
            raise RuntimeError(f"Error purgando intradiario: {e}")

    def get_intradiario_hoy(self) -> list[dict]:
        """
        Retorna todos los registros intradiarios del día de hoy,
        ordenados cronológicamente (para graficar la curva del día).
        """
        desde = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            cursor = self.connection.cursor()
            cursor.execute(
                """SELECT * FROM mep_ccl_history
                   WHERE fuente = 'intradiario'
                     AND timestamp >= ?
                   ORDER BY timestamp ASC""",
                (desde.isoformat(),)
            )
            rows = cursor.fetchall()
            result = []
            for row in rows:
                d = dict(row)
                try:
                    d["timestamp"] = datetime.fromisoformat(d["timestamp"])
                except Exception:
                    pass
                result.append(d)
            return result
        except Exception as e:
            raise RuntimeError(f"Error obteniendo intradiario hoy: {e}")

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def close(self):
        if self.connection:
            self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()