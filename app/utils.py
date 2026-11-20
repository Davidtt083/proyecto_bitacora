import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from flask import request
from flask_login import current_user
from app import db


def utc_now():
    """Devuelve la fecha/hora actual en UTC sin tzinfo para compatibilidad SQLite/MySQL."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_a_local(dt_utc, zona_horaria='America/Mexico_City'):
    """Convierte un datetime guardado en UTC a la zona horaria del empleado."""
    if dt_utc is None:
        return None
    try:
        tz = ZoneInfo(zona_horaria or 'America/Mexico_City')
    except Exception:
        tz = ZoneInfo('America/Mexico_City')
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(tz)


def ahora_local(zona_horaria='America/Mexico_City'):
    """Devuelve la fecha/hora actual en la zona horaria indicada."""
    try:
        tz = ZoneInfo(zona_horaria or 'America/Mexico_City')
    except Exception:
        tz = ZoneInfo('America/Mexico_City')
    return datetime.now(tz)


def obtener_ip_cliente():
    """Obtiene la IP real del usuario (soporta el proxy de PythonAnywhere)."""
    try:
        forwarded = request.headers.get('X-Forwarded-For', '')
        if forwarded:
            return forwarded.split(',')[0].strip()
        return request.remote_addr or 'Desconocida'
    except RuntimeError:
        return 'Sistema/TareaProgramada'


def registrar_auditoria(tabla, registro_id, accion, motivo, antes=None, despues=None, usuario_id=None):
    """Guarda un registro inmutable en audit_logs."""
    from app.models import AuditLog

    if usuario_id is None:
        try:
            if current_user and current_user.is_authenticated:
                usuario_id = current_user.id
        except RuntimeError:
            usuario_id = None

    log = AuditLog(
        tabla_afectada=tabla,
        registro_id=registro_id,
        accion=accion,
        valores_anteriores=json.dumps(antes, ensure_ascii=False, default=str) if antes is not None else None,
        valores_nuevos=json.dumps(despues, ensure_ascii=False, default=str) if despues is not None else None,
        motivo_cambio=motivo,
        usuario_modificador_id=usuario_id,
        ip_origen=obtener_ip_cliente(),
        timestamp_utc=utc_now()
    )
    db.session.add(log)