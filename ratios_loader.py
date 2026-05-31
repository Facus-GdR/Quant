import pandas as pd
from pathlib import Path
from typing import Optional, Dict


class RatiosLoader:
    """
    Cargador de ratios de conversión desde archivo Excel.
    Mantiene índices para búsqueda rápida por ticker oficial o CEDEAR.
    """

    def __init__(self, filepath: str):
        """
        Inicializa el cargador y carga el archivo Excel.
        
        Args:
            filepath: Ruta del archivo ratios.xlsx
            
        Raises:
            FileNotFoundError: Si el archivo no existe
            ValueError: Si el archivo no tiene la estructura correcta
        """
        self.filepath = Path(filepath)
        if not self.filepath.exists():
            raise FileNotFoundError(f"Archivo no encontrado: {filepath}")
        
        self.df = None
        self.by_titulo_original = {}  # Índice por ticker oficial
        self.by_cedear = {}  # Índice por ticker CEDEAR
        self._load_ratios()

    def _load_ratios(self):
        """Carga el archivo Excel y construye los índices."""
        try:
            self.df = pd.read_excel(self.filepath)
            
            # Validar que tenga al menos 4 columnas
            if len(self.df.columns) < 4:
                raise ValueError("El archivo debe tener al menos 4 columnas")
            
            # Renombrar columnas para consistencia
            self.df.columns = ['titulo_original', 'cedear', 'descripcion', 'ratio'] + list(self.df.columns[4:])
            
            # Construir índices
            for idx, row in self.df.iterrows():
                titulo = str(row['titulo_original']).strip().upper()
                cedear = str(row['cedear']).strip().upper()
                descripcion = str(row['descripcion']).strip()
                ratio = float(row['ratio'])
                
                data = {
                    'titulo_original': titulo,
                    'cedear': cedear,
                    'descripcion': descripcion,
                    'ratio': ratio
                }
                
                if titulo:
                    self.by_titulo_original[titulo] = data
                if cedear:
                    self.by_cedear[cedear] = data
                    
        except Exception as e:
            raise ValueError(f"Error cargando ratios.xlsx: {e}")

    def get_by_oficial_ticker(self, ticker: str) -> Optional[Dict]:
        """
        Busca por ticker oficial (columna 1).
        
        Args:
            ticker: Ticker oficial (ej: "AAPL")
            
        Returns:
            Diccionario con {titulo_original, cedear, descripcion, ratio} o None
        """
        return self.by_titulo_original.get(ticker.strip().upper())

    def get_by_cedear_ticker(self, ticker: str) -> Optional[Dict]:
        """
        Busca por ticker CEDEAR (columna 2).
        
        Args:
            ticker: Ticker CEDEAR (ej: "AAPL")
            
        Returns:
            Diccionario con {titulo_original, cedear, descripcion, ratio} o None
        """
        return self.by_cedear.get(ticker.strip().upper())

    def search_by_any_ticker(self, ticker: str) -> Optional[Dict]:
        """
        Busca por ticker en ambas columnas (oficial y CEDEAR).
        Intenta primero por ticker oficial, luego por CEDEAR.
        
        Args:
            ticker: Ticker a buscar
            
        Returns:
            Diccionario con datos o None si no encuentra
        """
        ticker_upper = ticker.strip().upper()
        
        # Primero buscar por ticker oficial
        result = self.get_by_oficial_ticker(ticker_upper)
        if result:
            return result
        
        # Luego buscar por CEDEAR
        result = self.get_by_cedear_ticker(ticker_upper)
        if result:
            return result
        
        return None

    def get_all_ratios(self) -> pd.DataFrame:
        """
        Retorna el DataFrame completo de ratios.
        
        Returns:
            DataFrame con todos los ratios
        """
        return self.df.copy()

    def reload(self):
        """Recarga el archivo desde disco (útil si cambió)."""
        self._load_ratios()
