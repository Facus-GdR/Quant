from dotenv import load_dotenv
import os

# Cargar las variables desde el archivo .env
load_dotenv()

# Leer variables del entorno
PRIV_KEY = os.getenv("PRIV_KEY")
PUBLIC_KEY = os.getenv("PUBLIC_KEY")
APIPRODUCCION = os.getenv("APIPRODUCCION")
APIUAT = os.getenv("APIUAT")
VETA_USER = os.getenv("VETA_USER")
VETA_PASS = os.getenv("VETA_PASS")
VETA_ACCOUNT = os.getenv("VETA_ACCOUNT")
VETA_REST_URL = os.getenv("VETA_REST_URL")
VETA_WS_URL = os.getenv("VETA_WS_URL")
IOL_USER = os.getenv("IOL_USER")
IOL_PASS = os.getenv("IOL_PASS")
PLAZO = os.getenv("PLAZO")

# Podés verificar si se cargaron bien
if not PRIV_KEY or not PUBLIC_KEY:
    raise ValueError("Faltan claves en el archivo .env")

if not APIPRODUCCION or not APIUAT:
    raise ValueError("Faltan claves de API en el archivo .env")

if not VETA_USER or not VETA_PASS:
    raise ValueError("Faltan credenciales de VETA en el archivo .env")

if not IOL_USER or not IOL_PASS:
    raise ValueError("Faltan credenciales de IOL en el archivo .env")

if not PLAZO:
    raise ValueError("Falta el plazo de negociación en el archivo .env")

if not VETA_ACCOUNT:
    raise ValueError("Falta la cuenta de VETA en el archivo .env")

if not VETA_REST_URL:
    raise ValueError("Falta la URL de REST de VETA en el archivo .env")

if not VETA_WS_URL:
    raise ValueError("Falta la URL de WebSocket de VETA en el archivo .env")