from datetime import datetime, timezone
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from app import db, login_manager


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    telefono = db.Column(db.String(20), nullable=True)

    # Roles: 'usuario', 'jefe', 'rh', 'admin', 'cliente'
    rol = db.Column(db.String(20), default='usuario', nullable=False)

    # Datos laborales y organizacionales
    empresa = db.Column(db.String(100), nullable=True)
    empresa_origen = db.Column(db.String(100), nullable=True)
    puesto = db.Column(db.String(100), nullable=True)
    proyecto_actual = db.Column(db.String(200), nullable=True)
    jefe_directo = db.Column(db.String(100), nullable=True)
    cargo_jefe = db.Column(db.String(100), nullable=True)

    # Jerarquía real: enlace al usuario jefe en el sistema
    jefe_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', name='fk_users_jefe_id'),
        nullable=True
    )

    # Configuración de asistencia, región y cumplimiento LFT / privacidad
    zona_horaria = db.Column(
        db.String(60),
        nullable=False,
        default='America/Mexico_City',
        server_default='America/Mexico_City'
    )
    modalidad_trabajo = db.Column(
        db.String(20),
        nullable=False,
        default='presencial',
        server_default='presencial'
    )  # presencial, home_office, campo, hibrido
    aplica_horas_extra = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=db.text('1')
    )
    acepto_geolocalizacion = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text('0')
    )
    fecha_consentimiento_geo = db.Column(db.DateTime, nullable=True)

    # Baja lógica y control de retención legal (1 año post-baja)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    fecha_ingreso = db.Column(db.Date, nullable=True)
    fecha_baja = db.Column(db.Date, nullable=True)
    motivo_baja = db.Column(db.String(255), nullable=True)

    created_at = db.Column(db.DateTime, default=_utc_now)

    # Relaciones (SIN delete-orphan para preservar historial exigido por ley)
    bitacoras = db.relationship('Bitacora', backref='autor', lazy='dynamic')
    subordinados = db.relationship(
        'User',
        backref=db.backref('jefe_usuario', remote_side=[id]),
        lazy='dynamic',
        foreign_keys=[jefe_id]
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.email}>'


class Bitacora(db.Model):
    __tablename__ = 'bitacoras'

    id = db.Column(db.Integer, primary_key=True)
    nombre_completo = db.Column(db.String(100), nullable=False)
    empresa = db.Column(db.String(100), nullable=False)
    puesto = db.Column(db.String(100), nullable=False)
    periodo_semanal = db.Column(db.String(100), nullable=False)
    nombre_jefe_inmediato = db.Column(db.String(100), nullable=False)
    cargo_jefe_inmediato = db.Column(db.String(100), nullable=False)
    proyecto_actual = db.Column(db.String(200), nullable=False)
    actividades = db.Column(db.Text, nullable=False)
    herramientas_utilizadas = db.Column(db.String(200))
    entregable_generado = db.Column(db.String(200))
    status = db.Column(db.String(20), nullable=False, default='En proceso')
    medio_entregable = db.Column(db.Text)
    incidencias = db.Column(db.Text)

    timestamp = db.Column(db.DateTime, index=True, default=_utc_now)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)

    # Vínculo opcional con asistencia del día y validación de ubicación/IP
    asistencia_id = db.Column(
        db.Integer,
        db.ForeignKey('asistencias.id', name='fk_bitacoras_asistencia_id'),
        nullable=True
    )
    ip_registro = db.Column(db.String(45), nullable=True)
    latitud = db.Column(db.Float, nullable=True)
    longitud = db.Column(db.Float, nullable=True)

    def __repr__(self):
        return f'<Bitacora {self.id} de {self.nombre_completo}>'


# ==============================================================================
# NUEVAS TABLAS: CONTROL DE ASISTENCIA, TURNOS, HORAS EXTRA Y AUDITORÍA (LFT)
# ==============================================================================

class Turno(db.Model):
    __tablename__ = 'turnos'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False, unique=True)

    # diurna (max 8h), nocturna (max 7h), mixta (max 7.5h) - Art. 61 LFT
    tipo_jornada = db.Column(db.String(20), nullable=False, default='diurna')
    # fijo, flexible, rotativo
    tipo_horario = db.Column(db.String(20), nullable=False, default='fijo')

    hora_entrada_oficial = db.Column(db.Time, nullable=False)
    hora_salida_oficial = db.Column(db.Time, nullable=False)
    horas_jornada_esperadas = db.Column(db.Float, nullable=False, default=8.0)

    # Reglas de tolerancia y retardos (en minutos después de la entrada oficial)
    minutos_tolerancia = db.Column(db.Integer, nullable=False, default=15)
    minutos_retardo_menor = db.Column(db.Integer, nullable=False, default=15)
    minutos_retardo_mayor = db.Column(db.Integer, nullable=False, default=30)
    minutos_bloqueo_falta = db.Column(db.Integer, nullable=False, default=30)

    # Días laborales: 1=Lun, 2=Mar, 3=Mié, 4=Jue, 5=Vie, 6=Sáb, 7=Dom
    dias_laborales = db.Column(db.String(20), nullable=False, default='1,2,3,4,5')
    activo = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=_utc_now)

    def __repr__(self):
        return f'<Turno {self.nombre}>'


