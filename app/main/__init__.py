from flask import Blueprint

bp = Blueprint('main', __name__)

from app.main import routes, rh_routes, asistencia_routes