import sqlite3
from pathlib import Path
from datetime import datetime


class DatabaseManager:
    """
    Gestor de base de datos SQLite para almacenamiento de CEDEARs.
    """

    def __init__(self, db_path: str = "cedears.db"):
        """
        Inicializa la conexión a la base de datos y crea la tabla si no existe.
        
        Args:
            db_path: Ruta del archivo de base de datos
        """
        self.db_path = Path(db_path)
        self.connection = None
        self._initialize_db()

    def _initialize_db(self):
        """Crea la tabla cedears si no existe."""
        try:
            self.connection = sqlite3.connect(str(self.db_path))
            self.connection.row_factory = sqlite3.Row
            cursor = self.connection.cursor()
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS cedears (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cedear_ticker TEXT UNIQUE NOT NULL,
                    stock_ticker TEXT NOT NULL,
                    conversion_ratio REAL NOT NULL,
                    descripcion TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            self.connection.commit()
        except Exception as e:
            raise RuntimeError(f"Error inicializando base de datos: {e}")

    def add_cedear(self, cedear_ticker: str, stock_ticker: str, 
                   conversion_ratio: float, descripcion: str = "") -> bool:
        """
        Agrega un CEDEAR a la base de datos.
        
        Args:
            cedear_ticker: Ticker del CEDEAR (ej: "AAPL")
            stock_ticker: Ticker de la acción real (ej: "AAPL")
            conversion_ratio: Ratio de conversión
            descripcion: Descripción de la empresa
            
        Returns:
            True si se agregó exitosamente, False si hay error (ej: duplicado)
        """
        try:
            cursor = self.connection.cursor()
            cursor.execute('''
                INSERT INTO cedears (cedear_ticker, stock_ticker, conversion_ratio, descripcion)
                VALUES (?, ?, ?, ?)
            ''', (cedear_ticker.upper(), stock_ticker.upper(), conversion_ratio, descripcion))
            self.connection.commit()
            return True
        except sqlite3.IntegrityError:
            # CEDEAR ya existe
            return False
        except Exception as e:
            raise RuntimeError(f"Error agregando CEDEAR: {e}")

    def remove_cedear(self, cedear_ticker: str) -> bool:
        """
        Elimina un CEDEAR de la base de datos.
        
        Args:
            cedear_ticker: Ticker del CEDEAR a eliminar
            
        Returns:
            True si se eliminó, False si no existe
        """
        try:
            cursor = self.connection.cursor()
            cursor.execute('DELETE FROM cedears WHERE cedear_ticker = ?', 
                         (cedear_ticker.upper(),))
            self.connection.commit()
            return cursor.rowcount > 0
        except Exception as e:
            raise RuntimeError(f"Error eliminando CEDEAR: {e}")

    def get_all_cedears(self) -> list:
        """
        Obtiene todos los CEDEARs almacenados.
        
        Returns:
            Lista de diccionarios con los CEDEARs
        """
        try:
            cursor = self.connection.cursor()
            cursor.execute('SELECT * FROM cedears ORDER BY created_at DESC')
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
        except Exception as e:
            raise RuntimeError(f"Error obteniendo CEDEARs: {e}")

    def cedear_exists(self, cedear_ticker: str) -> bool:
        """
        Verifica si un CEDEAR ya existe en la base de datos.
        
        Args:
            cedear_ticker: Ticker del CEDEAR
            
        Returns:
            True si existe, False si no
        """
        try:
            cursor = self.connection.cursor()
            cursor.execute('SELECT 1 FROM cedears WHERE cedear_ticker = ? LIMIT 1',
                         (cedear_ticker.upper(),))
            return cursor.fetchone() is not None
        except Exception as e:
            raise RuntimeError(f"Error verificando CEDEAR: {e}")

    def close(self):
        """Cierra la conexión a la base de datos."""
        if self.connection:
            self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