class AsignacionTurno(db.Model):
    __tablename__ = 'asignacion_turnos'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    turno_id = db.Column(db.Integer, db.ForeignKey('turnos.id'), nullable=False)
    fecha_inicio = db.Column(db.Date, nullable=False, index=True)
    fecha_fin = db.Column(db.Date, nullable=True, index=True)  # NULL = vigente
    asignado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=_utc_now)

    empleado = db.relationship('User', foreign_keys=[user_id], backref='asignaciones_turno')
    turno = db.relationship('Turno', backref='asignaciones')


class Asistencia(db.Model):
    __tablename__ = 'asistencias'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'fecha_laboral', name='uq_asistencia_user_fecha'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    turno_id = db.Column(db.Integer, db.ForeignKey('turnos.id'), nullable=True)
    fecha_laboral = db.Column(db.Date, nullable=False, index=True)

    # Registro de Entrada (en UTC)
    hora_entrada_utc = db.Column(db.DateTime, nullable=True)
    ip_entrada = db.Column(db.String(45), nullable=True)
    lat_entrada = db.Column(db.Float, nullable=True)
    lng_entrada = db.Column(db.Float, nullable=True)
    precision_geo_entrada = db.Column(db.Float, nullable=True)
    modalidad_dia = db.Column(db.String(20), nullable=True)

    # Registro de Salida (en UTC)
    hora_salida_utc = db.Column(db.DateTime, nullable=True)
    ip_salida = db.Column(db.String(45), nullable=True)
    lat_salida = db.Column(db.Float, nullable=True)
    lng_salida = db.Column(db.Float, nullable=True)
    precision_geo_salida = db.Column(db.Float, nullable=True)

    # Estatus y cálculos automáticos (en minutos)
    estatus_entrada = db.Column(db.String(30), nullable=False, default='Pendiente')
    estatus_salida = db.Column(db.String(30), nullable=True)
    minutos_retardo = db.Column(db.Integer, nullable=False, default=0)
    minutos_trabajados_totales = db.Column(db.Integer, nullable=False, default=0)
    minutos_tiempo_efectivo = db.Column(db.Integer, nullable=False, default=0)
    minutos_faltantes = db.Column(db.Integer, nullable=False, default=0)
    minutos_extra_autorizados = db.Column(db.Integer, nullable=False, default=0)
    minutos_permanencia_no_autorizada = db.Column(db.Integer, nullable=False, default=0)

    # Control de desbloqueo por retardo excesivo y cierre de nómina
    requiere_desbloqueo = db.Column(db.Boolean, nullable=False, default=False)
    desbloqueado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    bloqueado_cierre = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime, default=_utc_now)
    updated_at = db.Column(db.DateTime, default=_utc_now, onupdate=_utc_now)

    empleado = db.relationship('User', foreign_keys=[user_id], backref='asistencias')
    turno = db.relationship('Turno', backref='asistencias')
    bitacoras_vinculadas = db.relationship('Bitacora', backref='asistencia_dia', lazy='dynamic')


class SolicitudJustificacion(db.Model):
    __tablename__ = 'solicitudes_justificacion'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    asistencia_id = db.Column(db.Integer, db.ForeignKey('asistencias.id'), nullable=True)
    fecha_incidencia = db.Column(db.Date, nullable=False, index=True)

    # retardo, olvido_entrada, olvido_salida, falta, salida_anticipada, desbloqueo_entrada
    tipo = db.Column(db.String(30), nullable=False)
    hora_solicitada = db.Column(db.Time, nullable=True)
    motivo = db.Column(db.Text, nullable=False)
    ruta_evidencia = db.Column(db.String(255), nullable=True)

    # Pendiente, Aprobada, Rechazada
    estatus = db.Column(db.String(20), nullable=False, default='Pendiente', index=True)
    revisado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    comentario_revisor = db.Column(db.Text, nullable=True)

    fecha_solicitud = db.Column(db.DateTime, nullable=False, default=_utc_now)
    fecha_revision = db.Column(db.DateTime, nullable=True)

    solicitante = db.relationship('User', foreign_keys=[user_id], backref='justificaciones')
    revisor = db.relationship('User', foreign_keys=[revisado_por_id])
    asistencia = db.relationship('Asistencia', backref='justificaciones')


