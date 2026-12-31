"""Topes y datos fijos que usan varias partes del servidor."""
from __future__ import annotations

import re
from pathlib import Path

CODIGO = Path(__file__).resolve().parent  # la carpeta de este codigo
# frase que quedo a medias ("quiero ir a..."): se espera un poco por si sigues hablando
INCOMPLETA = re.compile(r"(\b(y|o|pero|que|de|del|el|la|los|las|un|una|en|con|para|por|porque|como|cuando|si|mi|tu|su|a|al|ni|pues|entonces|o sea|este|eh|em)|,|\.\.\.|…)\s*$", re.I)
VERSION = "1.0.0"
MAX_AUDIO = 16000 * 2 * 120  # 2 minutos de PCM
MAX_ARCHIVOS = 10  # archivos que se leen de una vez
MAX_SUBIDA = 160 * 1024 * 1024  # un archivo subido por HTTP (un FOIA de cientos de paginas escaneadas)
