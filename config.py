import os
from dotenv import load_dotenv

# Ubicación absoluta de la carpeta de tu proyecto
basedir = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(basedir, '.env'))


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'una-clave-secreta-por-defecto'

    # Usa DATABASE_URL si existe en .env (MySQL en producción); si no, SQLite (pruebas)
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or \
        'sqlite:///' + os.path.join(basedir, 'app.db')

    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Ajustes del motor según base de datos (evita desconexiones en MySQL y bloqueos en SQLite)
    if SQLALCHEMY_DATABASE_URI.startswith('mysql'):
        SQLALCHEMY_ENGINE_OPTIONS = {
            'pool_recycle': 280,
            'pool_pre_ping': True,
        }
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            'connect_args': {'timeout': 30}
        }

    # Configuración para evidencias de justificaciones (ej. recetas, comprobantes)
    UPLOAD_FOLDER = os.path.join(basedir, 'uploads', 'evidencias')
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # Máximo 5 MB por archivo
    ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg'}