class AutorizacionHorasExtra(db.Model):
    __tablename__ = 'autorizaciones_horas_extra'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    fecha = db.Column(db.Date, nullable=False, index=True)
    horas_solicitadas = db.Column(db.Float, nullable=False)
    motivo = db.Column(db.Text, nullable=False)

    # True si excede 3h/día, 3 veces/semana o 9h semanales (Art. 66-68 LFT)
    es_excepcion_tope_legal = db.Column(db.Boolean, nullable=False, default=False)
    # Pendiente, Requiere_Direccion, Aprobada, Rechazada
    estatus = db.Column(db.String(30), nullable=False, default='Pendiente', index=True)
    autorizado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    comentario_autorizador = db.Column(db.Text, nullable=True)

    fecha_solicitud = db.Column(db.DateTime, nullable=False, default=_utc_now)
    fecha_autorizacion = db.Column(db.DateTime, nullable=True)

    empleado = db.relationship('User', foreign_keys=[user_id], backref='horas_extra_solicitadas')
    autorizador = db.relationship('User', foreign_keys=[autorizado_por_id])


class CierreSemanal(db.Model):
    __tablename__ = 'cierres_semanales'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    anio = db.Column(db.Integer, nullable=False)
    semana_iso = db.Column(db.Integer, nullable=False)
    fecha_inicio = db.Column(db.Date, nullable=False)
    fecha_fin = db.Column(db.Date, nullable=False)

    horas_ordinarias = db.Column(db.Float, nullable=False, default=0.0)
    horas_extra_dobles = db.Column(db.Float, nullable=False, default=0.0)
    horas_extra_triples = db.Column(db.Float, nullable=False, default=0.0)
    horas_no_autorizadas = db.Column(db.Float, nullable=False, default=0.0)

    retardos_en_periodo = db.Column(db.Integer, nullable=False, default=0)
    faltas_por_retardos = db.Column(db.Integer, nullable=False, default=0)
    alerta_rh_generada = db.Column(db.Boolean, nullable=False, default=False)

    cerrado = db.Column(db.Boolean, nullable=False, default=False)
    cerrado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=_utc_now)

    empleado = db.relationship('User', foreign_keys=[user_id], backref='cierres_semanales')


class AuditLog(db.Model):
    """Bitácora legal inmutable (solo inserciones, nunca editar ni borrar)."""
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    tabla_afectada = db.Column(db.String(60), nullable=False, index=True)
    registro_id = db.Column(db.Integer, nullable=False, index=True)
    accion = db.Column(db.String(30), nullable=False)
    valores_anteriores = db.Column(db.Text, nullable=True)
    valores_nuevos = db.Column(db.Text, nullable=True)
    motivo_cambio = db.Column(db.Text, nullable=False)
    usuario_modificador_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    ip_origen = db.Column(db.String(45), nullable=True)
    timestamp_utc = db.Column(db.DateTime, nullable=False, default=_utc_now, index=True)

    modificador = db.relationship('User', foreign_keys=[usuario_modificador_id])


class PoliticaAsistencia(db.Model):
    __tablename__ = 'politicas_asistencia'

    id = db.Column(db.Integer, primary_key=True)
    empresa = db.Column(db.String(100), unique=True, nullable=False, default='GENERAL')
    umbral_retardos_falta = db.Column(db.Integer, nullable=False, default=3)
    periodo_acumulacion = db.Column(db.String(20), nullable=False, default='mes_calendario')
    bloquear_entrada_sin_geo = db.Column(db.Boolean, nullable=False, default=False)
    ips_oficina_permitidas = db.Column(db.Text, nullable=True)
    solo_admin_autoriza_triples = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, default=_utc_now, onupdate=_utc_now)


class DiaFestivo(db.Model):
    __tablename__ = 'dias_festivos'

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, unique=True, nullable=False, index=True)
    descripcion = db.Column(db.String(150), nullable=False)
    es_oficial_lft = db.Column(db.Boolean, nullable=False, default=True)

class AusenciaProgramada(db.Model):
    """Vacaciones, incapacidades y permisos laborales registrados al colaborador."""
    __tablename__ = 'ausencias_programadas'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    tipo = db.Column(db.String(60), nullable=False)
    fecha_inicio = db.Column(db.Date, nullable=False, index=True)
    fecha_fin = db.Column(db.Date, nullable=False, index=True)
    motivo = db.Column(db.Text, nullable=True)
    registrado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=_utc_now)

    empleado = db.relationship('User', foreign_keys=[user_id], backref='ausencias_programadas')
    registrador = db.relationship('User', foreign_keys=[registrado_por_id])


@login_manager.user_loader
def load_user(id):
    return User.query.get(int(id))